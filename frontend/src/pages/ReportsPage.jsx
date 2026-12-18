import { useEffect, useState } from "react";
import { api, downloadExcel } from "../services/api";
import { FIELDS } from "../services/draft";
import { money } from "../components/ui.jsx";

const pct = (v) => (v == null ? "—" : `${(v * 100).toFixed(1)}%`);
const LABEL = Object.fromEntries(FIELDS.map(([k, l]) => [k, l]));

const Card = ({ label, value }) => (
  <div className="bg-white rounded-lg shadow-sm px-4 py-3">
    <div className="text-xs text-slate-500">{label}</div>
    <div className="text-xl font-semibold">{value}</div>
  </div>
);
const Table = ({ title, head, rows, empty }) => (
  <section>
    <h2 className="mb-2 font-medium">{title}</h2>
    <table className="w-full text-sm bg-white rounded-lg overflow-hidden shadow-sm">
      <thead className="bg-slate-100 text-xs text-slate-600">
        <tr>{head.map((h, i) => <th key={h} className={`px-3 py-2 ${i ? "text-right" : "text-left"}`}>{h}</th>)}</tr>
      </thead>
      <tbody>
        {rows.map((r, i) => (
          <tr key={i} className="border-t">{r.map((c, j) => <td key={j} className={`px-3 py-1.5 ${j ? "text-right" : ""}`}>{c}</td>)}</tr>
        ))}
        {!rows.length && <tr><td colSpan={head.length} className="px-3 py-4 text-center text-slate-500">{empty}</td></tr>}
      </tbody>
    </table>
  </section>
);

export default function ReportsPage() {
  const [range, setRange] = useState({ date_from: "", date_to: "" });
  const [unverified, setUnverified] = useState(false);
  const [sum, setSum] = useState(null);
  const [acc, setAcc] = useState(null);
  const [err, setErr] = useState("");

  const filters = () => ({ ...Object.fromEntries(Object.entries(range).filter(([, v]) => v)), include_unverified: unverified });
  useEffect(() => { api.summary(filters()).then(setSum).catch((e) => setErr(e.message)); }, [range, unverified]); // eslint-disable-line
  useEffect(() => { api.accuracy().then(setAcc).catch((e) => setErr(e.message)); }, []);

  if (!sum) return <p className="p-6">{err || "Loading…"}</p>;
  const t = sum.totals;
  const none = "No verified invoices yet — verify invoices on the review screen, or tick “include unverified”.";

  return (
    <div className="max-w-6xl mx-auto p-4 space-y-5">
      <div className="flex flex-wrap items-center gap-3">
        <h1 className="text-lg font-semibold">Purchase reports</h1>
        {["date_from", "date_to"].map((k) => (
          <label key={k} className="text-xs text-slate-600">{k === "date_from" ? "From" : "To"}{" "}
            <input type="date" value={range[k]} onChange={(e) => setRange({ ...range, [k]: e.target.value })}
              className="border rounded px-2 py-1 text-sm bg-white" />
          </label>
        ))}
        <label className="text-sm"><input type="checkbox" checked={unverified} onChange={(e) => setUnverified(e.target.checked)} /> include unverified</label>
        <button className="ml-auto px-3 py-1.5 rounded text-sm font-medium bg-green-600 text-white"
          onClick={() => downloadExcel(filters()).catch((e) => setErr(e.message))}>Download Excel</button>
      </div>
      {err && <p className="text-sm text-red-600">{err}</p>}

      <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
        <Card label="Invoices" value={t.invoices} /><Card label="Subtotal" value={money(t.subtotal)} />
        <Card label="Tax (GST)" value={money(t.tax)} /><Card label="Total purchases" value={money(t.total)} />
      </div>

      <Table title="By supplier" head={["Supplier", "GSTIN", "Invoices", "Subtotal", "Tax", "Total"]} empty={none}
        rows={sum.by_supplier.map((s) => [s.supplier, s.gstin || "—", s.invoices, money(s.subtotal), money(s.tax), money(s.total)])} />
      <Table title="By month" head={["Month", "Invoices", "Subtotal", "Tax", "Total"]} empty={none}
        rows={sum.by_month.map((m) => [m.month, m.invoices, money(m.subtotal), money(m.tax), money(m.total)])} />
      {sum.undated_invoices > 0 && <p className="text-xs text-slate-500">{sum.undated_invoices} invoice(s) have no date and are not in the monthly table.</p>}
      <Table title="GST by rate" head={["Rate", "Taxable value", "CGST", "SGST", "IGST", "Total tax"]} empty={none}
        rows={sum.gst_by_rate.map((g) => [g.rate == null ? "not read" : `${g.rate}%`, money(g.taxable), money(g.cgst), money(g.sgst), money(g.igst), money(g.tax_total)])} />

      <section className="space-y-3">
        <h2 className="font-medium">Extraction accuracy <span className="text-xs font-normal text-slate-500">(machine output vs. your verified invoices)</span></h2>
        {acc && acc.invoices > 0 ? (
          <>
            <div className="grid grid-cols-2 md:grid-cols-5 gap-3">
              <Card label="Verified invoices" value={acc.invoices} />
              <Card label="Field precision" value={pct(acc.overall.precision)} />
              <Card label="Field recall" value={pct(acc.overall.recall)} />
              <Card label="Line items right (precision / recall)" value={`${pct(acc.line_items.precision)} / ${pct(acc.line_items.recall)}`} />
              <Card label="Fully correct invoices" value={pct(acc.fully_correct_rate)} />
            </div>
            {acc.avg_processing_s != null && <p className="text-xs text-slate-500">Average processing time: {acc.avg_processing_s}s per invoice.</p>}
            <Table title="" head={["Field", "Extracted", "Correct", "Precision", "Recall"]} empty=""
              rows={Object.entries(acc.fields).filter(([, f]) => f.extracted || f.truth)
                .map(([k, f]) => [LABEL[k] || k, f.extracted, f.correct, pct(f.precision), pct(f.recall)])} />
            <p className="text-xs text-slate-500">Precision: of the values the system read, how many were right. Recall: of the values in the verified invoice, how many the system found.</p>
          </>
        ) : <p className="text-sm text-slate-500">Appears once you have verified invoices.</p>}
      </section>
    </div>
  );
}
