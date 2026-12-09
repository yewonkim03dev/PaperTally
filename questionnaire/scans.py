from __future__ import annotations

import os
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
import pypdfium2 as pdfium
from PIL import Image, ImageOps, UnidentifiedImageError
from pillow_heif import register_heif_opener

register_heif_opener()
IMAGE_EXTENSIONS = Image.registered_extensions()
SCAN_FORMATS = (
    "JPEG", "PNG", "TIFF", "HEIF", "WEBP", "AVIF", "BMP", "GIF",
    "JPEG2000", "PPM", "PCX", "DCX", "PSD", "ICO", "ICNS", "DDS", "SGI", "SUN", "XBM",
)
IMAGE_FORMATS = tuple(driver for driver in SCAN_FORMATS if driver in Image.OPEN)
EXTENSION_ONLY_FORMATS = {"DIB", "TGA"} & Image.OPEN.keys()
SUFFIXES = {".pdf"} | {
    extension for extension, driver in IMAGE_EXTENSIONS.items()
    if driver in IMAGE_FORMATS or driver in EXTENSION_ONLY_FORMATS or driver == "MPO"
}
MULTIPAGE_FORMATS = {"TIFF", "HEIF", "DCX"}
USB_METADATA_FILES = {"wpsettings.dat", "indexervolumeguid", "desktop.ini", "thumbs.db"}
MAX_SIDE = 2600


@dataclass(frozen=True)
class Scan:
    path: Path
    page: int
    label: str
    camera: bool = False
    format: str | None = None
    page_count: int = 1

    @property
    def title(self) -> str:
        if self.format == "PDF" or self.page_count > 1:
            return f"{self.label} · {self.page + 1}쪽"
        return self.label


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
        directories[:] = sorted(name for name in directories
                                if not name.startswith(".") and name.casefold() != "$recycle.bin")
        for name in sorted(names, key=str.casefold):
            if stopping():
                return scans, issues
            path = Path(root) / name
            if (name.startswith(".") or name.casefold() in USB_METADATA_FILES
                    or path.is_symlink() or not path.is_file()):
                continue
            label = str(path.relative_to(folder))
            try:
                scans.extend(file_scans(path, label))
            except UnidentifiedImageError as error:
                if path.suffix.lower() in SUFFIXES:
                    issues.append(ScanIssue(label, str(error)))
            except (OSError, ValueError, RuntimeError, OverflowError, Image.DecompressionBombError) as error:
                issues.append(ScanIssue(label, str(error)))
    return scans, issues


def file_scans(path: Path, label: str | None = None) -> list[Scan]:
    with path.open("rb") as source:
        header = source.read(1024).removeprefix(b"\xef\xbb\xbf")
        if not header.lstrip(b" \t\n\r\x00").startswith(b"%PDF-"):
            source.seek(0)
            formats = IMAGE_FORMATS
            # DIB and TGA don't have dependable signatures for identifying arbitrary files.
            hinted_format = IMAGE_EXTENSIONS.get(path.suffix.lower())
            if hinted_format in EXTENSION_ONLY_FORMATS:
                formats += (hinted_format,)
            with Image.open(source, formats=formats) as image:
                kind = image.format
                count = getattr(image, "n_frames", 1) if kind in MULTIPAGE_FORMATS else 1
        else:
            kind = "PDF"
    if kind == "PDF":
        with pdfium.PdfDocument(path) as doc:
            count = len(doc)
    if count < 1:
        raise ValueError("파일에 읽을 페이지가 없습니다.")
    return [
        Scan(path, index, label or path.name, format=kind, page_count=count)
        for index in range(count)
    ]


def grayscale(image: Image.Image) -> np.ndarray:
    image = ImageOps.exif_transpose(image)
    image.thumbnail((MAX_SIDE, MAX_SIDE), Image.Resampling.LANCZOS)
    if "A" in image.getbands() or "transparency" in image.info:
        foreground = image.convert("RGBA")
        background = Image.new("RGBA", foreground.size, "white")
        image = Image.alpha_composite(background, foreground)
    return np.array(image.convert("L"))


def read_scan(scan: Scan) -> np.ndarray:
    if scan.format == "PDF":
        with closing(ScanReader()) as reader:
            return reader.read(scan)
    try:
        kind = "JPEG" if scan.format == "MPO" else scan.format
        formats = (kind,) if kind else IMAGE_FORMATS
        with Image.open(scan.path, formats=formats) as image:
            image.seek(scan.page)
            return grayscale(image)
    except Image.DecompressionBombError as error:
        raise ValueError("이미지 크기가 너무 커서 읽을 수 없습니다.") from error


class ScanReader:
    """Reuse one open PDF during consecutive pages and release it at the next file."""

    def __init__(self):
        self.path = None
        self.pdf = None

    def close(self):
        if self.pdf is not None:
            self.pdf.close()
        self.path = self.pdf = None

    def read(self, scan: Scan) -> np.ndarray:
        if scan.format != "PDF":
            self.close()
            return read_scan(scan)
        if self.path != scan.path:
            self.close()
            self.pdf = pdfium.PdfDocument(scan.path)
            self.path = scan.path
        with closing(self.pdf[scan.page]) as page:
            scale = min(300 / 72, MAX_SIDE / max(page.get_size()))
            with closing(page.render(scale=scale, grayscale=True)) as bitmap:
                return grayscale(bitmap.to_pil())


def encode_png(image: np.ndarray) -> bytes:
    success, data = cv2.imencode(".png", image)
    if not success:
        raise ValueError("이미지를 저장할 수 없습니다.")
    return data.tobytes()


def camera_page(
    image: np.ndarray, reference_shape: tuple[int, int] | None = None,
) -> tuple[np.ndarray, np.ndarray | None]:
    """Find a visible paper border and return the rectified page and original-to-page transform."""
    height, width = image.shape
    factor = min(1, 1000 / max(width, height))
    small = cv2.resize(image, None, fx=factor, fy=factor, interpolation=cv2.INTER_AREA)
    blurred = cv2.GaussianBlur(small, (5, 5), 0)
    _, bright = cv2.threshold(blurred, 0, 255, cv2.THRESH_BINARY | cv2.THRESH_OTSU)
    edges = cv2.Canny(blurred, 45, 125)
    for binary in (bright, edges):
        contours, _ = cv2.findContours(binary, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
        for contour in sorted(contours, key=cv2.contourArea, reverse=True)[:12]:
            fraction = cv2.contourArea(contour) / small.size
            if not 0.20 <= fraction <= 0.96:
                continue
            shape = cv2.approxPolyDP(contour, 0.023 * cv2.arcLength(contour, True), True)
            if len(shape) != 4 or not cv2.isContourConvex(shape):
                continue
            points = shape.reshape(4, 2).astype(np.float32)
            sums, differences = points.sum(axis=1), points[:, 1] - points[:, 0]
            indices = [sums.argmin(), differences.argmin(), sums.argmax(), differences.argmax()]
            if len(set(indices)) != 4:
                continue
            corners = points[indices] / factor
            page_width = round(max(np.linalg.norm(corners[1] - corners[0]),
                                   np.linalg.norm(corners[2] - corners[3])))
            page_height = round(max(np.linalg.norm(corners[3] - corners[0]),
                                    np.linalg.norm(corners[2] - corners[1])))
            if min(page_width, page_height) < 100 or max(page_width, page_height) > 2.5 * min(page_width, page_height):
                continue
            if reference_shape is not None:
                target_height, target_width = reference_shape
                if (page_width > page_height) != (target_width > target_height):
                    corners = np.roll(corners, -1, axis=0)
                page_height, page_width = target_height, target_width
            destination = np.float32([
                [0, 0], [page_width - 1, 0], [page_width - 1, page_height - 1], [0, page_height - 1],
            ])
            transform = cv2.getPerspectiveTransform(corners, destination)
            return cv2.warpPerspective(image, transform, (page_width, page_height)), transform
    return image, None
