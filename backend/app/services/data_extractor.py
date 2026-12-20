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
from .receipt_items import extract_receipt_items
from .text_utils import GSTIN_RX, has_dropped_decimal, parse_amount, parse_date, parse_percent, restore_spaces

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
_INV_WORD = r"(?:tax\s*)?(?:[il1]nv[o0][il1]?ce|inv)"                 # also OCR slips: 'Involce', 'Invoce'
_BILL_WORD = r"(?:bill|receipt|rcpt|doc(?:ument)?|cb|slip|ref(?:erence)?|trans(?:action)?|txn)"
_NO = r"(?:no|number|num|#)(?![A-Za-z])"                                 # '#' may be followed by space/colon/digit
INV_NO_PATTERNS = [
    re.compile(rf"(?<![A-Za-z]){_INV_WORD}\s*{_NO}\.?\s*[:#.\-]*\s*(.*)$", re.I),   # Invoice No: X | INV# X | Invoice #: X
    re.compile(rf"(?<![A-Za-z]){_INV_WORD}\s*[:#]\s*(.*)$", re.I),                   # Tax Invoice: X
    re.compile(rf"(?<![A-Za-z]){_BILL_WORD}\s*{_NO}\.?\s*[:#.\-]*\s*(.*)$", re.I),  # Bill No X | CB#:87870 | Receipt #12
]
_BARE_NO = re.compile(r"^no\s*[:.]\s*(.+)$", re.I)                                    # 'No:CS-20243' (weakest signal)
_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9\-/._]*")


def _clean_token(s: Optional[str]) -> Optional[str]:
    if not s:
        return None
    m = _TOKEN.match(s.strip())
    if not m:
        return None
    t = m.group(0).rstrip(".-/_")
    if not re.search(r"\d", t) or (re.fullmatch(r"[\d/.\-]+", t) and parse_date(t, compact=True)[0]):
        return None                       # no digit, or it is really a date
    return t


def _find_invoice_number(pages: list[PageResult]) -> Field:
    for pat in INV_NO_PATTERNS:
        for pg in pages:
            for ln in pg.lines:
                m = pat.search(ln.text)
                if not m:
                    continue
                src, tok = [ln], _clean_token(m.group(1))
                if not tok:
                    for nb in (right_neighbor(ln, pg.lines), below_neighbor(ln, pg.lines)):
                        if nb and _clean_token(nb.text):
                            tok, src = _clean_token(nb.text), [ln, nb]
                            break
                if tok:
                    return _make_field(tok, src, pg.page, "label", raw=ln.text)
    for pg in pages[:1]:                  # 'No:CS-20243' in the top half of the page
        for ln in pg.lines:
            m = _BARE_NO.match(ln.text.strip())
            tok = _clean_token(m.group(1)) if m else None
            if tok and len(tok) >= 4 and ln.bbox[1] < 0.5 * pg.height:
                return _make_field(tok, [ln], pg.page, "label_weak", raw=ln.text, penalty=0.7)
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
                d, raw = parse_date(m.group(1), compact=True)
                src = [ln]
                if not d:
                    for nb in (right_neighbor(ln, pg.lines), below_neighbor(ln, pg.lines)):
                        if nb and parse_date(nb.text)[0]:
                            d, raw = parse_date(nb.text)
                            src = [ln, nb]
                            break
                if d:
                    return _make_field(d.isoformat(), src, pg.page, "label", raw=raw)
    # no 'Date' label (typical for receipts): take the first date on page 1, top to bottom
    found = []
    for pg in pages[:1]:
        for ln in sorted(pg.lines, key=lambda l: (l.bbox[1], l.bbox[0])):
            d, raw = parse_date(ln.text)
            if not d and re.fullmatch(r"\d{8}", ln.text.strip()):
                d, raw = parse_date(ln.text, compact=True)
            if d:
                found.append((d, raw, ln, pg))
    if found:
        d, raw, ln, pg = found[0]
        only_one = len({f[0] for f in found}) == 1
        return _make_field(d.isoformat(), [ln], pg.page, "regex_unlabeled", raw=raw, penalty=0.9 if only_one else 0.7)
    return Field()


# --------------------------------------------------------------------------
# parties: GSTIN, supplier, customer
# --------------------------------------------------------------------------
_BUYER_MARKERS = [r"bill(?:ed)?\s*to", r"buyer", r"customer(?!\s*(?:service|care|support|hotline|feedback|copy|no\b|id\b|rep))", r"sold\s*to",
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
    r"pvt|private|ltd|limited|llp|inc\b|corp|company|traders|trading|enterprise|industries|distributor|agenc|"
    r"stores?\b|mart|solutions|services|systems|technolog|exports?|imports?|associates|brothers|bros|electronics|"
    r"foods|pharma|logistics|sdn|bhd|berhad|restaurant|hardware|stationery|grocer|supermarket|bakery|pharmacy|"
    r"clinic|garage|workshop|bookstore|hotel|cafe|kedai|syarikat|medical|opticals?|jewel|textile|fashion", re.I)
_NOT_NAME = re.compile(r"@|www|http|gstin|phone|tel\b|fax|mobile|e-?mail|pan\b|invoice|date|state|address|:|"
                       r"licensee|franchis|formerly|f/k/a|trading\s*as|cashier|receipt\b|gst\s*(?:id|reg)|reg\.?\s*no|"
                       r"\bqty\b|u\.?\s*price|unit\s*price|\bcopy\b|thank|welcome|please|\bdescription\b", re.I)
_LEGAL = re.compile(r"sdn|bhd|berhad|s/b|pvt|private|ltd|limited|llp|\binc\b|corp|pte|enterprise|trading|\bco\.?(?:\s|\()|company", re.I)
_TABLE_WORDS = {"qty", "item", "items", "desc", "description", "price", "amount", "amt", "total", "subtotal", "cash",
                "tax", "gst", "bill", "date", "time", "code", "rm", "tel", "fax", "qtyitem", "unitprice"}
_TAIL = re.compile(r"^(?:co\b\.?|\(m\)|sdn\b|s/b|bhd|berhad|ltd|pvt|llp|enterprise|trading|plt)", re.I)
_ADDRESS = re.compile(r"\b(jalan|jln|lorong|taman|bandar|level|floor|road|rd|street|st|lane|plot|sector|nagar|near|opp|"
                      r"block|unit|lot|seksyen|kawasan|industrial|estate|po\s*box)\b|\b\d{5,6}\b|^no\.?\s*\d|^\d+\s*[,/]", re.I)
_ALIAS_PREV = re.compile(r"formerly|f/k/a|also\s*known|trading\s*as|t/a|licensee|franchis", re.I)
_REG_PAREN = re.compile(r"\s*\([^)]*\d[^)]*\)\s*")                      # '(1171881-W)', '(65351-M)'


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
    lines = sorted(pg.lines, key=lambda l: (l.bbox[1], l.bbox[0]))
    clean = lambda l: _REG_PAREN.sub(" ", l.text).strip()                          # noqa: E731

    def ok(i: int) -> bool:
        text = clean(lines[i])
        letters = re.sub(r"[^a-z]", "", text.lower())
        if (len(letters) < 3 or sum(c.isdigit() for c in text) > 3 or _NOT_NAME.search(text)
                or letters in _TABLE_WORDS or _STOP_TITLE.fullmatch(letters) or _ANY_MARKER.match(text)):
            return False
        if i and _ALIAS_PREV.search(lines[i - 1].text):                            # 'formerly known as' / 'licensee of'
            return False
        return bool(_COMPANY.search(text)) or not _ADDRESS.search(text)

    cands = [i for i, l in enumerate(lines) if l.bbox[1] < 0.45 * pg.height and ok(i)]
    legal = [i for i in cands if _LEGAL.search(clean(lines[i]))]
    cands = legal or cands                                   # a registered-company name beats a big shop logo

    def score(rank_i: tuple[int, int]) -> float:
        rank, i = rank_i
        text = clean(lines[i])
        above_addr = i + 1 < len(lines) and bool(_ADDRESS.search(lines[i + 1].text))
        return (_h(lines[i]) * (1.6 if _COMPANY.search(text) else 1.0) * (1.1 if text.isupper() else 1.0)
                * (0.6 if text.islower() else 1.0) * (1.3 if above_addr else 1.0) * 0.97 ** rank)

    if cands:
        rank, i = max(enumerate(cands), key=lambda ri: score((ri[0], ri[1])))
        best, name, src = lines[cands[rank]], clean(lines[cands[rank]]), [lines[cands[rank]]]
        j = cands[rank] + 1
        if re.search(r"(?:&|\band)$", name, re.I) and j < len(lines) and ok(j):    # name wrapped onto the next line
            name, src = f"{name} {clean(lines[j])}", src + [lines[j]]
        k = cands[rank]
        for _ in range(2):                                   # 'CO. (M) SDN BHD' / 'SDN BHD' alone: the name is the line(s) above
            if (_TAIL.match(name) and k > 0 and lines[k].bbox[1] - lines[k - 1].bbox[3] < 1.8 * _h(lines[k]) and ok(k - 1)
                    and not _LEGAL.fullmatch(clean(lines[k - 1]))):
                name, src, k = f"{clean(lines[k - 1])} {name}", [lines[k - 1]] + src, k - 1
            else:
                break
        strong = bool(_COMPANY.search(name))
        above_addr = cands[rank] + 1 < len(lines) and bool(_ADDRESS.search(lines[cands[rank] + 1].text))
        return _make_field(name, src, pg.page, "heuristic", raw=best.text,
                           penalty=0.85 if strong else 0.8 if above_addr else 0.6)
    foot = [l for l in pg.lines if l.bbox[1] > 0.75 * pg.height and _COMPANY.search(l.text)
            and re.search(r"ltd|limited|pvt|llp|inc|sdn|bhd", l.text, re.I) and not _NOT_NAME.search(l.text)]
    if foot:
        best = max(foot, key=_h)
        return _make_field(best.text.strip(), [best], pg.page, "heuristic_footer", raw=best.text, penalty=0.4)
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
    "subtotal": [r"total\s*(?:amt|amount)?\s*(?:excl\w*|ex)\s*(?:of\s*)?(?:gst|tax)",     # pre-tax value comes first
                 r"sub\s*-?\s*total", r"total\s*taxable(?:\s*(?:value|amount|amt))?",
                 r"taxable(?:\s*(?:value|amount|amt))?", r"(?:net|nett)\s*(?:amount|amt)", r"total\s*before\s*(?:gst|tax)"],
    "discount_total": [r"(?:total\s*)?discounts?(?:\s*amount)?"],
    "cgst": [r"(?:total\s*)?cgst(?:\s*amount)?" + _PCT],
    "sgst": [r"(?:total\s*)?(?:sgst|utgst)(?:\s*amount)?" + _PCT],
    "igst": [r"(?:total\s*)?igst(?:\s*amount)?" + _PCT],
    "tax_amount": [r"total\s*(?:gst|tax)(?:\s*amount)?", r"(?:gst|tax)(?:\s*amount)?",
                   r"total\s*includ\w*\s*\d+(?:\.\d+)?\s*%\s*(?:gst|tax)"],       # 'TOTAL INCLUDES 6% GST  1.51'
    "round_off": [r"round(?:ing)?\s*-?\s*(?:off|adj\w*)?(?:\s*(?:amt|amount))?"],
}
_SPLIT = re.compile(r"^(.*?[A-Za-z%)])\s*[:\-]?\s*((?:₹|rs\.?|inr|rm|myr|\$)?\s*-?\(?\d[\d,]*(?:[.\s]\d{2}|\.\d+)?\)?)\s*$", re.I)
_CUR = re.compile(r"\(?\s*(?:₹|(?<![a-z])rs\.?|(?<![a-z])inr|(?<![a-z])rm|(?<![a-z])myr)\s*\)?|\bin\s*(?:rs|inr)\b", re.I)
_CURRENCY_TOKEN = re.compile(r"(?:rm|myr|rs\.?|inr|usd|s\$|\$|₹)", re.I)


def _clean_label(s: str) -> str:
    return re.sub(r"[\s:\-]+$", "", _CUR.sub("", s.lower()).replace(".", "")).strip()


def _label_value(ln: TextLine) -> tuple[str, Optional[str]]:
    m = _SPLIT.match(ln.text.strip())
    if m and re.search(r"[A-Za-z]{2}", m.group(1)):
        return m.group(1), m.group(2)
    return ln.text, None


def right_value_cell(label: TextLine, lines: list[TextLine]) -> Optional[TextLine]:
    """Nearest cell to the right on the same row, skipping bare currency cells ('RM', 'Rs')."""
    cands = sorted((l for l in lines if l is not label and l.bbox[0] >= label.bbox[2] - 5 and _vov(label, l) >= 0.5),
                   key=lambda l: l.bbox[0])
    for l in cands:
        t = l.text.strip()
        if _CURRENCY_TOKEN.fullmatch(t):
            continue
        if parse_amount(t) is not None or len(re.findall(r"[A-Za-z]", t)) >= 4:
            return l          # the amount - or a real text cell, which means this label has no value
        # otherwise a stray 1-3 character OCR fragment ('AIN', '%'): look past it
    return None


def _amounts_right_of(cell: TextLine, lines: list[TextLine]) -> int:
    return sum(1 for l in lines if l is not cell and l.bbox[0] >= cell.bbox[2] - 5 and _vov(cell, l) >= 0.5
               and parse_amount(l.text) is not None and not _CURRENCY_TOKEN.fullmatch(l.text.strip()))


def _amount_field(val: float, src: list[TextLine], page: int, text: str) -> Field:
    # '66 15' -> 66.15: the OCR lost the decimal point, so the value is a guess; mark it for review
    return _make_field(round(val, 2), src, page, "label", raw=" | ".join(x.text for x in src if x),
                       penalty=0.75 if has_dropped_decimal(text) else 1.0)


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
                    text, src = inline, [ln]
                else:
                    nb = right_value_cell(ln, pg.lines)
                    text, src = (nb.text, [ln, nb]) if nb else (None, [ln])
                val = parse_amount(text) if text is not None else None
                if val is not None:
                    hits.append((ln.bbox[1], val, src, text))
            if hits:
                _, val, src, text = max(hits, key=lambda h: h[0])   # bottom-most
                return _amount_field(val, src, pg.page, text)
    return Field()


# ---- the invoice total: scored candidates, not a fixed label list ------------------------------------------
_TOTALISH = re.compile(r"tota[l1]|payable|amount\s*due|balance\s*due|net\s*(?:amt|amount)|nett", re.I)
_NOT_TOTAL = re.compile(
    r"sub\s*-?\s*total|(?:tax|gst)\s*total|total\s*(?:qty|quantity|items?|saving|savings|discount|disc|points?|pts|excl\w*|exclusive|before|"
    r"tender|paid|payment|received|cash|change|tax\b|gst\s*(?:amt|amount)?$)|excl\w*|exclusive|before\s*(?:gst|tax)|"
    r"tender|change|cash|paid|saving|\bqty\b|\bitems?\b|includ\w*\s*\d+\s*%|^balance$|column|"
    r"(?:gst|tax)\b.*(?:payable|includ\w*)|includ\w*\s*(?:in\s*)?total", re.I)       # 'GST included in total' is tax


def _score_total(lab: str) -> int:
    return ((5 if re.search(r"payable|due|balance", lab) else 0) + (4 if "round" in lab else 0)
            + (3 if "grand" in lab else 0) + (2 if re.search(r"incl|indl|inclusive|with\s*gst|\bgst\b|\btax\b", lab) else 0)
            + (1 if re.search(r"amt|amount", lab) else 0))


def _value_below(label: TextLine, lines: list[TextLine]) -> Optional[TextLine]:
    """An amount on the next row, to the right of the label, if that row carries no label text of its own."""
    h = _h(label)
    below = [l for l in lines if l is not label and label.bbox[3] - 5 <= l.bbox[1] <= label.bbox[3] + 1.6 * h
             and l.bbox[0] > label.bbox[0] and parse_amount(l.text) is not None and not _CURRENCY_TOKEN.fullmatch(l.text.strip())]
    if not below:
        return None
    v = min(below, key=lambda l: l.bbox[1])
    own_label = any(l is not v and _vov(v, l) >= 0.5 and l.bbox[2] <= v.bbox[0] + 5 and len(re.findall(r"[A-Za-z]", l.text)) >= 3
                    for l in lines)
    return None if own_label else v


def _total_candidates(pages: list[PageResult]) -> list[dict]:
    out = []
    for pi, pg in enumerate(pages):
        for ln in pg.lines:
            label, inline = _label_value(ln)
            lab = _clean_label(label)
            if not _TOTALISH.search(lab) or _NOT_TOTAL.search(lab):
                continue
            penalty_score = 0
            if inline is not None:
                vcell, text = ln, inline
            else:
                vcell = right_value_cell(ln, pg.lines)
                if vcell is None:
                    vcell = _value_below(ln, pg.lines)
                    penalty_score = 1
                if vcell is None:
                    continue
                text = vcell.text
            val = parse_amount(text)
            # a row like 'Total  11.32  0.68' (GST summary) has more amounts to its right: not the invoice total
            if val is None or _amounts_right_of(vcell, pg.lines) >= 1:
                continue
            val = abs(val)                     # 'Total - 38.80': the hyphen is a separator, not a minus
            out.append({"score": _score_total(lab) - penalty_score, "pi": pi, "page": pg.page, "y": ln.bbox[1], "value": round(val, 2),
                        "src": [ln] if vcell is ln else [ln, vcell], "text": text})
    return out


def _find_totals(pages: list[PageResult], rnd: Field) -> tuple[Field, Field]:
    """(grand_total, total_amount). The final total is the amount printed BELOW the rounding row that equals
    an earlier total + rounding; if only the pre-rounding total is printed, it is derived."""
    cands = _total_candidates(pages)
    if not cands:
        sub = _find_amount(pages, LABELS["subtotal"][1:2])                    # plain 'Sub Total'
        if sub.value is not None:
            return Field(), Field(value=sub.value, raw=f"{sub.raw} (no total found: using subtotal)", method="derived",
                                  confidence=round(sub.confidence * 0.6, 3), page=sub.page, bbox=sub.bbox)
        return Field(), Field()
    key = lambda c: (c["score"], c["pi"], c["y"])                                       # noqa: E731
    mk = lambda c: _amount_field(c["value"], c["src"], c["page"], c["text"])             # noqa: E731
    r = rnd.value or 0.0
    for c in cands:                  # '6617' (decimal point lost) -> 66.17, but only if another candidate confirms it
        t = c["text"].strip()
        if re.fullmatch(r"\d{3,}", t):
            alt = int(t) / 100
            if any(abs(alt - o["value"]) <= 0.011 or abs(alt + r - o["value"]) <= 0.011 or abs(o["value"] + r - alt) <= 0.011
                   for o in cands if o is not c):
                c["value"], c["text"] = round(alt, 2), f"{t[:-2]} {t[-2:]}"
    if rnd.value is not None and rnd.bbox:
        below = lambda c: (c["page"], c["y"]) > (rnd.page, rnd.bbox[1])                  # noqa: E731
        finals = [c for c in cands if below(c) and any(
            abs(o["value"] + rnd.value - c["value"]) <= 0.011 for o in cands if o is not c)]
        if finals:
            tot = max(finals, key=key)
            grands = [c for c in cands if not below(c) and abs(c["value"] + rnd.value - tot["value"]) <= 0.011]
            return (mk(max(grands, key=key)) if grands else Field()), mk(tot)
        above = [c for c in cands if not below(c)]
        if not above:                          # the only total is printed below the rounding row: it is already final
            return Field(), mk(max(cands, key=key))
        g = max(above, key=key)
        gf = mk(g)
        return gf, Field(value=round(g["value"] + rnd.value, 2), raw="total + rounding adjustment",
                         confidence=round(gf.confidence * 0.9, 3), method="derived", page=g["page"], bbox=gf.bbox)
    best = mk(max(cands, key=key))
    has_grand = any("grand" in _clean_label(_label_value(c["src"][0])[0]) for c in [max(cands, key=key)])
    return (best if has_grand else Field()), best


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
            v = parse_amount(t, tax_code=True)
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


def _extract_table_items(pages: list[PageResult]) -> list[LineItem]:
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
                    items[-1].description = f"{items[-1].description or ''} {it.description}".strip()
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


_OK_NOTES = ("decimal_guess", "amount_missing")


def _usable(items: list[LineItem]) -> tuple[int, int]:
    """Quality of a parse: (rows with a description and an amount minus 2 x broken rows, rows with a quantity)."""
    def good(i: LineItem) -> bool:
        return bool(i.description) and (i.total is not None or "amount_missing" in i.notes) \
            and all(n.startswith(_OK_NOTES) for n in i.notes)
    g = sum(1 for i in items if good(i))
    return g - 2 * (len(items) - g), sum(1 for i in items if i.quantity is not None)


def _extract_items(pages: list[PageResult]) -> list[LineItem]:
    """Ruled-table invoices use the column parser; receipts (no table) use the row-pattern parser.
    The receipt parser must be strictly better to override the table parser."""
    table = _extract_table_items(pages)
    receipt = extract_receipt_items(pages)
    chosen = receipt if _usable(receipt) > _usable(table) else table
    for n, it in enumerate(chosen, 1):
        it.row = n
    return chosen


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
    for name in ("subtotal", "discount_total", "cgst", "sgst", "igst", "tax_amount", "round_off"):
        fields[name] = _find_amount(pages, LABELS[name])
    if fields["round_off"].value is not None and abs(fields["round_off"].value) > 1.0:
        fields["round_off"] = Field()
    fields["grand_total"], fields["total_amount"] = _find_totals(pages, fields["round_off"])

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
    sub, tot = fields["subtotal"].value, fields["total_amount"].value
    if fields["tax_amount"].value is None and sub and tot and 0 < tot - sub <= 0.3 * sub:
        fields["tax_amount"] = Field(value=round(tot - sub, 2), raw="total - subtotal", method="derived",
                                     confidence=round(0.9 * min(fields["subtotal"].confidence, fields["total_amount"].confidence), 3))

    inv = ExtractedInvoice(source_file=doc.source_file, sha256=doc.sha256,
                           extractor_version=EXTRACTOR_VERSION, fields=fields, items=items)
    validate(inv, doc)
    return inv


def load_document_result(path: str | Path) -> DocumentResult:
    """Rebuild a DocumentResult from an OCR .json saved by Milestone 1."""
    d = json.loads(Path(path).read_text(encoding="utf-8"))
    pages = [PageResult(**{**p, "lines": [TextLine(**l) for l in p["lines"]]}) for p in d.pop("pages")]
    return DocumentResult(pages=pages, **d)
