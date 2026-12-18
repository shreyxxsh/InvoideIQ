import { useCallback, useEffect, useState } from "react";
import { api, downloadExcel } from "../services/api";
import { Badge, money, when } from "../components/ui.jsx";

const STATUSES = ["", "processing", "needs_review", "ready", "verified", "failed"];

export default function InvoiceListPage() {
  const [data, setData] = useState({ items: [], total: 0 });
  const [q, setQ] = useState("");
  const [status, setStatus] = useState("");
  const [notes, setNotes] = useState([]);
  const [err, setErr] = useState("");

  const load = useCallback(
    () => api.list({ q, status, limit: 100 }).then(setData).catch((e) => setErr(e.message)), [q, status]);
  useEffect(() => { load(); }, [load]);
  const busy = data.items.some((i) => i.processing_status === "processing");
  useEffect(() => { // poll while any invoice is still being read
    if (!busy) return;
    const t = setInterval(load, 2000);
    return () => clearInterval(t);
  }, [busy, load]);

  async function upload(fileList) {
    const files = [...fileList];
    if (!files.length) return;
    setErr("");
    try {
      const res = await api.upload(files);
      setNotes(res.filter((r) => r.status !== "processing").map((r) => `${r.filename}: ${r.message}`));
      load();
    } catch (e) { setErr(e.message); }
  }

  return (
    <div className="max-w-6xl mx-auto p-4 space-y-4">
      <label onDragOver={(e) => e.preventDefault()} onDrop={(e) => { e.preventDefault(); upload(e.dataTransfer.files); }}
        className="block border-2 border-dashed border-slate-300 rounded-lg bg-white p-6 text-center cursor-pointer hover:border-blue-400">
        <input type="file" multiple hidden accept=".pdf,.jpg,.jpeg,.png,.bmp,.tif,.tiff,.webp"
          onChange={(e) => { upload(e.target.files); e.target.value = ""; }} />
        <b>Drop invoices here</b> or click to choose files <span className="text-slate-500">(PDF, JPG, PNG — several at once)</span>
      </label>
      {notes.map((n, i) => <p key={i} className="text-sm text-amber-700">{n}</p>)}
      {err && <p className="text-sm text-red-600">{err}</p>}

      <div className="flex flex-wrap gap-2 items-center">
        <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search invoice no, supplier, customer, file…"
          className="border rounded px-2 py-1 text-sm w-72 bg-white" />
        <select value={status} onChange={(e) => setStatus(e.target.value)} className="border rounded px-2 py-1 text-sm bg-white">
          {STATUSES.map((s) => <option key={s} value={s}>{s ? s.replace("_", " ") : "All statuses"}</option>)}
        </select>
        <span className="text-sm text-slate-500">{data.total} invoice(s)</span>
        <button className="ml-auto px-3 py-1.5 rounded text-sm font-medium bg-green-600 text-white"
          onClick={() => downloadExcel().catch((e) => setErr(e.message))}>Export verified to Excel</button>
      </div>

      <table className="w-full text-sm bg-white rounded-lg overflow-hidden shadow-sm">
        <thead className="bg-slate-100 text-left text-xs text-slate-600">
          <tr>{["File", "Invoice no", "Date", "Supplier", "Total", "Status", "Checks", "Uploaded"].map((h) => <th key={h} className="px-3 py-2">{h}</th>)}</tr>
        </thead>
        <tbody>
          {data.items.map((i) => (
            <tr key={i.id} className="border-t hover:bg-blue-50 cursor-pointer" onClick={() => (window.location.hash = `#/invoice/${i.id}`)}>
              <td className="px-3 py-2 max-w-[14rem] truncate">{i.source_file}</td>
              <td className="px-3 py-2">{i.invoice_number || "—"}</td>
              <td className="px-3 py-2">{i.invoice_date || "—"}</td>
              <td className="px-3 py-2">{i.supplier_name || "—"}</td>
              <td className="px-3 py-2 text-right">{money(i.total_amount)}</td>
              <td className="px-3 py-2"><Badge status={i.processing_status} /></td>
              <td className="px-3 py-2">{i.issue_count || ""}{i.duplicate_of_id && " ⧉"}</td>
              <td className="px-3 py-2 text-slate-500">{when(i.created_at)}</td>
            </tr>
          ))}
          {!data.items.length && <tr><td colSpan={8} className="px-3 py-8 text-center text-slate-500">No invoices yet. Upload some above.</td></tr>}
        </tbody>
      </table>
    </div>
  );
}
