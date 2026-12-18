import { useState } from "react";
import { api } from "../services/api";
import { FIELDS, ITEM_COLS, emptyItem } from "../services/draft";

const LOW = 0.8;
const lowConf = (m) => m && m.confidence < LOW && m.method !== "user";

// Page image with boxes: blue = field being edited, amber = low-confidence fields.
// Positions are percentages of the processed page size (inv.pages), so they scale with the image.
export function ImagePane({ inv, focus }) {
  const [page, setPage] = useState(1);
  const pg = inv.pages.find((p) => p.page === page);
  const boxes = Object.entries(inv.field_meta).filter(
    ([k, m]) => m.bbox && m.page === page && (k === focus || lowConf(m)));
  return (
    <div className="space-y-2">
      {inv.pages.length > 1 && (
        <div className="flex gap-1">
          {inv.pages.map((p) => (
            <button key={p.page} onClick={() => setPage(p.page)}
              className={`px-2 py-1 text-sm rounded border ${p.page === page ? "bg-slate-800 text-white" : "bg-white"}`}>
              Page {p.page}
            </button>
          ))}
        </div>
      )}
      <div className="relative border rounded bg-white overflow-hidden">
        <img src={api.pageImage(inv.id, page)} alt={`Page ${page}`} className="w-full block" />
        {pg && boxes.map(([k, m]) => (
          <div key={k} title={k} className={`absolute border-2 pointer-events-none ${
            k === focus ? "border-blue-600 bg-blue-500/20" : "border-amber-500 bg-amber-300/20"}`}
            style={{
              left: `${(m.bbox[0] / pg.width) * 100}%`, top: `${(m.bbox[1] / pg.height) * 100}%`,
              width: `${((m.bbox[2] - m.bbox[0]) / pg.width) * 100}%`, height: `${((m.bbox[3] - m.bbox[1]) / pg.height) * 100}%`,
            }} />
        ))}
      </div>
      <p className="text-xs text-slate-500">Blue = selected field · amber = low confidence</p>
    </div>
  );
}

export function FieldsForm({ inv, draft, setDraft, onFocus }) {
  const flagged = new Set(inv.issues.filter((i) => i.severity !== "info").map((i) => i.field));
  return (
    <div className="grid grid-cols-2 xl:grid-cols-3 gap-3">
      {FIELDS.map(([k, label, type]) => {
        const m = inv.field_meta[k];
        return (
          <label key={k} className="text-xs text-slate-600">
            <span className="flex justify-between">
              {label}
              {m?.method === "derived" && <em className="text-slate-400">calculated</em>}
              {m?.method === "user" && <em className="text-blue-500">edited</em>}
            </span>
            <input value={draft.fields[k]} type={type === "date" ? "date" : "text"}
              inputMode={type === "n" ? "decimal" : undefined} onFocus={() => onFocus(k)}
              onChange={(e) => setDraft((d) => ({ ...d, fields: { ...d.fields, [k]: e.target.value } }))}
              className={`mt-0.5 w-full rounded border px-2 py-1 text-sm text-slate-900 ${
                flagged.has(k) ? "border-red-400 bg-red-50" : lowConf(m) ? "border-amber-400 bg-amber-50" : "border-slate-300 bg-white"}`} />
          </label>
        );
      })}
    </div>
  );
}

export function ItemsTable({ draft, setDraft }) {
  const setCell = (i, k, v) => setDraft((d) => ({ ...d, items: d.items.map((it, j) => (j === i ? { ...it, [k]: v } : it)) }));
  return (
    <div className="overflow-x-auto">
      <table className="min-w-full text-sm">
        <thead>
          <tr className="text-left text-xs text-slate-500">
            {["#", ...ITEM_COLS.map((c) => c[1]), ""].map((h, i) => <th key={i} className="px-1 py-1 font-medium">{h}</th>)}
          </tr>
        </thead>
        <tbody>
          {draft.items.map((it, i) => (
            <tr key={i} className="border-t">
              <td className="px-1 text-slate-400">{i + 1}</td>
              {ITEM_COLS.map(([k, , wide]) => (
                <td key={k} className="px-0.5 py-0.5">
                  <input value={it[k]} onChange={(e) => setCell(i, k, e.target.value)}
                    className={`rounded border border-slate-300 bg-white px-1 py-0.5 ${wide ? "w-48" : "w-20"}`} />
                </td>
              ))}
              <td>
                <button title="Remove row" className="px-1 text-red-500"
                  onClick={() => setDraft((d) => ({ ...d, items: d.items.filter((_, j) => j !== i) }))}>✕</button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <button className="mt-2 text-sm text-blue-600" onClick={() => setDraft((d) => ({ ...d, items: [...d.items, emptyItem()] }))}>
        + Add row
      </button>
    </div>
  );
}

const SEV = { error: "text-red-700 bg-red-50", warning: "text-amber-800 bg-amber-50", info: "text-slate-600 bg-slate-100" };
export const Issues = ({ issues }) => (
  <ul className="space-y-1 text-sm">
    {issues.map((i, n) => (
      <li key={n} className={`rounded px-2 py-1 ${SEV[i.severity]}`}>
        <b className="mr-1">{i.field}</b>{i.message}
      </li>
    ))}
  </ul>
);
