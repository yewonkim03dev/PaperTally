from __future__ import annotations

import os
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
import pypdfium2 as pdfium
from PIL import Image, ImageOps

SUFFIXES = {".pdf", ".jpg", ".jpeg", ".png", ".tif", ".tiff", ".bmp", ".webp"}
MAX_SIDE = 2600


@dataclass(frozen=True)
class Scan:
    path: Path
    page: int
    label: str

    @property
    def title(self) -> str:
        return f"{self.label} · {self.page + 1}쪽" if self.path.suffix.lower() in {".pdf", ".tif", ".tiff"} else self.label


@dataclass(frozen=True)
class ScanIssue:
    label: str
    message: str


def folder_scans(folder: Path, stopping: Callable[[], bool]) -> tuple[list[Scan], list[ScanIssue]]:
    if not folder.is_dir():
        raise ValueError("USB 또는 스캔 폴더의 경로를 확인해 주세요.")
    scans, issues = [], []

    def folder_error(error: OSError) -> None:
        issues.append(ScanIssue(str(error.filename or folder), str(error)))

    for root, directories, names in os.walk(folder, onerror=folder_error):
        directories[:] = sorted(name for name in directories if not name.startswith("."))
        for name in sorted(names, key=str.casefold):
            if stopping():
                return scans, issues
            path = Path(root) / name
            if name.startswith(".") or path.suffix.lower() not in SUFFIXES or path.is_symlink():
                continue
            label = str(path.relative_to(folder))
            try:
                scans.extend(file_scans(path, label))
            except (OSError, ValueError, OverflowError, pdfium.PdfiumError, Image.DecompressionBombError) as error:
                issues.append(ScanIssue(label, str(error)))
    return scans, issues


def file_scans(path: Path, label: str | None = None) -> list[Scan]:
    if path.suffix.lower() == ".pdf":
        with pdfium.PdfDocument(path) as doc:
            count = len(doc)
    else:
        with Image.open(path) as image:
            count = getattr(image, "n_frames", 1)
    if count < 1:
        raise ValueError("파일에 읽을 페이지가 없습니다.")
    return [Scan(path, index, label or path.name) for index in range(count)]


def grayscale(image: Image.Image) -> np.ndarray:
    image = ImageOps.exif_transpose(image)
    image.thumbnail((MAX_SIDE, MAX_SIDE), Image.Resampling.LANCZOS)
    if "A" in image.getbands() or "transparency" in image.info:
        foreground = image.convert("RGBA")
        background = Image.new("RGBA", foreground.size, "white")
        image = Image.alpha_composite(background, foreground)
    return np.array(image.convert("L"))


def read_scan(scan: Scan) -> np.ndarray:
    if scan.path.suffix.lower() == ".pdf":
        with pdfium.PdfDocument(scan.path) as doc, closing(doc[scan.page]) as page:
            scale = min(300 / 72, MAX_SIDE / max(page.get_size()))
            with closing(page.render(scale=scale, grayscale=True)) as bitmap:
                return grayscale(bitmap.to_pil())
    with Image.open(scan.path) as image:
        image.seek(scan.page)
        return grayscale(image)


def encode_png(image: np.ndarray) -> bytes:
    success, data = cv2.imencode(".png", image)
    if not success:
        raise ValueError("이미지를 저장할 수 없습니다.")
    return data.tobytes()
