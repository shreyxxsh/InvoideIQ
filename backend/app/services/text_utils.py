"""Small text helpers shared by the extractor."""
from __future__ import annotations

import re
from datetime import date
from typing import Optional

_CURRENCY = re.compile(r"(?<![A-Za-z])(?:rs\.?|inr|rm|myr|usd)(?![A-Za-z])|[₹$]", re.I)
_DROPPED_DECIMAL = re.compile(r"-?\d{1,6}\s\d{2}")      # '66 15': OCR lost the decimal point
_AMOUNT_OK = re.compile(r"\d{1,3}(?:,\d{2,3})+(?:\.\d+)?|\d+(?:\.\d+)?")


def fix_digits(s: str) -> str:
    """Repair common OCR letter/digit swaps, only inside mostly-numeric text."""
    core = re.sub(r"[\s.,₹%-]", "", s)
    if core and sum(c.isdigit() for c in core) / len(core) >= 0.6:
        return s.translate(str.maketrans("OoDlI|", "000111"))
    return s


def has_dropped_decimal(s: Optional[str]) -> bool:
    """True for '66 15' - a space where the decimal point should be (common OCR slip on thermal receipts)."""
    return bool(s) and bool(_DROPPED_DECIMAL.fullmatch(_CURRENCY.sub("", s).strip()))


def parse_amount(s: Optional[str], tax_code: bool = False) -> Optional[float]:
    """'₹ 1,234.50' -> 1234.5 ; '(12.00)' / '-12.00' -> negative ; else None.

    '66 15' is read as 66.15. With tax_code=True a trailing GST code is ignored
    ('5.40 SR', '17.20Z') - only used for line-item cells, where such codes are printed."""
    if s is None:
        return None
    t = _CURRENCY.sub("", s).strip()
    if tax_code:
        t = re.sub(r"\s*[A-Za-z]{1,2}$", "", t)
    if _DROPPED_DECIMAL.fullmatch(t):
        t = t.replace(" ", ".")
    t = t.replace(" ", "").replace("/-", "")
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


def _year_from_run(run: str) -> Optional[int]:
    """Year from the digits after 'dd/mm/'. OCR often glues the time on: '20188:13' -> 2018, '1819:14' -> 18 (+ '19:14')."""
    if len(run) >= 4 and 1990 <= int(run[:4]) <= 2100:
        return int(run[:4])
    if len(run) >= 2 and len(run) != 3:
        return 2000 + int(run[:2])
    return None


def _mk(y: Optional[int], m: int, d: int) -> Optional[date]:
    if y is None:
        return None
    if y < 100:
        y += 2000
    if not 1990 <= y <= date.today().year + 1:        # '1709-05-20', '2032-03-12' are OCR junk, not invoice dates
        return None
    try:
        return date(y, m, d)
    except ValueError:
        return None


_DATE_PATTERNS = [
    (re.compile(r"(?<!\d)(\d{4})\s*[/\-.]\s*(\d{1,2})\s*[/\-.]\s*(\d{1,2})(?!\d)"), lambda g: _mk(int(g[0]), int(g[1]), int(g[2]))),
    (re.compile(r"(?<!\d)(\d{1,2})\s*[/\-.]\s*(\d{1,2})\s*[/\-.]\s*(\d{2,6})"), lambda g: _mk(_year_from_run(g[2]), int(g[1]), int(g[0]))),
    (re.compile(r"(?<!\d)(\d{1,2})(?:st|nd|rd|th)?[\s\-/.,]*([A-Za-z]{3,9})[\s\-/.,]*(\d{2,6})"),
     lambda g: _mk(_year_from_run(g[2]), _MONTHS.get(g[1][:3].lower(), 0), int(g[0]))),
    (re.compile(r"\b([A-Za-z]{3,9})[\s\-/.]*(\d{1,2})(?:st|nd|rd|th)?,?\s*(\d{4})(?!\d)"),
     lambda g: _mk(int(g[2]), _MONTHS.get(g[0][:3].lower(), 0), int(g[1]))),
]
_COMPACT_DATE = re.compile(r"(?<!\d)(\d{2})(\d{2})(20\d{2})(?!\d)")        # 27032018


def parse_date(text: str, compact: bool = False) -> tuple[Optional[date], Optional[str]]:
    """Find the first valid date. Numeric dates are read DAY-first (Indian/Malaysian).

    Every start position is tried, so a real date that overlaps a bogus match
    ('ORD#50 -REG #19- 18/01/2018') is still found. compact=True also accepts
    ddmmyyyy with no separators ('27032018')."""
    t = text if re.search(r"[A-Za-z]{3,}", text) else fix_digits(text)
    for rx, build in _DATE_PATTERNS + ([(_COMPACT_DATE, lambda g: _mk(int(g[2]), int(g[1]), int(g[0])))] if compact else []):
        pos = 0
        while (m := rx.search(t, pos)):
            d = build(m.groups())
            if d:
                return d, m.group(0)
            pos = m.start() + 1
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
