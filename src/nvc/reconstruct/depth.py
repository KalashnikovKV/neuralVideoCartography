from __future__ import annotations

from typing import Any

import numpy as np

DEFAULT_DEPTH_MODEL = "depth-anything/Depth-Anything-V2-Small-hf"


class DepthEstimator:
    """Depth Anything V2 via Hugging Face transformers (MPS/CUDA when available)."""

    def __init__(self, model_name: str = DEFAULT_DEPTH_MODEL) -> None:
        self._model_name = model_name
        self._processor = None
        self._model = None
        self._device = None

    def estimate(
        self, bgr: np.ndarray, *, max_width: int = 518, normalize: bool = True
    ) -> np.ndarray:
        import cv2

        # The monocular depth model is the optional extra [full]; CI installs without it.
        import torch  # pyright: ignore[reportMissingImports]

        processor, model, device = self._ensure_loaded()

        resized = _resize_for_depth(bgr, max_width=max_width)
        rgb = cv2.cvtColor(resized, cv2.COLOR_BGR2RGB)

        inputs = processor(images=rgb, return_tensors="pt")
        inputs = {key: value.to(device) for key, value in inputs.items()}

        with torch.inference_mode():
            outputs = model(**inputs)
            prediction = torch.nn.functional.interpolate(
                outputs.predicted_depth.unsqueeze(1),
                size=rgb.shape[:2],
                mode="bicubic",
                align_corners=False,
            ).squeeze()

        depth = prediction.detach().cpu().numpy().astype(np.float32)

        if depth.shape != bgr.shape[:2]:
            depth = cv2.resize(depth, (bgr.shape[1], bgr.shape[0]), interpolation=cv2.INTER_LINEAR)

        if normalize:
            depth -= depth.min()
            depth /= depth.max() + 1e-8
        return depth

    def _ensure_loaded(self) -> tuple[Any, Any, Any]:
        """Load the model once; return processor, model and device."""
        if self._processor is not None and self._model is not None:
            return self._processor, self._model, self._device

        # The monocular depth model is the optional extra [full]; CI installs without it.
        import torch  # pyright: ignore[reportMissingImports]
        from transformers import (  # pyright: ignore[reportMissingImports]
            AutoImageProcessor,
            AutoModelForDepthEstimation,
        )

        if torch.cuda.is_available():
            device = torch.device("cuda")
        elif torch.backends.mps.is_available():
            device = torch.device("mps")
        else:
            device = torch.device("cpu")

        processor = AutoImageProcessor.from_pretrained(self._model_name)
        model = AutoModelForDepthEstimation.from_pretrained(self._model_name)
        model.to(device).eval()

        self._processor = processor
        self._model = model
        self._device = device
        return processor, model, device


def depth_to_metric(depth_normalized: np.ndarray, *, near: float, far: float) -> np.ndarray:
    """Convert normalized depth output to metric Z distances."""
    return near + (1.0 - depth_normalized) * (far - near)


def _resize_for_depth(bgr: np.ndarray, *, max_width: int) -> np.ndarray:
    import cv2

    height, width = bgr.shape[:2]
    if width <= max_width:
        return bgr

    scale = max_width / width
    new_size = (max_width, int(height * scale))
    return cv2.resize(bgr, new_size, interpolation=cv2.INTER_AREA)
