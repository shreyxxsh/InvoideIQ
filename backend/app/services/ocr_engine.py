"""OCR engines behind one small interface so they can be swapped/compared.

PaddleOCR's API differs between 2.x (`ocr.ocr`) and 3.x (`ocr.predict`);
both are handled here. Imports are lazy so the rest of the app (digital PDFs,
tests) works without PaddleOCR installed.
"""
from __future__ import annotations

import os
from abc import ABC, abstractmethod

import numpy as np

from .layout import sort_reading_order
from .ocr_types import InvoiceProcessingError, TextLine


class OCREngine(ABC):
    name: str = "base"

    @abstractmethod
    def recognize(self, image: np.ndarray) -> list[TextLine]:
        """Return text lines (BGR image in, boxes in image pixels out)."""


def to_text_line(poly, text: str, conf: float) -> TextLine | None:
    text = (text or "").strip()
    if not text:
        return None
    pts = np.asarray(poly, dtype=float).reshape(-1, 2)
    box = [float(pts[:, 0].min()), float(pts[:, 1].min()),
           float(pts[:, 0].max()), float(pts[:, 1].max())]
    return TextLine(text, box, round(float(conf), 4), pts.tolist())


class PaddleOCREngine(OCREngine):
    name = "paddleocr"

    def __init__(self, lang: str = "en", min_confidence: float = 0.0):
        self.lang = lang
        self.min_confidence = min_confidence
        self._ocr = None
        self._major = 3

    def _load(self) -> None:
        if self._ocr is not None:
            return
        # Skip Paddle's slow model-host connectivity check on startup.
        os.environ.setdefault("PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK", "True")
        try:
            import paddleocr
            from importlib.metadata import version
        except ImportError as exc:
            raise InvoiceProcessingError(
                "PaddleOCR is not installed. Run: pip install paddlepaddle "
                "paddleocr  (see README for pinned versions)."
            ) from exc

        self._major = int(version("paddleocr").split(".")[0])
        if self._major >= 3:
            self._ocr = paddleocr.PaddleOCR(
                lang=self.lang,
                use_doc_orientation_classify=False,
                use_doc_unwarping=False,
                use_textline_orientation=True,
                enable_mkldnn=False,
            )
        else:
            self._ocr = paddleocr.PaddleOCR(
                use_angle_cls=True, lang=self.lang, show_log=False)

    def recognize(self, image: np.ndarray) -> list[TextLine]:
        self._load()
        lines: list[TextLine] = []

        if self._major >= 3:
            for res in self._ocr.predict(image):
                data = res.get("res", res)
                texts = data.get("rec_texts", [])
                scores = data.get("rec_scores", [])
                polys = data.get("rec_polys")
                if polys is None or len(polys) == 0:
                    polys = data.get("dt_polys", [])
                for poly, text, conf in zip(polys, texts, scores, strict=False):   # OCR output; tolerate a short list
                    line = to_text_line(poly, text, conf)
                    if line:
                        lines.append(line)
        else:
            result = self._ocr.ocr(image, cls=True)
            for item in (result[0] if result else None) or []:
                poly, (text, conf) = item
                line = to_text_line(poly, text, conf)
                if line:
                    lines.append(line)

        lines = [l for l in lines if l.confidence >= self.min_confidence]
        return sort_reading_order(lines)


def get_engine(name: str = "paddleocr", lang: str = "en") -> OCREngine:
    if name == "paddleocr":
        return PaddleOCREngine(lang=lang)
    if name == "rapidocr":
        from .ocr_engine_rapid import RapidOCREngine   # lazy: optional dependency
        return RapidOCREngine()
    raise InvoiceProcessingError(f"Unknown OCR engine: {name!r}")
