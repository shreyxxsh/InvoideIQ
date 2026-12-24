import { useState } from "react";
import { api } from "../services/api";

export default function LoginPage({ onDone }) {
  const [password, setPassword] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit(e) {
    e.preventDefault();
    setBusy(true);
    setErr("");
    try {
      await api.login(password);
      onDone();
    } catch (ex) {
      setErr(ex.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} className="max-w-sm mx-auto mt-24 bg-white rounded-lg shadow p-6 space-y-3">
      <h1 className="text-lg font-semibold">Sign in to InvoiceIQ</h1>
      <input type="password" autoFocus value={password} onChange={(e) => setPassword(e.target.value)}
        placeholder="Password" autoComplete="current-password" className="w-full border rounded px-3 py-2" />
      {err && <p className="text-sm text-red-600">{err}</p>}
      <button disabled={busy || !password} className="w-full bg-blue-600 text-white rounded py-2 font-medium disabled:opacity-40">
        Sign in
      </button>
    </form>
  );
}
