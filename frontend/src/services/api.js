const BASE = "/api";

async function req(path, opts = {}) {
  const r = await fetch(BASE + path, opts);
  if (r.status === 401 && !path.startsWith("/auth/")) window.dispatchEvent(new Event("invoiceiq-auth")); // session ended
  if (!r.ok) {
    let msg = r.statusText;
    try {
      const j = await r.json();
      msg = typeof j.detail === "string" ? j.detail
        : (j.detail || []).map((e) => `${(e.loc || []).slice(1).join(".")}: ${e.msg}`).join("; ") || msg;
    } catch { /* keep statusText */ }
    throw Object.assign(new Error(msg), { status: r.status });
  }
  return r.status === 204 ? null : r.json();
}
const send = (method, body) => ({ method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

export const api = {
  list: (p = {}) => req("/invoices?" + new URLSearchParams(Object.entries(p).filter(([, v]) => v !== "" && v != null))),
  get: (id) => req(`/invoices/${id}`),
  patch: (id, body) => req(`/invoices/${id}`, send("PATCH", body)),
  verify: (id, force = false) => req(`/invoices/${id}/verify?force=${force}`, { method: "POST" }),
  reprocess: (id) => req(`/invoices/${id}/reprocess?force=true`, { method: "POST" }),
  remove: (id) => req(`/invoices/${id}`, { method: "DELETE" }),
  summary: (p = {}) => req("/reports/summary?" + new URLSearchParams(p)),
  accuracy: () => req("/reports/accuracy"),
  authStatus: () => req("/auth/status"),
  login: (password) => req("/auth/login", send("POST", { password })),
  logout: () => req("/auth/logout", { method: "POST" }),
  pageImage: (id, n) => `${BASE}/invoices/${id}/pages/${n}/image?dpi=130`,
  // Returns one result per file (also when every file is rejected, which the API answers with 422).
  async upload(files) {
    const f = new FormData();
    files.forEach((x) => f.append("files", x));
    const r = await fetch(`${BASE}/invoices/upload`, { method: "POST", body: f });
    if (r.status === 401) window.dispatchEvent(new Event("invoiceiq-auth"));
    const j = await r.json().catch(() => null);
    if (!Array.isArray(j)) throw new Error("Upload failed.");
    return j;
  },
};

export async function downloadExcel(params = {}) {
  const r = await fetch(`${BASE}/export/excel?` + new URLSearchParams(params));
  if (r.status === 401) window.dispatchEvent(new Event("invoiceiq-auth"));
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || "Export failed.");
  const a = Object.assign(document.createElement("a"), {
    href: URL.createObjectURL(await r.blob()), download: `InvoiceIQ_export_${Date.now()}.xlsx`,
  });
  a.click();
  URL.revokeObjectURL(a.href);
}
