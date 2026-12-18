"""Extraction accuracy, measured against human-verified data.

For every verified invoice we compare the untouched machine output
(invoice.original_extraction) with the final, human-checked values:
  precision = machine values that were right / machine values produced
  recall    = machine values that were right / values in the verified invoice
"""
from __future__ import annotations

from collections import Counter
from statistics import mean
from typing import Optional

from app.models import Invoice
from app.services.invoice_service import _out
from app.services.invoice_types import FIELD_NAMES, ITEM_FIELDS


def _norm(v):
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return round(float(v), 2)
    return str(v).strip().lower().replace(" ", "") or None


def _item_key(d: dict) -> tuple:
    num = lambda k, n: round(float(d.get(k) or 0), n)          # noqa: E731
    return ((d.get("description") or "").strip().lower(), str(d.get("hsn_code") or ""),
            num("quantity", 3), num("unit_price", 2), num("taxable_value", 2), num("total", 2))


def _rate(a: int, b: int) -> Optional[float]:
    return round(a / b, 4) if b else None


def _with_rates(c: dict) -> dict:
    return {**c, "precision": _rate(c["correct"], c["extracted"]), "recall": _rate(c["correct"], c["truth"])}


def compute(invoices: list[Invoice]) -> dict:
    fields = {n: {"extracted": 0, "truth": 0, "correct": 0} for n in FIELD_NAMES}
    items = {"extracted": 0, "truth": 0, "correct": 0}
    used = perfect = 0
    times: list[float] = []

    for inv in invoices:
        orig = inv.original_extraction
        if not orig:
            continue
        used += 1
        ok = True
        for n in FIELD_NAMES:
            o = _norm((orig["fields"].get(n) or {}).get("value"))
            f = _norm(_out(getattr(inv, n)))
            fields[n]["extracted"] += o is not None
            fields[n]["truth"] += f is not None
            fields[n]["correct"] += o is not None and o == f
            ok = ok and o == f
        final = Counter(_item_key({k: _out(getattr(i, k)) for k in ITEM_FIELDS}) for i in inv.items)
        items["extracted"] += len(orig["items"])
        items["truth"] += len(inv.items)
        for it in orig["items"]:                    # match by content, so a deleted row doesn't shift the rest
            key = _item_key(it)
            if final[key] > 0:
                final[key] -= 1
                items["correct"] += 1
            else:
                ok = False
        ok = ok and len(orig["items"]) == len(inv.items)
        perfect += ok
        if inv.logs and inv.logs[-1].processing_time is not None:
            times.append(inv.logs[-1].processing_time)

    overall = {k: sum(f[k] for f in fields.values()) for k in ("extracted", "truth", "correct")}
    return {
        "invoices": used,
        "overall": _with_rates(overall),
        "fields": {n: _with_rates(c) for n, c in fields.items()},
        "line_items": _with_rates(items),
        "fully_correct_invoices": perfect,
        "fully_correct_rate": _rate(perfect, used),
        "avg_processing_s": round(mean(times), 2) if times else None,
    }
