from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from dataclasses import asdict
from io import BytesIO
from pathlib import Path
from uuid import uuid4

import cv2
import numpy as np
from PIL import Image

from .forms import Form, decode_fields
from .recognition import Answer, EngineTiming, PageResult, Report
from .scans import Scan, ScanIssue, encode_png, grayscale

Position = tuple[int, int]
Drafts = dict[Position, tuple[int, ...] | str]


def answer_from(data: dict) -> Answer:
    return Answer(**{**data, "picks": tuple(data["picks"])})


class ReviewStore:
    """One resumable batch, with answer changes written without copying the whole report."""

    def __init__(self, path: Path):
        self.path = path

    def available(self) -> bool:
        if not self.path.is_file():
            return False
        try:
            with closing(sqlite3.connect(self.path)) as db:
                return db.execute("SELECT 1 FROM batch WHERE id = 1").fetchone() is not None
        except sqlite3.DatabaseError:
            return False

    def unexported(self) -> bool:
        if not self.path.is_file():
            return False
        try:
            with closing(sqlite3.connect(self.path)) as db:
                return db.execute("SELECT 1 FROM batch WHERE id = 1 AND (exported = 0 OR EXISTS (SELECT 1 FROM draft))").fetchone() is not None
        except sqlite3.DatabaseError:
            return False

    def start(self, report: Report, queue: list[Position]) -> str:
        token = uuid4().hex
        form = report.form
        manifest = {
            "form": {"name": form.name, "blank": form.blank, "id": form.id,
                     "fields": [asdict(item) for item in form.fields]},
            "issues": [asdict(issue) for issue in report.issues], "cancelled": report.cancelled,
            "engine": report.engine, "comparing": report.comparing,
            "timings": {key: asdict(timing) for key, timing in report.timings.items()}, "queue": queue,
        }
        png = encode_png(form.reference)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS batch (
                    id INTEGER PRIMARY KEY, token TEXT NOT NULL, manifest TEXT NOT NULL,
                    reference BLOB NOT NULL, cursor TEXT, zoom REAL NOT NULL, exported INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS page (
                    id INTEGER PRIMARY KEY, payload TEXT NOT NULL, capture BLOB
                );
                CREATE TABLE IF NOT EXISTS edit (
                    page_id INTEGER, field_id INTEGER, answer TEXT NOT NULL, PRIMARY KEY (page_id, field_id)
                );
                CREATE TABLE IF NOT EXISTS draft (
                    page_id INTEGER, field_id INTEGER, value TEXT NOT NULL, PRIMARY KEY (page_id, field_id)
                );
            """)
            db.execute("DELETE FROM edit")
            db.execute("DELETE FROM draft")
            db.execute("DELETE FROM page")
            db.execute("INSERT OR REPLACE INTO batch VALUES (1, ?, ?, ?, ?, ?, 0)",
                       (token, json.dumps(manifest, ensure_ascii=False), png, json.dumps(queue[0] if queue else None), 1.0))
            for index, page in enumerate(report.pages):
                payload = {
                    "scan": {**asdict(page.scan), "path": str(page.scan.path)},
                    "answers": [asdict(answer) for answer in page.answers],
                    "transform": page.transform.tolist() if page.transform is not None else None,
                    "issue": page.issue, "predictions": page.predictions,
                }
                capture = page.scan.path.read_bytes() if page.scan.camera else None
                db.execute("INSERT INTO page VALUES (?, ?, ?)", (index, json.dumps(payload, ensure_ascii=False), capture))
        return token

    def load(self) -> tuple[str, Report, list[Position], Position | None, float, bool, Drafts]:
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("BEGIN")
            row = db.execute("SELECT token, manifest, reference, cursor, zoom, exported FROM batch WHERE id = 1").fetchone()
            if row is None:
                raise ValueError("이어서 열 검토 기록이 없습니다.")
            token, payload, png, cursor, zoom, exported = row
            data = json.loads(payload)
            template = data["form"]
            reference = cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_GRAYSCALE)
            if reference is None:
                raise ValueError("검토 기록의 기준 이미지를 열 수 없습니다.")
            form = Form(template["name"], template["blank"], decode_fields(template["fields"]), reference, template["id"])
            report = Report(form, issues=[ScanIssue(**issue) for issue in data["issues"]], cancelled=data["cancelled"],
                            engine=data["engine"], comparing=data["comparing"],
                            timings={key: EngineTiming(**timing) for key, timing in data["timings"].items()})
            for payload, in db.execute("SELECT payload FROM page ORDER BY id"):
                page = json.loads(payload)
                scan = Scan(**{**page["scan"], "path": Path(page["scan"]["path"])})
                transform = np.asarray(page["transform"]) if page["transform"] is not None else None
                predictions = {key: {int(pos): (tuple(picks), pending) for pos, (picks, pending) in values.items()}
                               for key, values in page["predictions"].items()}
                report.pages.append(PageResult(scan, [answer_from(item) for item in page["answers"]],
                                               transform, page["issue"], predictions))
            for page, field, payload in db.execute("SELECT page_id, field_id, answer FROM edit"):
                report.pages[page].answers[field] = answer_from(json.loads(payload))
            drafts: Drafts = {}
            for page, field, value in db.execute("SELECT page_id, field_id, value FROM draft"):
                value = json.loads(value)
                drafts[page, field] = tuple(value) if isinstance(value, list) else value
        position = json.loads(cursor) if cursor else None
        return (token, report, [tuple(item) for item in data["queue"]], tuple(position) if position else None,
                zoom, bool(exported), drafts)

    @staticmethod
    def check(db: sqlite3.Connection, token: str) -> None:
        if db.execute("SELECT 1 FROM batch WHERE token = ?", (token,)).fetchone() is None:
            raise ValueError("다른 앱 창에서 새 검토 기록을 열었습니다.")

    def save_edits(self, token: str, updates: dict[Position, Answer]):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            self.check(db, token)
            db.executemany("INSERT OR REPLACE INTO edit VALUES (?, ?, ?)",
                           ((p, q, json.dumps(asdict(answer), ensure_ascii=False)) for (p, q), answer in updates.items()))
            db.execute("UPDATE batch SET exported = 0 WHERE token = ?", (token,))
            db.executemany("DELETE FROM draft WHERE page_id = ? AND field_id = ?", updates)

    def save_position(self, token: str, position: Position | None, zoom: float, drafts: Drafts):
        with closing(sqlite3.connect(self.path)) as db, db:
            updated = db.execute("UPDATE batch SET cursor = ?, zoom = ? WHERE token = ?", (json.dumps(position), zoom, token))
            if not updated.rowcount:
                self.check(db, token)
            db.execute("DELETE FROM draft")
            db.executemany("INSERT INTO draft VALUES (?, ?, ?)",
                           ((p, q, json.dumps(value, ensure_ascii=False)) for (p, q), value in drafts.items()))

    def mark_exported(self, token: str):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE batch SET exported = 1 WHERE token = ?", (token,))

    def camera_image(self, token: str, page: int) -> np.ndarray | None:
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute("SELECT capture FROM page JOIN batch ON batch.token = ? WHERE page.id = ?",
                             (token, page)).fetchone()
        if row is None or row[0] is None:
            return None
        with Image.open(BytesIO(row[0])) as image:
            return grayscale(image)
