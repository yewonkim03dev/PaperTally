from __future__ import annotations

import base64
import json
from binascii import Error as Base64Error
from dataclasses import asdict
from io import BytesIO
from pathlib import Path
from tempfile import NamedTemporaryFile

import numpy as np
from PIL import Image

from .forms import Form, decode_fields
from .scans import encode_png

FORM_SUFFIX = ".qform"
FORMAT_VERSION = 1
MAX_FILE_BYTES = 48 * 1024 * 1024
MAX_REFERENCE_PIXELS = 32_000_000


def export_form(path: Path, form: Form) -> None:
    form.validate()
    if form.reference.size > MAX_REFERENCE_PIXELS:
        raise ValueError("기준 이미지가 너무 커서 내보낼 수 없습니다.")
    data = json.dumps({
        "version": FORMAT_VERSION,
        "name": form.name,
        "blank": form.blank,
        "fields": [asdict(field) for field in form.fields],
        "reference_png": base64.b64encode(encode_png(form.reference)).decode("ascii"),
    }, ensure_ascii=False).encode("utf-8")
    if len(data) > MAX_FILE_BYTES:
        raise ValueError("양식 파일이 너무 커서 내보낼 수 없습니다.")

    with NamedTemporaryFile(dir=path.parent, suffix=FORM_SUFFIX, delete=False) as handle:
        temporary = Path(handle.name)
    try:
        temporary.write_bytes(data)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def read_form(path: Path) -> Form:
    with path.open("rb") as source:
        raw = source.read(MAX_FILE_BYTES + 1)
    if len(raw) > MAX_FILE_BYTES:
        raise ValueError("양식 파일이 너무 커서 불러올 수 없습니다.")
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError) as error:
        raise ValueError("올바른 설문 양식 파일이 아닙니다.") from error
    if not isinstance(data, dict) or type(data.get("version")) is not int:
        raise ValueError("올바른 설문 양식 파일이 아닙니다.")
    if data["version"] != FORMAT_VERSION:
        raise ValueError("이 버전의 양식 파일을 지원하지 않습니다. 앱을 업데이트하세요.")

    try:
        name, blank = data["name"], data["blank"]
        if not isinstance(blank, bool) or not isinstance(data["fields"], list):
            raise TypeError("Invalid form metadata")
        fields = decode_fields(data["fields"])
    except (TypeError, KeyError) as error:
        raise ValueError("양식 파일의 문항 정보가 올바르지 않습니다.") from error

    try:
        png = base64.b64decode(data["reference_png"], validate=True)
        with Image.open(BytesIO(png), formats=("PNG",)) as image:
            if image.width * image.height > MAX_REFERENCE_PIXELS:
                raise ValueError("기준 이미지가 너무 커서 불러올 수 없습니다.")
            reference = np.array(image.convert("L"))
    except (TypeError, KeyError, Base64Error, OSError, Image.DecompressionBombError) as error:
        raise ValueError("양식 파일의 기준 이미지를 읽을 수 없습니다.") from error

    form = Form(name, blank, fields, reference)
    form.validate()
    return form
