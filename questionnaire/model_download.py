from __future__ import annotations

import hashlib
import ssl
from collections.abc import Callable
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.request import urlopen

import certifi

from .engines import MODEL_FILES

MODEL_DOWNLOADS = {
    "smallomrnet": (
        "hermitkk/omr-checkbox-classifier/resolve/046c24e341099033cc565fa5ff0fbaea01fde938/omr_model.onnx",
        147_586, "ada735da9eef990edc82e0c98c0621426b8b85bc35f204e3256f7ea89057e115",
    ),
    "yolo12n": (
        "wendys-llc/checkbox-detector/resolve/bbc5c4caf03a687cb930606677578f099b180f7b/checkbox_yolo12n.onnx",
        10_832_392, "009bc514cfed35bb20699530269ca1ed16dadf1a972b1cbb22a4d3958fee4c44",
    ),
}


def download_model(
    key: str, folder: Path, stopping: Callable[[], bool], progress: Callable[[str, int, int], None],
) -> Path | None:
    route, expected_size, checksum = MODEL_DOWNLOADS[key]
    title, filename = MODEL_FILES[key]
    destination = folder / filename
    if destination.is_file():
        with destination.open("rb") as handle:
            if hashlib.file_digest(handle, "sha256").hexdigest() == checksum:
                return destination
        raise ValueError(f"{filename} 파일이 이미 있습니다. 다른 폴더를 선택하세요.")

    folder.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=folder, suffix=".download", delete=False) as handle:
        temporary = Path(handle.name)
    try:
        context = ssl.create_default_context(cafile=certifi.where())
        digest, received = hashlib.sha256(), 0
        with urlopen(f"https://huggingface.co/{route}", context=context, timeout=15) as source, temporary.open("wb") as output:
            while not stopping() and (chunk := source.read(256 * 1024)):
                received += len(chunk)
                if received > expected_size:
                    raise ValueError("내려받은 모델 크기가 예상과 다릅니다.")
                digest.update(chunk)
                output.write(chunk)
                progress(title, received, expected_size)
        if stopping():
            return None
        if received != expected_size or digest.hexdigest() != checksum:
            raise ValueError("내려받은 모델의 무결성을 확인할 수 없습니다.")
        temporary.replace(destination)
        return destination
    finally:
        temporary.unlink(missing_ok=True)
