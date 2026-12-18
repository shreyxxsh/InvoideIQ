"""Optional second OCR engine: RapidOCR (PaddleOCR models run through ONNX).

Much lighter than PaddlePaddle: no oneDNN issues, fast on CPU, models are
bundled in the pip package (no download). Install with:
    python -m pip install rapidocr-onnxruntime
"""
from __future__ import annotations

import numpy as np

from .layout import sort_reading_order
from .ocr_engine import OCREngine, to_text_line
from .ocr_types import InvoiceProcessingError, TextLine


class RapidOCREngine(OCREngine):
    name = "rapidocr"

    def __init__(self, min_confidence: float = 0.0):
        self.min_confidence = min_confidence
        self._ocr = None

    def _load(self) -> None:
        if self._ocr is None:
            try:
                from rapidocr_onnxruntime import RapidOCR
            except ImportError as exc:
                raise InvoiceProcessingError(
                    "RapidOCR is not installed. Run: python -m pip install rapidocr-onnxruntime"
                ) from exc
            self._ocr = RapidOCR()

    def recognize(self, image: np.ndarray) -> list[TextLine]:
        self._load()
        result, _ = self._ocr(image)
        lines: list[TextLine] = []
        for poly, text, conf in result or []:
            line = to_text_line(poly, text, float(conf))
            if line and line.confidence >= self.min_confidence:
                lines.append(line)
        return sort_reading_order(lines)

