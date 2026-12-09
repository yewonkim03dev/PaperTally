from __future__ import annotations

import ctypes
import os
import sys
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

import cv2
import numpy as np

from .forms import Box

OPENCV = "opencv"
OPENCV_ENHANCED = "opencv_enhanced"
HYBRID = "hybrid"
MODEL_FILES = {
    "smallomrnet": ("SmallOMRNet", "smallomrnet.onnx"),
    "yolo12n": ("YOLO12n", "checkbox_yolo12n.onnx"),
    "efficientnet": ("EfficientNet-B0", "efficientnet_b0.onnx"),
}
ENGINE_CHOICES = {OPENCV: "OpenCV OMR", **{key: spec[0] for key, spec in MODEL_FILES.items()}, HYBRID: "교차 검증"}
ENGINE_NAMES = {**ENGINE_CHOICES, OPENCV_ENHANCED: "OpenCV OMR 개선판"}
BUNDLED_MODELS = Path(__file__).resolve().parent.parent / "assets" / "models"


@dataclass(frozen=True)
class EngineConfig:
    engine: str = OPENCV
    device: str = "auto"
    hybrid_model: str = "efficientnet"
    compare: bool = False
    model_folder: Path | None = None
    opencv_enhanced: bool = False

    def path_for(self, key: str) -> Path:
        name = MODEL_FILES[key][1]
        if self.model_folder is not None and (local := self.model_folder / name).is_file():
            return local
        if (key == "smallomrnet" and self.model_folder is not None
                and (upstream := self.model_folder / "omr_model.onnx").is_file()):
            return upstream
        return BUNDLED_MODELS / name


@dataclass(frozen=True)
class Region:
    box: Box
    outline: np.ndarray | None


class Mark(Enum):
    EMPTY = 0
    FILLED = 1
    UNCERTAIN = 2
    MISSING = 3


class EngineError(RuntimeError):
    pass


def cuda_driver_ready() -> bool:
    if sys.platform != "win32":
        return True
    try:
        return ctypes.WinDLL("nvcuda.dll").cuInit(0) == 0
    except OSError:
        return False


def crop_checkbox(image: np.ndarray, region: Region, size: int) -> np.ndarray:
    source = region.box.crop(image)
    if region.outline is not None:
        x, y, width, height = cv2.boundingRect(region.outline)
        pad = max(2, round(max(width, height) * 0.35))
        source = source[max(0, y - pad):y + height + pad, max(0, x - pad):x + width + pad]
    height, width = source.shape
    scale = size / max(height, width)
    resized = cv2.resize(source, (max(1, round(width * scale)), max(1, round(height * scale))))
    height, width = resized.shape
    top, left = (size - height) // 2, (size - width) // 2
    crop = np.full((size, size), 255, dtype=np.uint8)
    crop[top:top + height, left:left + width] = resized
    return crop


class ModelEngine:
    def __init__(self, key: str, config: EngineConfig):
        self.key = key
        self.path = config.path_for(key)
        if not self.path.is_file():
            raise EngineError(f"{MODEL_FILES[key][1]} 모델 파일을 찾을 수 없습니다.")
        try:
            import onnxruntime as ort
        except ImportError as error:
            raise EngineError("ONNX Runtime을 불러올 수 없습니다.") from error
        self.runtime = ort
        ort.disable_telemetry_events()
        self.session_options = ort.SessionOptions()
        self.session_options.intra_op_num_threads = min(4, os.cpu_count() or 1)
        self.session_options.inter_op_num_threads = 1
        available = ort.get_available_providers()
        use_cuda = (config.device in ("auto", "cuda") and "CUDAExecutionProvider" in available
                    and cuda_driver_ready())
        use_coreml = (sys.platform == "darwin" and config.device in ("auto", "coreml")
                      and "CoreMLExecutionProvider" in available)
        if use_cuda and sys.platform == "win32":
            try:
                ort.preload_dlls()
            except (ImportError, OSError, RuntimeError):
                pass
        providers = ["CPUExecutionProvider"]
        if use_cuda:
            providers.insert(0, "CUDAExecutionProvider")
        elif use_coreml:
            providers.insert(0, ("CoreMLExecutionProvider", {"ModelFormat": "MLProgram", "MLComputeUnits": "CPUAndGPU"}))
        try:
            self.session = self.open(providers)
        except Exception as error:
            if len(providers) == 1:
                raise EngineError(f"모델을 열 수 없습니다. {error}") from error
            try:
                self.session = self.open(["CPUExecutionProvider"])
            except Exception as error:
                raise EngineError(f"모델을 열 수 없습니다. {error}") from error
        input_ = self.session.get_inputs()
        expected = {"smallomrnet": [1, 64, 64], "efficientnet": [3, 224, 224], "yolo12n": [3, 1024, 1024]}[key]
        if (len(input_) != 1 or list(input_[0].shape[1:]) != expected or input_[0].type != "tensor(float)"
                or isinstance(input_[0].shape[0], int) and input_[0].shape[0] != 1):
            raise EngineError(f"{self.path.name}의 입력 형식이 {ENGINE_NAMES[key]}와 다릅니다.")
        self.input_name = input_[0].name
        self.device = self.active_device
        self.batch_size = 1 if isinstance(input_[0].shape[0], int) else 16

    @property
    def active_device(self) -> str:
        providers = self.session.get_providers()
        if "CUDAExecutionProvider" in providers:
            return "CUDA"
        if "CoreMLExecutionProvider" in providers:
            return "Core ML"
        return "CPU"

    def open(self, providers):
        return self.runtime.InferenceSession(str(self.path), sess_options=self.session_options, providers=providers)

    def run(self, batch: np.ndarray) -> np.ndarray:
        try:
            result = self.session.run(None, {self.input_name: batch})[0]
        except Exception as error:
            if self.device == "CPU":
                raise EngineError(f"모델 판독에 실패했습니다. {error}") from error
            try:
                self.session = self.open(["CPUExecutionProvider"])
                self.device = "CPU"
                result = self.session.run(None, {self.input_name: batch})[0]
            except Exception as error:
                raise EngineError(f"모델 판독에 실패했습니다. {error}") from error
        self.device = self.active_device
        return result

    def marks(self, image: np.ndarray, regions: list[Region], stopping: Callable[[], bool]) -> list[Mark]:
        if self.key == "yolo12n":
            return self.detect(image, regions) if regions and not stopping() else [Mark.MISSING] * len(regions)
        marks: list[Mark] = []
        small = self.key == "smallomrnet"
        for start in range(0, len(regions), self.batch_size):
            if stopping():
                return marks + [Mark.MISSING] * (len(regions) - len(marks))
            group = regions[start:start + self.batch_size]
            detected = [region for region in group if region.outline is not None]
            if not detected:
                marks.extend([Mark.MISSING] * len(group))
                continue
            size = 64 if small else 224
            batch = np.stack([crop_checkbox(image, region, size) for region in detected]).astype(np.float32) / 255
            if small:
                output = self.run(((batch - 0.5) / 0.5)[:, None, :, :])
                if output.shape != (len(detected), 1):
                    raise EngineError("SmallOMRNet 출력 형식이 다릅니다.")
                logits = output[:, 0]
            else:
                mean = np.float32([0.485, 0.456, 0.406])[None, :, None, None]
                std = np.float32([0.47853944, 0.4732864, 0.47434163])[None, :, None, None]
                output = self.run((batch[:, None, :, :] - mean) / std)
                if output.shape != (len(detected), 2):
                    raise EngineError("EfficientNet-B0 출력 형식이 다릅니다.")
                logits = output[:, 1] - output[:, 0]
            probabilities = 1 / (1 + np.exp(-np.clip(logits, -60, 60)))
            observed = iter(Mark.FILLED if p >= 0.8 else Mark.EMPTY if p <= 0.2 else Mark.UNCERTAIN for p in probabilities)
            marks.extend(next(observed) if region.outline is not None else Mark.MISSING for region in group)
        return marks

    def detect(self, image: np.ndarray, regions: list[Region]) -> list[Mark]:
        size = 1024
        height, width = image.shape
        scale = min(size / height, size / width)
        resized = cv2.resize(image, (max(1, round(width * scale)), max(1, round(height * scale))))
        top, left = (size - resized.shape[0]) // 2, (size - resized.shape[1]) // 2
        canvas = np.full((size, size), 114, np.uint8)
        canvas[top:top + resized.shape[0], left:left + resized.shape[1]] = resized
        input_ = np.repeat(canvas[None, None, :, :], 3, axis=1).astype(np.float32) / 255
        output = self.run(input_)
        if output.ndim != 3 or output.shape[:2] != (1, 6):
            raise EngineError("YOLO12n 출력 형식이 다릅니다.")
        detections = output[0].T
        scores = detections[:, 4:6].max(axis=1)
        candidates = detections[np.isfinite(detections).all(axis=1) & (scores >= 0.25)]
        if not len(candidates):
            return [Mark.MISSING] * len(regions)
        xywh = candidates[:, :4].copy()
        xywh[:, :2] -= xywh[:, 2:4] / 2
        keep = cv2.dnn.NMSBoxes(xywh.tolist(), candidates[:, 4:6].max(axis=1).tolist(), 0.25, 0.4)
        hits: list[list[np.ndarray]] = [[] for _ in regions]
        for index in np.asarray(keep).ravel().astype(int):
            x, y, _, _, _, _ = candidates[index]
            x, y = (x - left) / scale, (y - top) / scale
            matches = [key for key, region in enumerate(regions) if self.contains(region, x, y)]
            if len(matches) == 1:
                hits[matches[0]].append(candidates[index, 4:6])
        return [self.detection_mark(options) for options in hits]

    @staticmethod
    def contains(region: Region, x: float, y: float) -> bool:
        box = region.box
        if not (box.x <= x <= box.x + box.width and box.y <= y <= box.y + box.height):
            return False
        if region.outline is None:
            return True
        ox, oy, width, height = cv2.boundingRect(region.outline)
        padding = max(2, max(width, height) / 3)
        return (ox - padding <= x - box.x <= ox + width + padding
                and oy - padding <= y - box.y <= oy + height + padding)

    @staticmethod
    def detection_mark(hits: list[np.ndarray]) -> Mark:
        if not hits:
            return Mark.MISSING
        if len(hits) != 1:
            return Mark.UNCERTAIN
        checked, empty = hits[0]
        if max(checked, empty) < 0.6 or abs(checked - empty) < 0.15:
            return Mark.UNCERTAIN
        return Mark.FILLED if checked > empty else Mark.EMPTY
