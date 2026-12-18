"""Purchase summaries (pure functions over ExtractedInvoice objects).

Used by both the JSON reports endpoint and the Excel summary sheets so the
two always agree.
"""
from __future__ import annotations

from collections import OrderedDict

from .invoice_types import ExtractedInvoice

UNKNOWN_SUPPLIER = "(unknown supplier)"


def _n(v) -> float:
    return float(v) if v is not None else 0.0


def supplier_key(inv: ExtractedInvoice) -> str:
    return (inv.value("supplier_name") or "").strip().lower()


def summarize(invoices: list[ExtractedInvoice]) -> dict:
    sup: "OrderedDict[str, dict]" = OrderedDict()
    months: dict[str, dict] = {}
    rates: dict = {}
    undated = 0

    for inv in invoices:
        row = {"subtotal": _n(inv.value("subtotal")), "tax": _n(inv.value("tax_amount")),
               "total": _n(inv.value("total_amount"))}
        key = supplier_key(inv)
        s = sup.setdefault(key, {"supplier": (inv.value("supplier_name") or "").strip() or UNKNOWN_SUPPLIER,
                                 "gstin": inv.value("supplier_gstin"), "invoices": 0,
                                 "subtotal": 0.0, "tax": 0.0, "total": 0.0})
        s["invoices"] += 1
        s["gstin"] = s["gstin"] or inv.value("supplier_gstin")
        for k, v in row.items():
            s[k] += v

        d = inv.value("invoice_date")
        if d:
            m = months.setdefault(d[:7], {"month": d[:7], "invoices": 0, "subtotal": 0.0, "tax": 0.0, "total": 0.0})
            m["invoices"] += 1
            for k, v in row.items():
                m[k] += v
        else:
            undated += 1

        for it in inv.items:
            r = rates.setdefault(it.tax_rate, {"rate": it.tax_rate, "taxable": 0.0, "cgst": 0.0, "sgst": 0.0, "igst": 0.0})
            r["taxable"] += _n(it.taxable_value)
            r["cgst"] += _n(it.cgst)
            r["sgst"] += _n(it.sgst)
            r["igst"] += _n(it.igst)

    def rnd(rows):
        return [{k: (round(v, 2) if isinstance(v, float) else v) for k, v in r.items()} for r in rows]

    gst = rnd(sorted((r for r in rates.values()      # drop an all-zero 'rate unknown' row
                      if r["rate"] is not None or r["taxable"] or r["cgst"] or r["sgst"] or r["igst"]),
                     key=lambda r: (r["rate"] is None, r["rate"] or 0)))
    for r in gst:
        r["tax_total"] = round(r["cgst"] + r["sgst"] + r["igst"], 2)
    by_supplier = rnd(sorted(sup.values(), key=lambda s: -s["total"]))
    return {
        "totals": {"invoices": len(invoices), "subtotal": round(sum(_n(i.value("subtotal")) for i in invoices), 2),
                   "tax": round(sum(_n(i.value("tax_amount")) for i in invoices), 2),
                   "total": round(sum(_n(i.value("total_amount")) for i in invoices), 2)},
        "by_supplier": by_supplier,
        "by_month": rnd(sorted(months.values(), key=lambda m: m["month"])),
        "undated_invoices": undated,
        "gst_by_rate": gst,
    }
