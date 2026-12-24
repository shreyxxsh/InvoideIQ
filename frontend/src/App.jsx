import { useCallback, useEffect, useState } from "react";
import { api } from "./services/api";
import InvoiceListPage from "./pages/InvoiceListPage.jsx";
import LoginPage from "./pages/LoginPage.jsx";
import ReportsPage from "./pages/ReportsPage.jsx";
import ReviewPage from "./pages/ReviewPage.jsx";

// Tiny hash router: "#/" = invoice list, "#/invoice/<id>" = review screen, "#/reports" = reports.
export default function App() {
  const [hash, setHash] = useState(window.location.hash);
  const [auth, setAuth] = useState(null); // null while the first check runs
  useEffect(() => {
    const on = () => setHash(window.location.hash);
    window.addEventListener("hashchange", on);
    return () => window.removeEventListener("hashchange", on);
  }, []);
  const checkAuth = useCallback(
    () => api.authStatus().then(setAuth).catch(() => setAuth({ auth_required: false, authenticated: true })), []);
  useEffect(() => { // also re-checked whenever any request answers "401 login required"
    checkAuth();
    window.addEventListener("invoiceiq-auth", checkAuth);
    return () => window.removeEventListener("invoiceiq-auth", checkAuth);
  }, [checkAuth]);

  if (!auth) return <p className="p-6">Loading…</p>;
  if (auth.auth_required && !auth.authenticated) return <LoginPage onDone={checkAuth} />;

  const m = hash.match(/^#\/invoice\/([\w-]+)/);
  return (
    <>
      <header className="bg-slate-900 text-white px-4 py-2 flex items-center gap-3">
        <a href="#/" className="font-semibold tracking-wide">InvoiceIQ</a>
        <a href="#/" className="text-sm text-slate-300 hover:text-white ml-4">Invoices</a>
        <a href="#/reports" className="text-sm text-slate-300 hover:text-white">Reports</a>
        {auth.auth_required && (
          <button onClick={() => api.logout().then(checkAuth)} className="ml-auto text-sm text-slate-300 hover:text-white">
            Log out
          </button>
        )}
      </header>
      {m ? <ReviewPage key={m[1]} id={m[1]} /> : hash === "#/reports" ? <ReportsPage /> : <InvoiceListPage />}
    </>
  );
}
