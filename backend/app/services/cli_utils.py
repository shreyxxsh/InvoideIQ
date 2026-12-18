"""Helpers shared by ocr_cli.py and invoice_cli.py."""
from __future__ import annotations

import json
from pathlib import Path

from .ocr_types import DocumentResult


def collect_files(inputs: list[str], extensions: set[str], skip_suffix: str | None = None) -> list[Path]:
    """Expand files/folders into a list of files with a supported extension."""
    files: list[Path] = []
    for item in inputs:
        p = Path(item)
        if p.is_dir():
            files += sorted(f for f in p.iterdir() if f.suffix.lower() in extensions
                            and not (skip_suffix and f.name.endswith(skip_suffix)))
        else:
            files.append(p)
    return files


def save_ocr_outputs(doc: DocumentResult, stem: str, out_dir: Path) -> tuple[Path, Path]:
    """Write <stem>.json (full OCR result) and <stem>.txt (plain text)."""
    j, t = out_dir / f"{stem}.json", out_dir / f"{stem}.txt"
    j.write_text(json.dumps(doc.to_dict(), indent=2, ensure_ascii=False), encoding="utf-8")
    t.write_text(doc.full_text, encoding="utf-8")
    return j, t
