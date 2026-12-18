"""Small text helpers shared by the extractor."""
from __future__ import annotations

import re
from datetime import date
from typing import Optional

_CURRENCY = re.compile(r"(?<![A-Za-z])(?:rs\.?|inr)(?![A-Za-z])|₹", re.I)
_AMOUNT_OK = re.compile(r"\d{1,3}(?:,\d{2,3})+(?:\.\d+)?|\d+(?:\.\d+)?")


def fix_digits(s: str) -> str:
    """Repair common OCR letter/digit swaps, only inside mostly-numeric text."""
    core = re.sub(r"[\s.,₹%-]", "", s)
    if core and sum(c.isdigit() for c in core) / len(core) >= 0.6:
        return s.translate(str.maketrans("OoDlI|", "000111"))
    return s


def parse_amount(s: Optional[str]) -> Optional[float]:
    """'₹ 1,234.50' -> 1234.5 ; '(12.00)' / '-12.00' -> negative ; else None."""
    if s is None:
        return None
    t = _CURRENCY.sub("", s).replace(" ", "").replace("/-", "")
    t = fix_digits(t)
    neg = t.startswith("-") or (t.startswith("(") and t.endswith(")"))
    t = t.strip("()-")
    if not _AMOUNT_OK.fullmatch(t):
        return None
    v = float(t.replace(",", ""))
    return -v if neg else v


def parse_percent(s: Optional[str]) -> Optional[float]:
    if s is None:
        return None
    return parse_amount(s.replace("%", ""))


_MONTHS = {m: i for i, m in enumerate(
    "jan feb mar apr may jun jul aug sep oct nov dec".split(), 1)}


def _mk(y: int, m: int, d: int) -> Optional[date]:
    if y < 100:
        y += 2000
    try:
        return date(y, m, d)
    except ValueError:
        return None


def parse_date(text: str) -> tuple[Optional[date], Optional[str]]:
    """Find the first valid date. Numeric dates are read DAY-first (Indian)."""
    t = text if re.search(r"[A-Za-z]{3,}", text) else fix_digits(text)
    pats = [
        (r"\b(\d{4})\s*[/\-.]\s*(\d{1,2})\s*[/\-.]\s*(\d{1,2})\b", lambda g: _mk(int(g[0]), int(g[1]), int(g[2]))),
        (r"\b(\d{1,2})\s*[/\-.]\s*(\d{1,2})\s*[/\-.]\s*(\d{4}|\d{2})\b", lambda g: _mk(int(g[2]), int(g[1]), int(g[0]))),
        (r"\b(\d{1,2})(?:st|nd|rd|th)?[\s\-/.,]*([A-Za-z]{3,9})[\s\-/.,]*(\d{4}|\d{2})\b",
         lambda g: _mk(int(g[2]), _MONTHS.get(g[1][:3].lower(), 0), int(g[0]))),
        (r"\b([A-Za-z]{3,9})[\s\-/.]*(\d{1,2})(?:st|nd|rd|th)?,?\s*(\d{4})\b",
         lambda g: _mk(int(g[2]), _MONTHS.get(g[0][:3].lower(), 0), int(g[1]))),
    ]
    for rx, build in pats:
        for m in re.finditer(rx, t):
            d = build(m.groups())
            if d:
                return d, m.group(0)
    return None, None


# ---- GSTIN ---------------------------------------------------------------
_GST_CHARS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
GSTIN_RX = re.compile(r"(?<![A-Z0-9])\d{2}[A-Z]{5}\d{4}[A-Z][A-Z0-9]Z[A-Z0-9]")


def gstin_checksum_ok(g: str) -> bool:
    """Validate the 15th (check) character of a GSTIN."""
    g = g.upper()
    if len(g) != 15 or any(c not in _GST_CHARS for c in g):
        return False
    total = 0
    for i, c in enumerate(g[:14]):
        p = _GST_CHARS.index(c) * (1 if i % 2 == 0 else 2)
        total += p // 36 + p % 36
    return _GST_CHARS[(36 - total % 36) % 36] == g[14]


# ---- spacing -------------------------------------------------------------
def restore_spaces(text: str) -> str:
    """Re-insert spaces some OCR engines drop ('GreenMartTraders').

    Only used for RapidOCR output (see extract_invoice) - never for PaddleOCR or
    digital-PDF text, which keep their spaces. Deliberately conservative: only splits after a lowercase run of 3+ letters
    before a capital, and letters->digits after 2+ lowercase letters, and only
    in tokens that are not emails/URLs. 'iPhone', 'McDonald' are left alone.
    """
    out = []
    for tok in re.split(r"(\s+)", text):
        if tok.isspace() or "@" in tok or "www" in tok.lower() or "http" in tok.lower():
            out.append(tok)
            continue
        tok = re.sub(r"^M/s(?=[A-Z])", "M/s ", tok)
        tok = re.sub(r"(?<=[a-z]{3})(?=[A-Z])", " ", tok)
        tok = re.sub(r"(?<=[a-z]{2})(?=\d)", " ", tok)
        out.append(tok)
    return "".join(out)
