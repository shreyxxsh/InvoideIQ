"""Rule-based invoice field + line-item extraction (Milestone 2).

Works purely from OCR/PDF *text cells with bounding boxes* (the Milestone 1
output), so digital PDFs and scanned images take the same path. Label regexes
use \\s* between words because OCR engines often drop spaces
('InvoiceNo:GM-2026-204').
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Optional

from .invoice_types import FIELD_NAMES, ExtractedInvoice, Field, LineItem
from .layout import group_rows
from .ocr_types import DocumentResult, PageResult, TextLine
from .text_utils import GSTIN_RX, parse_amount, parse_date, parse_percent, restore_spaces

EXTRACTOR_VERSION = "0.1-rule-based"


# --------------------------------------------------------------------------
# geometry helpers
# --------------------------------------------------------------------------
def _h(l: TextLine) -> float:
    return max(l.bbox[3] - l.bbox[1], 1.0)


def _vov(a: TextLine, b: TextLine) -> float:
    """Vertical overlap as a fraction of the shorter box."""
    ov = min(a.bbox[3], b.bbox[3]) - max(a.bbox[1], b.bbox[1])
    return max(ov, 0) / min(_h(a), _h(b))


def _xov(a: TextLine, b: TextLine) -> float:
    ov = min(a.bbox[2], b.bbox[2]) - max(a.bbox[0], b.bbox[0])
    return max(ov, 0) / max(min(a.bbox[2] - a.bbox[0], b.bbox[2] - b.bbox[0]), 1.0)


def right_neighbor(label: TextLine, lines: list[TextLine]) -> Optional[TextLine]:
    c = [l for l in lines if l is not label and l.bbox[0] >= label.bbox[2] - 5 and _vov(label, l) >= 0.5]
    return min(c, key=lambda l: l.bbox[0], default=None)


def below_neighbor(label: TextLine, lines: list[TextLine], gap: float = 2.5) -> Optional[TextLine]:
    c = [l for l in lines if l is not label and l.bbox[1] >= label.bbox[3] - 3
         and _xov(label, l) >= 0.3 and l.bbox[1] - label.bbox[3] <= gap * _h(label)]
    return min(c, key=lambda l: l.bbox[1], default=None)


def _make_field(value, src: list[Optional[TextLine]], page: int, method: str,
                raw: Optional[str] = None, penalty: float = 1.0) -> Field:
    src = [s for s in src if s]
    conf = min((s.confidence for s in src), default=0.0) * penalty
    bbox = None
    if src:
        bbox = [min(s.bbox[0] for s in src), min(s.bbox[1] for s in src),
                max(s.bbox[2] for s in src), max(s.bbox[3] for s in src)]
    return Field(value=value, raw=raw, confidence=round(conf, 3), method=method,
                 page=page, bbox=[round(b, 1) for b in bbox] if bbox else None)


# --------------------------------------------------------------------------
# invoice number / date
# --------------------------------------------------------------------------
INV_NO_LABEL = re.compile(
    r"(?:tax\s*)?(?:invoice|inv|bill)\s*(?:no|number|num|#)\b\.?\s*[:\-#.]*\s*(.*)$", re.I)
_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9\-/._]*")


def _clean_token(s: Optional[str]) -> Optional[str]:
    if not s:
        return None
    m = _TOKEN.match(s.strip())
    if not m:
        return None
    t = m.group(0).rstrip(".-/_")
    return t if re.search(r"\d", t) else None


def _find_invoice_number(pages: list[PageResult]) -> Field:
    for pg in pages:
        for ln in pg.lines:
            m = INV_NO_LABEL.search(ln.text)
            if not m:
                continue
            src, tok = [ln], _clean_token(m.group(1))
            if not tok:
                nb = right_neighbor(ln, pg.lines)
                tok, src = (_clean_token(nb.text), [ln, nb]) if nb else (None, src)
            if not tok:
                nb = below_neighbor(ln, pg.lines)
                tok, src = (_clean_token(nb.text), [ln, nb]) if nb else (None, src)
            if tok:
                return _make_field(tok, src, pg.page, "label", raw=ln.text)
    return Field()


_INV_DATE = re.compile(r"invoice\s*date\s*[:\-]?\s*(.*)$", re.I)
_ANY_DATE = re.compile(r"(?<![A-Za-z])date\s*[:\-]?\s*(.*)$", re.I)
_BAD_DATE_PREFIX = re.compile(r"(due|ship\w*|deliver\w*|order|p\.?o|supply|dispatch|payment|way|lr|issue|expiry)\s*$", re.I)


def _find_invoice_date(pages: list[PageResult]) -> Field:
    for rx in (_INV_DATE, _ANY_DATE):
        for pg in pages:
            for ln in pg.lines:
                m = rx.search(ln.text)
                if not m:
                    continue
                if rx is _ANY_DATE and (_BAD_DATE_PREFIX.search(ln.text[:m.start()])
                                        or m.group(1).lower().startswith("of")):
                    continue
                d, raw = parse_date(m.group(1))
                src = [ln]
                if not d:
                    for nb in (right_neighbor(ln, pg.lines), below_neighbor(ln, pg.lines)):
                        if nb and parse_date(nb.text)[0]:
                            d, raw = parse_date(nb.text)
                            src = [ln, nb]
                            break
                if d:
                    return _make_field(d.isoformat(), src, pg.page, "label", raw=raw)
    # last resort: any date on page 1
    for pg in pages[:1]:
        for ln in pg.lines:
            d, raw = parse_date(ln.text)
            if d:
                return _make_field(d.isoformat(), [ln], pg.page, "regex_unlabeled", raw=raw, penalty=0.5)
    return Field()


# --------------------------------------------------------------------------
# parties: GSTIN, supplier, customer
# --------------------------------------------------------------------------
_BUYER_MARKERS = [r"bill(?:ed)?\s*to", r"buyer", r"customer", r"sold\s*to",
                  r"details\s*of\s*receiver", r"receiver", r"recipient",
                  r"consignee|ship(?:ped)?\s*to"]
_ANY_MARKER = re.compile("^(?:" + "|".join(_BUYER_MARKERS) + ")", re.I)


def _is_below_marker(g: TextLine, m: TextLine, pg: PageResult) -> bool:
    return (g.bbox[1] >= m.bbox[1] - 2 and g.bbox[1] - m.bbox[3] < 0.3 * pg.height
            and m.bbox[0] - 0.03 * pg.width <= g.bbox[0] <= m.bbox[0] + 0.45 * pg.width)


def _find_gstins(pages: list[PageResult]) -> tuple[Field, Field]:
    supplier, customer = Field(), Field()
    for pg in pages:
        markers = [l for l in pg.lines if _ANY_MARKER.match(l.text.strip())]
        for ln in pg.lines:
            for m in GSTIN_RX.finditer(ln.text.upper()):
                g = m.group(0)
                is_cust = any(_is_below_marker(ln, mk, pg) for mk in markers if mk is not ln)
                f = _make_field(g, [ln], pg.page, "regex", raw=ln.text)
                if is_cust and customer.value is None:
                    customer = f
                elif not is_cust and supplier.value is None:
                    supplier = f
    if supplier.value is None:   # loose: labelled but malformed (OCR errors)
        for pg in pages:
            for ln in pg.lines:
                m = re.search(r"gstin(?:/uin)?\s*[:\-]?\s*([A-Z0-9 ]{14,17})", ln.text.upper())
                if m:
                    g = re.sub(r"\s", "", m.group(1))[:15]
                    supplier = _make_field(g, [ln], pg.page, "label_loose", raw=ln.text, penalty=0.4)
                    break
            if supplier.value:
                break
    return supplier, customer


_STOP_TITLE = re.compile(
    r"(?:original|duplicate|triplicate)?(?:forrecipient|forsupplier)?(?:tax|retail|gst|proforma|sales)?"
    r"(?:invoice|billofsupply|cashmemo|creditnote|debitnote)(?:original|duplicate|triplicate)?")
_COMPANY = re.compile(
    r"pvt|private|ltd|limited|llp|inc\b|corp|company|traders|trading|enterprise|industries|"
    r"distributor|agenc|stores?\b|mart|solutions|services|systems|technolog|exports?|imports?|"
    r"associates|brothers|bros|electronics|foods|pharma|logistics", re.I)
_NOT_NAME = re.compile(r"@|www|http|gstin|phone|tel\b|mobile|e-?mail|pan\b|invoice|date|state|address|:", re.I)


def _supplier_labeled(pages: list[PageResult]) -> Field:
    rx = re.compile(r"^(?:supplier|vendor|sold\s*by|seller|billed\s*by|from)(?:\s*name)?\s*[:\-]\s*(.*)$", re.I)
    for pg in pages:
        for ln in pg.lines:
            m = rx.match(ln.text.strip())
            if m:
                name, src = m.group(1).strip(), [ln]
                if len(name) < 2:
                    nb = right_neighbor(ln, pg.lines) or below_neighbor(ln, pg.lines)
                    name, src = (nb.text.strip(), [ln, nb]) if nb else ("", src)
                if re.search(r"[A-Za-z]{2}", name):
                    return _make_field(name, src, pg.page, "label", raw=ln.text)
    return Field()


def _find_supplier_name(pages: list[PageResult]) -> Field:
    f = _supplier_labeled(pages)
    if f.value:
        return f
    if not pages:
        return Field()
    pg = pages[0]

    def ok(l: TextLine) -> bool:
        letters = re.sub(r"[^a-z]", "", l.text.lower())
        digits = sum(c.isdigit() for c in l.text)
        return (len(letters) >= 3 and digits <= 3 and not _NOT_NAME.search(l.text)
                and not _STOP_TITLE.fullmatch(letters) and not _ANY_MARKER.match(l.text.strip()))

    top = [l for l in pg.lines if l.bbox[1] < 0.35 * pg.height and ok(l)]
    if top:
        best = max(top, key=lambda l: _h(l) * (1.5 if _COMPANY.search(l.text) else 1.0))
        return _make_field(best.text.strip(), [best], pg.page, "heuristic",
                           raw=best.text, penalty=0.85 if _COMPANY.search(best.text) else 0.6)
    foot = [l for l in pg.lines if l.bbox[1] > 0.75 * pg.height and ok(l) and _COMPANY.search(l.text)
            and re.search(r"ltd|limited|pvt|llp|inc", l.text, re.I)]
    if foot:
        best = max(foot, key=_h)
        return _make_field(best.text.strip(), [best], pg.page, "heuristic_footer",
                           raw=best.text, penalty=0.4)
    return Field()


def _find_customer_name(pages: list[PageResult]) -> Field:
    skip = re.compile(r"^(address|addr|phone|ph\b|mob|mobile|gstin|pan\b|state|e-?mail|tel|invoice|date|same\s*as)", re.I)
    for marker_rx in _BUYER_MARKERS:
        mrx = re.compile(r"^(?:" + marker_rx + r")(.*)$", re.I)
        for pg in pages:
            for mk in pg.lines:
                m = mrx.match(mk.text.strip())
                if not m:
                    continue
                rest = re.sub(r"\([^)]*\)", "", m.group(1))
                rest = re.sub(r"^\s*(?:name\b\s*)?[:\-]*\s*", "", rest, flags=re.I).strip(" :-")
                if len(re.findall(r"[A-Za-z]", rest)) >= 2 and not skip.match(rest):
                    return _make_field(rest, [mk], pg.page, "label", raw=mk.text, penalty=0.9)
                cands = sorted((l for l in pg.lines if l is not mk and l.bbox[1] > mk.bbox[3] - 2
                                and l.bbox[1] - mk.bbox[3] < 6 * _h(mk)
                                and mk.bbox[0] - 0.03 * pg.width <= l.bbox[0] <= mk.bbox[0] + 0.40 * pg.width),
                               key=lambda l: l.bbox[1])
                for c in cands:
                    t = c.text.strip()
                    nm = re.match(r"^name\b\s*[:\-]?\s*(.*)$", t, re.I)
                    if nm:
                        val, src = nm.group(1).strip(), [mk, c]
                        if len(val) < 2:
                            nb = right_neighbor(c, pg.lines)
                            val, src = (nb.text.strip(), [mk, c, nb]) if nb else ("", src)
                        if re.search(r"[A-Za-z]{2}", val):
                            return _make_field(val, src, pg.page, "position", raw=t, penalty=0.9)
                        continue
                    if skip.match(t) or t.endswith(":") or len(re.findall(r"[A-Za-z]", t)) < 2:
                        continue
                    return _make_field(t, [mk, c], pg.page, "position", raw=t, penalty=0.9)
    return Field()


# --------------------------------------------------------------------------
# labelled amounts (subtotal, taxes, totals)
# --------------------------------------------------------------------------
_PCT = r"(?:\s*@?\s*\d+(?:\.\d+)?\s*%)?"
LABELS = {
    "subtotal": [r"sub\s*-?\s*total", r"total\s*taxable(?:\s*(?:value|amount|amt))?",
                 r"taxable(?:\s*(?:value|amount|amt))?", r"net\s*amount", r"total\s*before\s*tax"],
    "discount_total": [r"(?:total\s*)?discounts?(?:\s*amount)?"],
    "cgst": [r"(?:total\s*)?cgst(?:\s*amount)?" + _PCT],
    "sgst": [r"(?:total\s*)?(?:sgst|utgst)(?:\s*amount)?" + _PCT],
    "igst": [r"(?:total\s*)?igst(?:\s*amount)?" + _PCT],
    "tax_amount": [r"total\s*(?:gst|tax)(?:\s*amount)?", r"(?:gst|tax)(?:\s*amount)?"],
    "grand_total": [r"grand\s*total", r"total\s*invoice\s*(?:value|amount)", r"invoice\s*(?:total|value|amount)"],
    "round_off": [r"round(?:ing)?\s*-?\s*off(?:\s*amount)?"],
    "_payable": [r"rounded\s*total", r"(?:net\s*)?(?:amount\s*)?payable", r"total\s*amount\s*payable",
                 r"amount\s*due", r"balance\s*due"],
    "_total": [r"total\s*amount", r"total", r"net\s*total"],
}
_SPLIT = re.compile(r"^(.*?[A-Za-z%)])\s*[:\-]?\s*((?:₹|rs\.?|inr)?\s*-?\(?\d[\d,]*(?:\.\d+)?\)?)\s*$", re.I)
_CUR = re.compile(r"\(?\s*(?:₹|(?<![a-z])rs\.?|(?<![a-z])inr)\s*\)?|\bin\s*(?:rs|inr)\b", re.I)


def _clean_label(s: str) -> str:
    return re.sub(r"[\s:\-]+$", "", _CUR.sub("", s.lower())).strip()


def _label_value(ln: TextLine) -> tuple[str, Optional[str]]:
    m = _SPLIT.match(ln.text.strip())
    if m and re.search(r"[A-Za-z]{2}", m.group(1)):
        return m.group(1), m.group(2)
    return ln.text, None


def _find_amount(pages: list[PageResult], patterns: list[str]) -> Field:
    for pat in patterns:                        # earlier pattern = higher priority
        crx = re.compile(pat, re.I)
        for pg in reversed(pages):              # totals live on the last page
            hits = []
            for ln in pg.lines:
                label, inline = _label_value(ln)
                if not crx.fullmatch(_clean_label(label)):
                    continue
                if inline is not None:
                    val, src = parse_amount(inline), [ln]
                else:
                    nb = right_neighbor(ln, pg.lines)
                    val, src = (parse_amount(nb.text), [ln, nb]) if nb else (None, [ln])
                if val is not None:
                    hits.append((ln.bbox[1], val, src))
            if hits:
                _, val, src = max(hits, key=lambda h: h[0])   # bottom-most
                return _make_field(round(val, 2), src, pg.page, "label", raw=" | ".join(s.text for s in src if s))
    return Field()


# --------------------------------------------------------------------------
# line-item table
# --------------------------------------------------------------------------
COLUMN_RULES = [
    ("hsn", r"hsn|sac|acs"), ("mrp", r"mrp"), ("taxable", r"taxable"), ("discount", r"disc"),
    ("cgst_rate", r"cgst.*%|%.*cgst"), ("sgst_rate", r"(?:sgst|utgst).*%|%.*(?:sgst|utgst)"),
    ("igst_rate", r"igst.*%|%.*igst"), ("cgst", r"cgst"), ("sgst", r"sgst|utgst"), ("igst", r"igst"),
    ("tax_rate", r"(?:gst|tax|vat)%|%(?:gst|tax)|(?:gst|tax|vat)rate"),
    ("qty", r"qty|quantity|qnty"), ("unit_price", r"rate|price"), ("uom", r"unit|uom"),
    ("total", r"total|amount|amt|value"),
    ("description", r"product|description|item|particular|goods|service|name"),
    ("sn", r"sn|sno|srno|slno|sr|sl|no|#|s/n|s/no|sr/no"),
]
NUMERIC_COLS = {"mrp", "unit_price", "discount", "taxable", "cgst", "sgst", "igst", "total", "qty"}
STOP_ROW = re.compile(
    r"(?:column\s*)?totals?|sub\s*-?\s*total|grand\s*total|total\s*(?:invoice\s*)?(?:amount|value)?|"
    r"amount\s*in\s*words.*|bank\s*details|terms.*|(?:gst|tax|hsn)\s*summary|declaration.*|rupees.*", re.I)


def _column_of(text: str) -> Optional[str]:
    h = re.sub(r"[\s.]+", "", text.lower())
    for name, rx in COLUMN_RULES:
        if name == "sn":
            if re.fullmatch(rx, h):
                return name
        elif re.search(rx, h):
            return name
    return None


class _Col:
    def __init__(self, name: Optional[str], x0: float, x1: float):
        self.name, self.x0, self.x1 = name, x0, x1


def _find_header(rows: list[list[TextLine]]):
    for i, row in enumerate(rows):
        names = {}
        for c in row:
            n = _column_of(c.text)
            if n and n not in names:
                names[n] = c
        if (len(names) >= 3 and ("description" in names or "hsn" in names)
                and names.keys() & {"qty", "unit_price", "total", "taxable"}):
            return i, row
    return None


def _absorb_second_header_row(header: list[TextLine], nxt: list[TextLine]) -> bool:
    """Headers like 'GST' over '%': merge short cells below into the header."""
    if not nxt or not all(len(c.text.strip()) <= 3 for c in nxt):
        return False
    for c in nxt:
        for hc in header:
            if _xov(hc, c) >= 0.5:
                hc.text = (hc.text + " " + c.text).strip()
                break
    return True


def _split_merged(cell: TextLine, cols: list[_Col]) -> list[TextLine]:
    toks = cell.text.split()
    if len(toks) < 2 or not all(parse_amount(t.replace("%", "")) is not None for t in toks):
        return [cell]
    if sum(1 for c in cols if min(cell.bbox[2], c.x1) - max(cell.bbox[0], c.x0) > 0) < 2:
        return [cell]
    w, n, pos, out = cell.bbox[2] - cell.bbox[0], len(cell.text), 0, []
    for t in toks:
        i = cell.text.index(t, pos)
        pos = i + len(t)
        out.append(TextLine(t, [cell.bbox[0] + w * i / n, cell.bbox[1],
                                cell.bbox[0] + w * pos / n, cell.bbox[3]], cell.confidence))
    return out


def _assign(cell: TextLine, cols: list[_Col]) -> Optional[_Col]:
    cw = max(cell.bbox[2] - cell.bbox[0], 1.0)
    ov = [(max(0.0, min(cell.bbox[2], c.x1) - max(cell.bbox[0], c.x0)) / cw, c) for c in cols]
    best = max(ov, key=lambda t: t[0])
    letters = len(re.findall(r"[A-Za-z]", cell.text))
    text_like = (letters >= 3 and parse_amount(cell.text) is None
                 and not re.fullmatch(r"\d+(?:\.\d+)?\s*[A-Za-z]{1,6}", cell.text.strip()))  # '10 Nos' is a qty
    desc = next((c for c in cols if c.name == "description"), None)
    if text_like and desc:
        if best[0] >= 0.6 and best[1].name in ("uom", "hsn") and len(cell.text.strip()) <= 6:
            return best[1]
        return desc
    if best[0] > 0:
        return best[1]
    return min(cols, key=lambda c: min(abs(cell.bbox[0] - c.x1), abs(cell.bbox[2] - c.x0)), default=None)


def _parse_row(values: dict[str, str]) -> tuple[LineItem, bool, dict[str, float]]:
    it, has_numbers, rates = LineItem(), False, {}
    for col, text in values.items():
        t = text.strip()
        if not t or col is None:
            continue
        if col == "description":
            it.description = t
        elif col == "hsn":
            digits = re.sub(r"\D", "", t)
            it.hsn_code = digits if 4 <= len(digits) <= 8 else (digits or None)
            if digits and not 4 <= len(digits) <= 8:
                it.notes.append(f"hsn_odd_length:{t}")
        elif col == "qty":
            m = re.match(r"^(\d+(?:\.\d+)?)\s*([A-Za-z]+)?$", t)
            if m:
                it.quantity, it.uom = float(m.group(1)), m.group(2)
                has_numbers = True
            else:
                it.notes.append(f"qty_unparsed:{t}")
        elif col == "uom":
            it.uom = t
        elif col in ("tax_rate", "cgst_rate", "sgst_rate", "igst_rate"):
            v = parse_percent(t)
            if v is None:
                it.notes.append(f"{col}_unparsed:{t}")
            elif col == "tax_rate":
                it.tax_rate = v
            else:
                rates[col] = v
        elif col in NUMERIC_COLS:
            v = parse_amount(t)
            attr = {"taxable": "taxable_value"}.get(col, col)
            if v is None:
                it.notes.append(f"{col}_unparsed:{t}")
            else:
                setattr(it, attr, round(v, 2))
                has_numbers = has_numbers or col in ("unit_price", "taxable", "total")
    return it, has_numbers, rates


def _finish_item(it: LineItem, rates: dict[str, float]) -> None:
    if it.tax_rate is None and rates:
        it.tax_rate = round(sum(rates.values()), 2)
        it.derived.append("tax_rate")
    taxes = [v for v in (it.cgst, it.sgst, it.igst) if v is not None]
    if it.tax_rate is None and taxes and it.taxable_value:
        it.tax_rate = round(sum(taxes) / it.taxable_value * 100, 2)
        it.derived.append("tax_rate")
    if it.taxable_value is None and it.total is not None and taxes:
        it.taxable_value = round(it.total - sum(taxes), 2)
        it.derived.append("taxable_value")


def _extract_items(pages: list[PageResult]) -> list[LineItem]:
    items: list[LineItem] = []
    item_rates: list[dict[str, float]] = []     # per-item CGST%/SGST%/IGST% columns, parallel to items
    cols: Optional[list[_Col]] = None
    ended = False
    for pg in pages:
        if ended:
            break
        rows = group_rows(pg.lines)
        start = 0
        found = _find_header(rows)
        if cols is None or found:
            if not found:
                continue
            hi, hrow = found
            hrow = [TextLine(c.text, list(c.bbox), c.confidence) for c in hrow]
            start = hi + 1
            if _absorb_second_header_row(hrow, rows[start] if start < len(rows) else []):
                start += 1
            seen, cols = set(), []
            for c in sorted(hrow, key=lambda c: c.bbox[0]):
                n = _column_of(c.text)
                if n in seen:
                    n = None
                seen.add(n)
                cols.append(_Col(n, c.bbox[0], c.bbox[2]))
        xmin, xmax = min(c.x0 for c in cols) - 0.02 * pg.width, max(c.x1 for c in cols) + 0.02 * pg.width
        prev_bottom: Optional[float] = None
        for row in rows[start:]:
            row = [c for c in row if c.bbox[0] >= xmin and c.bbox[2] <= xmax]
            if not row:
                continue
            if any(STOP_ROW.fullmatch(c.text.strip().rstrip(":")) for c in row):
                ended = True
                break
            cells = [p for c in row for p in _split_merged(c, cols)]
            values: dict[Optional[str], list[str]] = {}
            conf = 1.0
            for c in sorted(cells, key=lambda c: c.bbox[0]):
                col = _assign(c, cols)
                values.setdefault(col.name if col else None, []).append(c.text.strip())
                conf = min(conf, c.confidence)
            flat = {k: " ".join(v) for k, v in values.items()}
            it, has_numbers, rates = _parse_row(flat)
            row_h = sum(_h(c) for c in row) / len(row)
            top = min(c.bbox[1] for c in row)
            if it.description and not has_numbers:
                if items and items[-1].page == pg.page and prev_bottom is not None and top - prev_bottom < 1.5 * row_h:
                    items[-1].description += " " + it.description
                    prev_bottom = max(c.bbox[3] for c in row)
                continue
            if not has_numbers:
                continue
            it.page, it.confidence = pg.page, round(conf, 3)
            if not it.description:
                it.notes.append("description_missing")
            items.append(it)
            item_rates.append(rates)
            prev_bottom = max(c.bbox[3] for c in row)
    for n, (it, rates) in enumerate(zip(items, item_rates, strict=True), 1):
        it.row = n
        _finish_item(it, rates)
    return items


# --------------------------------------------------------------------------
# orchestration
# --------------------------------------------------------------------------
SPACE_DROPPING_ENGINES = {"rapidocr"}


def _with_restored_spaces(pages: list[PageResult]) -> list[PageResult]:
    out = []
    for p in pages:
        lines = [TextLine(restore_spaces(l.text), l.bbox, l.confidence, l.polygon) for l in p.lines]
        out.append(PageResult(**{**p.__dict__, "lines": lines}))
    return out


def extract_invoice(doc: DocumentResult) -> ExtractedInvoice:
    from .validator import validate   # local import: validator imports types only

    # Some engines (RapidOCR) drop spaces inside text. Restore them for those only:
    # PaddleOCR / digital-PDF text already has correct spacing and must not be touched.
    pages = _with_restored_spaces(doc.pages) if doc.ocr_engine in SPACE_DROPPING_ENGINES else doc.pages
    fields: dict[str, Field] = {n: Field() for n in FIELD_NAMES}
    fields["invoice_number"] = _find_invoice_number(pages)
    fields["invoice_date"] = _find_invoice_date(pages)
    fields["supplier_name"] = _find_supplier_name(pages)
    fields["supplier_gstin"], fields["customer_gstin"] = _find_gstins(pages)
    fields["customer_name"] = _find_customer_name(pages)
    for name in ("subtotal", "discount_total", "cgst", "sgst", "igst", "tax_amount", "grand_total", "round_off"):
        fields[name] = _find_amount(pages, LABELS[name])
    payable = _find_amount(pages, LABELS["_payable"])
    fields["total_amount"] = payable if payable.value is not None else _find_amount(pages, LABELS["_total"])

    items = _extract_items(pages)

    # derive what the page didn't state explicitly (clearly marked as derived)
    item_conf = min((i.confidence for i in items), default=0.0)

    def derive(name: str, value: float, why: str) -> None:
        fields[name] = Field(value=round(value, 2), raw=why,
                             confidence=round(item_conf * 0.95, 3), method="derived")

    for name, attr in (("cgst", "cgst"), ("sgst", "sgst"), ("igst", "igst")):
        vals = [getattr(i, attr) for i in items if getattr(i, attr) is not None]
        if fields[name].value is None and vals:
            derive(name, sum(vals), f"sum of line-item {name.upper()}")
    if fields["tax_amount"].value is None:
        parts = [fields[n].value for n in ("cgst", "sgst", "igst") if fields[n].value is not None]
        if parts:
            derive("tax_amount", sum(parts), "CGST + SGST + IGST")
    if fields["subtotal"].value is None:
        tv = [i.taxable_value for i in items if i.taxable_value is not None]
        if tv:
            derive("subtotal", sum(tv), "sum of line-item taxable values")
    if fields["total_amount"].value is None and fields["grand_total"].value is not None:
        derive("total_amount", fields["grand_total"].value, "equals grand total")

    inv = ExtractedInvoice(source_file=doc.source_file, sha256=doc.sha256,
                           extractor_version=EXTRACTOR_VERSION, fields=fields, items=items)
    validate(inv, doc)
    return inv


def load_document_result(path: str | Path) -> DocumentResult:
    """Rebuild a DocumentResult from an OCR .json saved by Milestone 1."""
    d = json.loads(Path(path).read_text(encoding="utf-8"))
    pages = [PageResult(**{**p, "lines": [TextLine(**l) for l in p["lines"]]}) for p in d.pop("pages")]
    return DocumentResult(pages=pages, **d)
