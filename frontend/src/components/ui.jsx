const COLORS = {
  processing: "bg-blue-100 text-blue-700", needs_review: "bg-amber-100 text-amber-800",
  ready: "bg-emerald-100 text-emerald-800", verified: "bg-green-600 text-white", failed: "bg-red-100 text-red-700",
};
export const Badge = ({ status }) => (
  <span className={`px-2 py-0.5 rounded-full text-xs font-medium whitespace-nowrap ${COLORS[status] || "bg-slate-100"}`}>
    {status === "needs_review" ? "needs review" : status}
  </span>
);
export const money = (v) =>
  v == null ? "—" : new Intl.NumberFormat("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(v);
export const when = (s) => new Date(s).toLocaleString();
