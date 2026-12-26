"""Line items for receipt-style documents (thermal printers, cash bills).

These have no ruled table: an item is a *text row* such as
    "2 ChicMcMuffin  11.00"                      qty, description, amount
    "0.9 3/4\" ALUMINIUM ROD  6.00  5.40 SR"     qty, description, price, amount, GST code
    "CARROT S/M 500GM CH (PKT)"  then  "1800001501  1.59*8  12.72 Z"   description on the line above
    "@DISC 10.00%  -5.59"                        discount of the previous item
so rows are parsed with patterns instead of by table columns. Used when the
table parser finds nothing usable (see data_extractor._extract_items).
"""
from __future__ import annotations

import re
from typing import Optional

from .invoice_types import LineItem
from .layout import group_rows
from .ocr_types import PageResult
from .text_utils import has_dropped_decimal, parse_amount

_A = r"-?\d[\d,]*[.\s]\d{2}"                    # 12.72 | 12 72 (decimal point lost by OCR) | 1,234.50
_T = r"(?:\s*[A-Z]{1,2})?"                      # GST code after an amount: SR, Z, T (may be fused: 17.20Z)
_DESC = r"(?P<desc>(?=.*[A-Za-z]).+?)"          # any text that contains a letter
_Q = r"(?P<qty>\d+(?:\.\d+)?)"

# row patterns that carry their own description
P_QDPA = re.compile(rf"^{_Q}\s+{_DESC}\s+(?P<price>{_A})\s+(?P<amt>{_A}){_T}$")
P_DPA = re.compile(rf"^{_DESC}\s+(?P<price>{_A})\s+(?P<amt>{_A}){_T}$")
P_QDA = re.compile(rf"^{_Q}\s+{_DESC}\s+(?P<amt>{_A}){_T}$")
P_DQA = re.compile(rf"^{_DESC}\s+{_Q}\s+(?:[A-Z]{{1,2}}\s+)?(?P<amt>{_A})$")      # 'Tack-t  2  SR  12.00'
P_DA = re.compile(rf"^{_DESC}\s+(?P<amt>{_A}){_T}$")
# row patterns whose description is on the previous row
P_CODE_PQA = re.compile(rf"^\d{{4,}}\s+(?P<price>\d[\d,]*(?:[.\s]\d{{1,3}})?)\s*[*xX]\s*{_Q}\s+(?P<amt>{_A}|\d{{3,6}}|\d+\.\d{{3}}){_T}$")
P_QXPA = re.compile(rf"^{_Q}\s*[xX*]\s*(?P<price>{_A})\s+(?P<amt>{_A}){_T}$")
P_CODE_QPA = re.compile(rf"^\d{{4,}}\s+{_Q}\s+(?P<price>{_A})\s+(?P<amt>{_A}){_T}$")
NEEDS_DESC = (P_CODE_PQA, P_QXPA, P_CODE_QPA)
P_DISC = re.compile(rf"^[@#]?\s*(?:disc(?:ount)?|dis)\b.*?(?P<amt>{_A})$", re.I)
P_QTY_DESC = re.compile(r"^(?P<qty>\d+)\s+(?P<desc>(?=.*[A-Za-z]).+)$")             # '1 L Coke' (free / no price)

HEADER_WORDS = re.compile(r"\b(qty|qly|quantity|item|desc\w*|price|amt|amount|total|rm|code)\b", re.I)
STOP_TEXT = re.compile(
    r"^(?:#?\s*total\b|sub\s*-?\s*total|rounding|round\s*off|grand\s*total|tender|cash\b|change\b|payment|paid\b|"
    r"net\s*(?:total|amt|amount)|amount\s*due|(?:gst|tax)\s*(?:summary|analysis|%|@)|item\s*\d|qty\s*\d|savings?\b)", re.I)
STOP_CELL = re.compile(r".*\btotals?\b.*", re.I)
META_ROW = re.compile(r"cashier|cashi[eè]r|date|invoice|inv\b|bill\s*no|receipt|\d{1,2}[/-]\d{1,2}[/-]\d{2,4}", re.I)


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def _amount(text: Optional[str], it: LineItem, name: str) -> Optional[float]:
    v = parse_amount(text) if text is not None else None
    if v is not None and has_dropped_decimal(text):
        it.notes.append(f"decimal_guess:{text.strip()}")
    return None if v is None else round(v, 2)


def _repair(price: Optional[str], qty: Optional[str], amt: Optional[str]) -> tuple[Optional[str], Optional[str], list[str]]:
    """Fix amounts whose decimal point the OCR lost, using price x qty = amount ('148' -> 1.48, '590*4' -> 5.90*4)."""
    notes: list[str] = []
    num = lambda t: float(t.replace(",", "").replace(" ", ".")) if t else None        # noqa: E731
    q, p, a = (float(qty) if qty else None), num(price), num(amt)
    if q and a and price and re.fullmatch(r"\d{3,6}", price):
        cand = int(price) / 100
        if abs(cand * q - a) <= max(0.05, 0.01 * a):
            price, p = f"{cand:.2f}", cand
            notes.append(f"decimal_guess:{price}")
    if q and p and amt:
        if re.fullmatch(r"\d{3,6}", amt):                     # '148' -> 1.48
            cand = int(amt) / 100
        elif re.fullmatch(r"\d+\.\d{3}", amt):                # '7.502' = '7.50' + a GST code read as a digit
            cand = float(amt[:-1])
        else:
            return price, amt, notes
        if abs(q * p - cand) <= max(0.02, 0.01 * cand):
            amt = f"{cand:.2f}"
            notes.append(f"decimal_guess:{amt}")
        else:
            notes.append(f"amount_unreadable:{amt}")
            amt = None
    return price, amt, notes


def _item(desc, qty, price, amt, conf: float, derived_qty_ok: bool = True) -> LineItem:
    it = LineItem(description=_norm(desc) if desc else None, confidence=round(conf, 3))
    it.unit_price = _amount(price, it, "unit_price") if price is not None else None
    it.total = _amount(amt, it, "total") if amt is not None else None
    it.quantity = float(qty) if qty is not None else None
    if it.quantity is None and it.unit_price and it.total and derived_qty_ok:
        q = it.total / it.unit_price
        if q > 0 and abs(q - round(q)) < 0.01:
            it.quantity, _ = float(round(q)), it.derived.append("quantity")
    return it


def _zone_start(texts: list[str]) -> int:
    for i, t in enumerate(texts):                       # a header row like 'Qty Description Price Total(RM)'
        if len({m.group(1).lower() for m in HEADER_WORDS.finditer(t)}) >= 2 and not re.search(r"\d", t):
            return i + 1
    last = -1
    for i, t in enumerate(texts[: max(6, len(texts) // 2)]):   # otherwise: after the last date/cashier/invoice row
        if META_ROW.search(t):
            last = i
    return last + 1


def extract_receipt_items(pages: list[PageResult]) -> list[LineItem]:
    items: list[LineItem] = []
    for pg in pages:
        rows = group_rows(pg.lines)
        texts = [_norm(" ".join(c.text for c in r)) for r in rows]
        confs = [min(c.confidence for c in r) for r in rows]
        pending: list[str] = []
        stopped = False
        last_bottom: Optional[float] = None          # bottom edge of the last item row (for wrapped descriptions)
        for i in range(_zone_start(texts), len(texts)):
            t, conf = texts[i], confs[i]
            if STOP_TEXT.match(t) or any(STOP_CELL.fullmatch(c.text.strip()) for c in rows[i]):
                stopped = True
                break
            if (m := P_DISC.match(t)) and items:
                amt = parse_amount(m.group("amt"))
                if amt is not None:
                    items[-1].discount = round(abs(amt), 2)
                continue
            if (m := next((p.match(t) for p in NEEDS_DESC if p.match(t)), None)):
                g = m.groupdict()
                price, amt, notes = _repair(g.get("price"), g.get("qty"), g.get("amt"))
                it = _item(" ".join(pending) or None, g.get("qty"), price, amt, conf)
                it.notes.extend(n for n in notes if n not in it.notes)
                if not it.description:
                    it.notes.append("description_missing")
                items.append(it)
                pending, last_bottom = [], max(c.bbox[3] for c in rows[i])
                continue
            for pat in (P_QDPA, P_DPA, P_QDA, P_DQA, P_DA):
                if (m := pat.match(t)):
                    g = m.groupdict()
                    items.append(_item(g["desc"], g.get("qty"), g.get("price"), g["amt"], conf))
                    pending, last_bottom = [], max(c.bbox[3] for c in rows[i])
                    break
            else:
                nxt = texts[i + 1] if i + 1 < len(texts) else ""
                needs = any(p.match(nxt) for p in NEEDS_DESC)
                if re.search(r"[A-Za-z]{2}", t) and not re.search(rf"{_A}$", t):
                    if (q := P_QTY_DESC.match(t)) and not needs:       # '1 L Coke' with no price printed
                        it = _item(q.group("desc"), q.group("qty"), None, None, conf)
                        it.notes.append("amount_missing")
                        items.append(it)
                    elif needs:
                        pending = [t]                      # one description per code row: never merge two items
                    elif not items or pending:
                        pending.append(t)
                    elif items[-1].description and last_bottom is not None and len(t) <= 60 and (
                            min(c.bbox[1] for c in rows[i]) - last_bottom < 1.6 * max(c.bbox[3] - c.bbox[1] for c in rows[i])):
                        # a second line directly under an item = wrapped description ('(50PCS)', '75g- White (new)')
                        wrapped = re.sub(r"\s+\d+\.\d{3,}$", "", t)          # drop a trailing unit-price token
                        items[-1].description = _norm(f"{items[-1].description} {wrapped}")
                        last_bottom = max(c.bbox[3] for c in rows[i])
                    else:
                        pending.append(t)
        if stopped:
            break
    return items
