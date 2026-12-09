from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from dataclasses import asdict, dataclass
from pathlib import Path

import cv2
import numpy as np

from .scans import encode_png


@dataclass(frozen=True)
class Box:
    x: int
    y: int
    width: int
    height: int

    def crop(self, image: np.ndarray) -> np.ndarray:
        return image[self.y:self.y + self.height, self.x:self.x + self.width]


@dataclass
class Option:
    name: str
    box: Box | None = None


@dataclass
class Field:
    name: str
    kind: str
    options: list[Option]


@dataclass
class Form:
    name: str
    blank: bool
    fields: list[Field]
    reference: np.ndarray
    id: int | None = None

    def add_question(self, kind: str = "single") -> Field:
        names = {field.name.strip() for field in self.fields}
        number = len(self.fields) + 1
        while f"문항 {number}" in names:
            number += 1
        question = Field(f"문항 {number}", kind, [])
        self.fields.append(question)
        return question

    def copy_choice_names(self, source: int, start: int, last: int) -> tuple[int, int]:
        """Copy the source labels to an inclusive range of zero-based question indices."""
        if not 0 <= source < len(self.fields) or not 0 <= start <= min(last, len(self.fields)):
            raise ValueError("복사할 문항 범위를 확인하세요.")
        original = self.fields[source]
        names = [option.name.strip() for option in original.options]
        if original.kind == "text" or not names or not all(names) or len(set(names)) != len(names):
            raise ValueError("원본 객관식 문항에 서로 다른 선택지 이름을 입력하세요.")
        while len(self.fields) <= last:
            self.add_question(original.kind)
        copied = skipped = 0
        for index in range(start, last + 1):
            if index == source:
                continue
            target = self.fields[index]
            if target.kind == "text" or len(target.options) > len(names):
                skipped += 1
                continue
            boxes = [option.box for option in target.options]
            boxes.extend([None] * (len(names) - len(boxes)))
            target.options = [Option(name, box) for name, box in zip(names, boxes)]
            copied += 1
        return copied, skipped

    def validate(self) -> None:
        if not isinstance(self.name, str) or not self.name.strip() or not self.fields:
            raise ValueError("양식 이름과 문항을 입력하세요.")
        if any(not isinstance(field.name, str) or not field.name.strip() for field in self.fields):
            raise ValueError("모든 문항에 이름을 입력하세요.")
        if len({field.name.strip() for field in self.fields}) != len(self.fields):
            raise ValueError("문항 이름이 중복됩니다.")
        height, width = self.reference.shape
        for field in self.fields:
            if field.kind not in ("single", "multi", "text"):
                raise ValueError(f"'{field.name}'의 문항 유형을 확인하세요.")
            if not field.options:
                raise ValueError(f"'{field.name}'의 응답 영역을 지정하세요.")
            if field.kind == "text" and len(field.options) != 1:
                raise ValueError(f"'{field.name}'의 손글씨 영역은 하나여야 합니다.")
            if any(not isinstance(option.name, str) for option in field.options):
                raise ValueError(f"'{field.name}'의 선택지 이름을 확인하세요.")
            names = [option.name.strip() for option in field.options]
            if field.kind != "text" and (not all(names) or len(set(names)) != len(names)):
                raise ValueError(f"'{field.name}'의 선택지 이름을 확인하세요.")
            for option in field.options:
                box = option.box
                if box is None:
                    raise ValueError(f"'{field.name}'의 '{option.name}' 응답 영역을 지정하세요.")
                if not all(type(coordinate) is int for coordinate in (box.x, box.y, box.width, box.height)):
                    raise ValueError(f"'{field.name}'의 응답 영역 좌표를 확인하세요.")
                if not (0 <= box.x <= width - box.width and 0 <= box.y <= height - box.height
                        and min(box.width, box.height) >= 5):
                    raise ValueError(f"'{field.name}'의 응답 영역을 다시 지정하세요.")


def decode_fields(data: list[dict]) -> list[Field]:
    return [
        Field(item["name"], item["kind"], [
            Option(option["name"], Box(**option["box"])) for option in item["options"]
        ]) for item in data
    ]


class FormStore:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS forms (
                    id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL, blank INTEGER NOT NULL,
                    fields TEXT NOT NULL, reference BLOB NOT NULL
                )
            """)

    def entries(self) -> list[tuple[int, str]]:
        with closing(sqlite3.connect(self.path)) as db:
            return db.execute("SELECT id, name FROM forms ORDER BY name").fetchall()

    def delete(self, form_id: int, name: str) -> None:
        with closing(sqlite3.connect(self.path)) as db, db:
            deleted = db.execute("DELETE FROM forms WHERE id = ? AND name = ?", (form_id, name))
            if deleted.rowcount != 1:
                raise ValueError("선택한 양식이 변경되었거나 이미 삭제되었습니다.")

    def get(self, form_id: int) -> Form:
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute(
                "SELECT name, blank, fields, reference FROM forms WHERE id = ?", (form_id,)
            ).fetchone()
        if row is None:
            raise ValueError("선택한 양식을 찾을 수 없습니다.")
        name, blank, data, png = row
        reference = cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_GRAYSCALE)
        if reference is None:
            raise ValueError("양식의 기준 이미지를 열 수 없습니다.")
        fields = decode_fields(json.loads(data))
        return Form(name, bool(blank), fields, reference, form_id)

    def save(self, form: Form, *, rename_on_duplicate: bool = False) -> int:
        form.validate()
        values = (
            form.name, int(form.blank),
            json.dumps([asdict(field) for field in form.fields], ensure_ascii=False),
            encode_png(form.reference),
        )
        try:
            with closing(sqlite3.connect(self.path)) as db, db:
                if form.id is None:
                    if rename_on_duplicate:
                        db.execute("BEGIN IMMEDIATE")
                        used_names = {name for (name,) in db.execute("SELECT name FROM forms")}
                        name, number = form.name, 2
                        while name in used_names:
                            name = f"{form.name} ({number})"
                            number += 1
                        values = (name, *values[1:])
                    return db.execute(
                        "INSERT INTO forms (name, blank, fields, reference) VALUES (?, ?, ?, ?)", values
                    ).lastrowid
                updated = db.execute(
                    "UPDATE forms SET name=?, blank=?, fields=?, reference=? WHERE id=?",
                    (*values, form.id),
                )
                if updated.rowcount != 1:
                    raise ValueError("편집할 양식을 찾을 수 없습니다.")
                return form.id
        except sqlite3.IntegrityError as error:
            raise ValueError("같은 이름의 양식이 있습니다.") from error
