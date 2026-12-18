"""Turn a bag of positioned text lines into readable, reading-order text."""
from __future__ import annotations

from .ocr_types import TextLine


def sort_reading_order(lines: list[TextLine]) -> list[TextLine]:
    """Sort top-to-bottom, left-to-right, tolerating small vertical jitter."""
    return [l for row in group_rows(lines) for l in row]


def group_rows(lines: list[TextLine]) -> list[list[TextLine]]:
    """Cluster boxes that sit on the same visual row (e.g. table cells)."""
    if not lines:
        return []
    ordered = sorted(lines, key=lambda l: (l.bbox[1] + l.bbox[3]) / 2)
    rows: list[list[TextLine]] = [[ordered[0]]]
    for line in ordered[1:]:
        row = rows[-1]
        row_cy = sum((l.bbox[1] + l.bbox[3]) / 2 for l in row) / len(row)
        row_h = sum(l.bbox[3] - l.bbox[1] for l in row) / len(row)
        cy = (line.bbox[1] + line.bbox[3]) / 2
        if abs(cy - row_cy) <= 0.5 * max(row_h, 1.0):
            row.append(line)
        else:
            rows.append([line])
    return [sorted(r, key=lambda l: l.bbox[0]) for r in rows]


def lines_to_text(lines: list[TextLine]) -> str:
    """Join rows with newlines; cells in a row are separated by two spaces."""
    return "\n".join("  ".join(l.text for l in row) for row in group_rows(lines))
