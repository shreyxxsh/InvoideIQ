import { useCallback, useEffect, useState } from "react";
import { api, downloadExcel } from "../services/api";
import { buildPatch, toDraft } from "../services/draft";
import { Badge } from "../components/ui.jsx";
import { FieldsForm, ImagePane, Issues, ItemsTable } from "../components/review.jsx";

const btn = "px-3 py-1.5 rounded text-sm font-medium disabled:opacity-40";

export default function ReviewPage({ id }) {
  const [inv, setInv] = useState(null);
  const [draft, setDraft] = useState(null);
  const [base, setBase] = useState(null);
  const [focus, setFocus] = useState(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);

  const apply = useCallback((i) => { const d = toDraft(i); setInv(i); setBase(d); setDraft(d); }, []);
  useEffect(() => { api.get(id).then(apply).catch((e) => setErr(e.message)); }, [id, apply]);
  useEffect(() => { // wait for background OCR to finish
    if (inv?.processing_status !== "processing") return;
    const t = setInterval(() => api.get(id).then(apply).catch(() => {}), 2000);
    return () => clearInterval(t);
  }, [inv?.processing_status, id, apply]);

  if (!inv) return <p className="p-6">{err || "Loading…"}</p>;
  const dirty = JSON.stringify(draft) !== JSON.stringify(base);
  const editable = inv.processing_status !== "processing" && inv.processing_status !== "failed";

  const run = async (fn) => {
    setBusy(true); setErr("");
    try { await fn(); } catch (e) { setErr(e.message); } finally { setBusy(false); }
  };
  const save = () => run(async () => apply(await api.patch(id, buildPatch(draft, base))));
  const verify = async (force = false) => {
    setBusy(true); setErr("");
    try {
      if (dirty) apply(await api.patch(id, buildPatch(draft, base)));
      apply(await api.verify(id, force));
    } catch (e) {
      if (e.status === 409 && !force && window.confirm(`${e.message}\n\nVerify anyway?`)) { setBusy(false); return verify(true); }
      setErr(e.message);
    } finally { setBusy(false); }
  };
  const reprocess = () => window.confirm("Re-run OCR? Your manual corrections will be discarded.") &&
    run(async () => { await api.reprocess(id); apply(await api.get(id)); });
  const remove = () => window.confirm("Delete this invoice permanently?") &&
    run(async () => { await api.remove(id); window.location.hash = "#/"; });

  return (
    <div className="p-4 space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <a href="#/" className="text-sm text-blue-600">← All invoices</a>
        <h1 className="font-semibold">{inv.source_file}</h1>
        <Badge status={inv.processing_status} />
        <div className="ml-auto flex flex-wrap gap-2">
          <button className={`${btn} bg-blue-600 text-white`} disabled={!dirty || busy || !editable} onClick={save}>Save changes</button>
          <button className={`${btn} bg-green-600 text-white`} disabled={busy || !editable || (inv.processing_status === "verified" && !dirty)}
            onClick={() => verify()}>Verify</button>
          <button className={`${btn} border bg-white`} disabled={busy} onClick={() => run(() => downloadExcel({ ids: id }))}>Excel</button>
          <button className={`${btn} border bg-white`} disabled={busy} onClick={reprocess}>Reprocess</button>
          <button className={`${btn} border border-red-300 bg-white text-red-600`} disabled={busy} onClick={remove}>Delete</button>
        </div>
      </div>

      {err && <div className="rounded bg-red-50 border border-red-300 text-red-700 px-3 py-2 text-sm">{err}</div>}
      {inv.processing_status === "processing" && <div className="rounded bg-blue-50 px-3 py-2 text-sm">Reading the invoice… this page updates automatically.</div>}
      {inv.processing_status === "failed" && <div className="rounded bg-red-50 px-3 py-2 text-sm">Processing failed: {inv.error_message}</div>}
      {inv.duplicate_of_id && (
        <div className="rounded bg-amber-50 px-3 py-2 text-sm">
          Possible duplicate. <a className="text-blue-600 underline" href={`#/invoice/${inv.duplicate_of_id}`}>Open the other invoice</a>
        </div>
      )}

      <div className="grid lg:grid-cols-[minmax(0,5fr)_minmax(0,6fr)] gap-4">
        <div className="lg:sticky lg:top-3 self-start"><ImagePane inv={inv} focus={focus} /></div>
        {editable && (
          <div className="space-y-4">
            <section><h2 className="mb-2 font-medium">Invoice details</h2>
              <FieldsForm inv={inv} draft={draft} setDraft={setDraft} onFocus={setFocus} /></section>
            <section><h2 className="mb-2 font-medium">Line items</h2><ItemsTable draft={draft} setDraft={setDraft} /></section>
            {inv.issues.length > 0 && <section><h2 className="mb-2 font-medium">Checks</h2><Issues issues={inv.issues} /></section>}
          </div>
        )}
      </div>
    </div>
  );
}
