"""OpenCV preprocessing for scanned invoices / photos.

Deep-learning OCR (PaddleOCR) usually does *worse* on hard-binarised images,
so we keep colour/greyscale and only apply gentle clean-up. Every step is
reported so we can later measure "OCR with vs without preprocessing"
(Section 8 of the project plan).

Defaults are deliberately minimal (resize + deskew). Denoising and contrast
enhancement are OPT-IN: on thermal receipts the non-local-means denoise erased
the tiny decimal points ("66.15" became "66 15"), costing ~10% of the amounts
on a 6-receipt benchmark, and gave no benefit on noisy scans.

NOTE: deskew/resizing change geometry, so OCR bounding boxes are in the
coordinate space of the *preprocessed* image.
"""
from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np

from .ocr_types import InvoiceProcessingError

MIN_LONG_SIDE = 1500    # upscale smaller images so small print is legible
MAX_LONG_SIDE = 4000    # downscale huge images (speed / memory)
DESKEW_MIN_ANGLE = 0.5  # degrees; ignore smaller tilts
DESKEW_MAX_ANGLE = 10.0


def load_image(path: str | Path) -> np.ndarray:
    """Read an image as BGR. Uses imdecode so Windows/unicode paths work."""
    data = np.fromfile(str(path), dtype=np.uint8)
    img = cv2.imdecode(data, cv2.IMREAD_COLOR)  # honours EXIF orientation
    if img is None:
        raise InvoiceProcessingError(f"Could not decode image: {path}")
    return img


def save_image(path: str | Path, img: np.ndarray) -> None:
    ok, buf = cv2.imencode(Path(path).suffix or ".png", img)
    if not ok:
        raise InvoiceProcessingError(f"Could not encode image for {path}")
    buf.tofile(str(path))


def estimate_skew_angle(img: np.ndarray) -> float:
    """Return the rotation (degrees, OpenCV convention) that straightens text.

    Projection-profile method: the correct angle makes text rows line up, which
    maximises the variance of the row-sum histogram.
    """
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
    scale = 800 / max(gray.shape[1], 1)
    if scale < 1:
        gray = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    _, binary = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    if cv2.countNonZero(binary) < 200:   # blank page
        return 0.0

    h, w = binary.shape
    center = (w / 2, h / 2)

    def score(angle: float) -> float:
        m = cv2.getRotationMatrix2D(center, angle, 1.0)
        rot = cv2.warpAffine(binary, m, (w, h), flags=cv2.INTER_NEAREST)
        return float(np.var(rot.sum(axis=1, dtype=np.float64)))

    coarse = np.arange(-DESKEW_MAX_ANGLE, DESKEW_MAX_ANGLE + 0.01, 1.0)
    best = max(coarse, key=score)
    fine = np.arange(best - 1.0, best + 1.01, 0.25)
    return float(max(fine, key=score))


def rotate_image(img: np.ndarray, angle: float) -> np.ndarray:
    h, w = img.shape[:2]
    m = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1.0)
    return cv2.warpAffine(img, m, (w, h), flags=cv2.INTER_CUBIC,
                          borderMode=cv2.BORDER_CONSTANT,
                          borderValue=(255, 255, 255))


def preprocess(img: np.ndarray, *, deskew: bool = True, denoise: bool = False,
               enhance_contrast: bool = False) -> tuple[np.ndarray, list[str]]:
    """Apply gentle clean-up. Returns (image, list of steps applied)."""
    steps: list[str] = []
    out = img

    long_side = max(out.shape[:2])
    if long_side < MIN_LONG_SIDE:
        f = MIN_LONG_SIDE / long_side
        out = cv2.resize(out, None, fx=f, fy=f, interpolation=cv2.INTER_CUBIC)
        steps.append(f"upscale x{f:.2f}")
    elif long_side > MAX_LONG_SIDE:
        f = MAX_LONG_SIDE / long_side
        out = cv2.resize(out, None, fx=f, fy=f, interpolation=cv2.INTER_AREA)
        steps.append(f"downscale x{f:.2f}")

    if deskew:
        angle = estimate_skew_angle(out)
        if DESKEW_MIN_ANGLE <= abs(angle) <= DESKEW_MAX_ANGLE:
            out = rotate_image(out, angle)
            steps.append(f"deskew {angle:+.2f}deg")

    if denoise:
        out = cv2.fastNlMeansDenoisingColored(out, None, 5, 5, 7, 21)
        steps.append("denoise")

    if enhance_contrast:
        lab = cv2.cvtColor(out, cv2.COLOR_BGR2LAB)
        l, a, b = cv2.split(lab)
        l = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(l)
        out = cv2.cvtColor(cv2.merge((l, a, b)), cv2.COLOR_LAB2BGR)
        steps.append("clahe")

    return out, steps
