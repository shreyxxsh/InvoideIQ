// Editable copy ("draft") of an invoice, and conversion back into a PATCH body.
export const FIELDS = [ // [api name, label, type]  (n = number)
  ["invoice_number", "Invoice no"], ["invoice_date", "Date", "date"], ["supplier_name", "Supplier"],
  ["supplier_gstin", "Supplier GSTIN"], ["customer_name", "Customer"], ["customer_gstin", "Customer GSTIN"],
  ["subtotal", "Subtotal", "n"], ["discount_total", "Discount", "n"], ["cgst", "CGST", "n"],
  ["sgst", "SGST", "n"], ["igst", "IGST", "n"], ["tax_amount", "Total tax", "n"],
  ["grand_total", "Grand total", "n"], ["round_off", "Round off", "n"], ["total_amount", "Final total", "n"],
];
export const ITEM_COLS = [ // [api name, header, wide]
  ["description", "Description", true], ["hsn_code", "HSN"], ["quantity", "Qty"], ["unit_price", "Rate"],
  ["discount", "Disc"], ["taxable_value", "Taxable"], ["tax_rate", "Tax %"], ["cgst", "CGST"],
  ["sgst", "SGST"], ["igst", "IGST"], ["total", "Total"],
];
const NUM = ["quantity", "mrp", "unit_price", "discount", "taxable_value", "tax_rate", "cgst", "sgst", "igst", "total"];
// All item fields are kept in the draft (even hidden ones like MRP/UoM): the API replaces items as a whole.
export const ITEM_KEYS = ["description", "hsn_code", "uom", ...NUM];

const str = (v) => (v == null ? "" : String(v));
export const emptyItem = () => Object.fromEntries(ITEM_KEYS.map((k) => [k, ""]));
export const toDraft = (inv) => ({
  fields: Object.fromEntries(FIELDS.map(([k]) => [k, str(inv[k])])),
  items: inv.items.map((it) => Object.fromEntries(ITEM_KEYS.map((k) => [k, str(it[k])]))),
});

function num(v, label) {
  if (v.trim() === "") return null;
  const n = Number(v.replace(/,/g, ""));
  if (!Number.isFinite(n)) throw new Error(`"${v}" is not a number (${label}).`);
  return n;
}

// Only changed fields are sent; items are sent in full if any item changed.
export function buildPatch(draft, base) {
  const body = {};
  for (const [k, label, type] of FIELDS) {
    if (draft.fields[k] === base.fields[k]) continue;
    const v = draft.fields[k].trim();
    body[k] = v === "" ? null : type === "n" ? num(v, label) : v;
  }
  if (JSON.stringify(draft.items) !== JSON.stringify(base.items)) {
    body.items = draft.items.map((it, i) => Object.fromEntries(
      ITEM_KEYS.map((k) => [k, NUM.includes(k) ? num(it[k], `row ${i + 1} ${k}`) : it[k].trim() || null])));
  }
  return body;
}
