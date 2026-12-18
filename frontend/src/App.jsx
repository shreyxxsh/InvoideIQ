import { useEffect, useState } from "react";
import InvoiceListPage from "./pages/InvoiceListPage.jsx";
import ReportsPage from "./pages/ReportsPage.jsx";
import ReviewPage from "./pages/ReviewPage.jsx";

// Tiny hash router: "#/" = invoice list, "#/invoice/<id>" = review screen, "#/reports" = reports.
export default function App() {
  const [hash, setHash] = useState(window.location.hash);
  useEffect(() => {
    const on = () => setHash(window.location.hash);
    window.addEventListener("hashchange", on);
    return () => window.removeEventListener("hashchange", on);
  }, []);
  const m = hash.match(/^#\/invoice\/([\w-]+)/);
  return (
    <>
      <header className="bg-slate-900 text-white px-4 py-2 flex items-center gap-3">
        <a href="#/" className="font-semibold tracking-wide">InvoiceIQ</a>
        <a href="#/" className="text-sm text-slate-300 hover:text-white ml-4">Invoices</a>
        <a href="#/reports" className="text-sm text-slate-300 hover:text-white">Reports</a>
      </header>
      {m ? <ReviewPage key={m[1]} id={m[1]} /> : hash === "#/reports" ? <ReportsPage /> : <InvoiceListPage />}
    </>
  );
}
