import React, { useEffect, useState } from "react";
import { KeyRound, ShieldCheck } from "lucide-react";
import QRCode from "qrcode";
import api from "../services/api";
import { useAuth } from "../context/AuthContext";

function errorMessage(error) {
  const detail = error.response?.data?.detail;
  return typeof detail === "string" ? detail : "No se pudo completar la operación. Revisa los datos e inténtalo de nuevo.";
}


export function AccountSecurity() {
  const { applySession } = useAuth();
  const [status, setStatus] = useState(null);
  const [password, setPassword] = useState("");
  const [factor, setFactor] = useState("");
  const [useRecovery, setUseRecovery] = useState(false);
  const [pending, setPending] = useState(null);
  const [image, setImage] = useState("");
  const [confirmation, setConfirmation] = useState("");
  const [codes, setCodes] = useState([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");

  const refresh = async () => setStatus((await api.get("/auth/mfa/status")).data);
  useEffect(() => { refresh().catch((err) => setError(errorMessage(err))); }, []);
  useEffect(() => {
    let cancelled = false;
    setImage("");
    if (pending) QRCode.toDataURL(pending.provisioning_uri, { width: 240, margin: 2 })
      .then((result) => { if (!cancelled) setImage(result); })
      .catch(() => { if (!cancelled) setError("No se pudo dibujar el QR. Puedes utilizar la clave manual."); });
    return () => { cancelled = true; };
  }, [pending]);
  useEffect(() => {
    if (!pending) return undefined;
    const timer = setTimeout(() => {
      setPending(null);
      setConfirmation("");
      setError("El enrolamiento expiró. Inícialo nuevamente.");
    }, pending.expires_in * 1000);
    return () => clearTimeout(timer);
  }, [pending]);

  async function operate(action) {
    if (busy || !password) return;
    setBusy(true); setError(""); setMessage(""); setCodes([]);
    try {
      const body = { password, use_recovery: useRecovery };
      if (factor.trim()) body.code = factor.trim();
      const path = action === "start" ? "enrollment/start" : action === "disable" ? "disable" : "recovery/regenerate";
      const response = (await api.post("/auth/mfa/" + path, body)).data;
      setPassword(""); setFactor("");
      if (action === "start") {
        setPending(response); setConfirmation("");
      } else {
        applySession(response.token);
        setCodes(response.recovery_codes || []);
        setMessage(action === "disable" ? "Verificación en dos pasos desactivada." : "Códigos renovados. Los anteriores ya no son válidos.");
        await refresh();
      }
    } catch (err) { setError(errorMessage(err)); }
    finally { setBusy(false); }
  }

  async function confirm(event) {
    event.preventDefault();
    if (busy) return;
    setBusy(true); setError("");
    try {
      const result = (await api.post("/auth/mfa/enrollment/confirm", {
        enrollment_id: pending.enrollment_id, code: confirmation,
      })).data;
      applySession(result.token);
      setCodes(result.recovery_codes);
      setPending(null); setConfirmation("");
      setMessage("Verificación en dos pasos activada. Las sesiones anteriores fueron invalidadas.");
      await refresh();
    } catch (err) { setError(errorMessage(err)); }
    finally { setBusy(false); }
  }

  function downloadCodes() {
    const url = URL.createObjectURL(new Blob(["SisTec - Códigos de recuperación\nCada código se utiliza una sola vez. Guárdalos en un lugar seguro.\n\n" + codes.join("\n")], { type: "text/plain;charset=utf-8" }));
    const link = document.createElement("a");
    link.href = url; link.download = "sistec-codigos-recuperacion.txt";
    link.click(); setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  return <div className="mx-auto max-w-3xl space-y-6">
    <header><h1 className="flex items-center gap-3 text-2xl font-bold text-slate-900"><ShieldCheck className="text-indigo-600" />Mi cuenta y seguridad</h1>
      <p className="mt-2 text-sm text-slate-600">Añade una aplicación autenticadora para proteger el acceso a tu cuenta.</p></header>
    {error && <p role="alert" className="rounded-xl border border-red-200 bg-red-50 p-4 text-sm text-red-800">{error}</p>}
    {message && <p role="status" className="rounded-xl border border-emerald-200 bg-emerald-50 p-4 text-sm text-emerald-800">{message}</p>}
    {status && <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
      <div className="flex flex-wrap items-center justify-between gap-3"><h2 className="text-lg font-semibold text-slate-900">Verificación en dos pasos</h2>
        <span className={`rounded-full px-3 py-1 text-sm font-semibold ${status.enabled ? "bg-emerald-100 text-emerald-800" : "bg-slate-100 text-slate-600"}`}>{status.enabled ? "Activada" : "Desactivada"}</span></div>
      <p className="mt-3 text-sm text-slate-600">Compatible con Google Authenticator, Microsoft Authenticator y Ente Auth. Cada código cambia cada 30 segundos.</p>
      {status.enabled && <p className="mt-2 text-sm text-slate-600">Códigos de recuperación disponibles: <strong>{status.recovery_remaining}</strong>.</p>}
      {!status.available && <p className="mt-4 text-sm text-amber-800">El operador debe configurar la clave de cifrado del segundo factor y, en producción, el acceso HTTPS.</p>}
      {!pending && status.available && <form className="mt-5 space-y-4" onSubmit={(event) => { event.preventDefault(); operate("start"); }}>
        <label className="block text-sm font-medium text-slate-700">Contraseña actual
          <input type="password" autoComplete="current-password" required maxLength={1024} value={password} onChange={(event) => setPassword(event.target.value)} disabled={busy}
            className="mt-2 block w-full rounded-xl border border-slate-300 px-3 py-2.5 outline-none focus:border-indigo-500" /></label>
        {status.enabled && <div className="space-y-3"><p className="text-sm text-slate-600">Si acabas de iniciar sesión con el segundo factor, puedes dejar el código vacío. En otro caso, confirma un nuevo código.</p>
          <label className="block text-sm font-medium text-slate-700">{useRecovery ? "Código de recuperación" : "Código del autenticador"}
            <input type="text" autoComplete="one-time-code" inputMode={useRecovery ? "text" : "numeric"} maxLength={useRecovery ? 80 : 6} value={factor} onChange={(event) => setFactor(event.target.value)} disabled={busy}
              className="mt-2 block w-full rounded-xl border border-slate-300 px-3 py-2.5 font-mono outline-none focus:border-indigo-500" /></label>
          <label className="flex items-center gap-2 text-sm text-slate-600"><input type="checkbox" checked={useRecovery} onChange={(event) => { setUseRecovery(event.target.checked); setFactor(""); }} />Usar un código de recuperación</label></div>}
        <div className="flex flex-wrap gap-3"><button type="submit" disabled={busy || !password} className="rounded-xl bg-indigo-600 px-4 py-2.5 text-sm font-semibold text-white disabled:opacity-50">{busy ? "Procesando..." : status.enabled ? "Cambiar autenticador" : "Configurar segundo factor"}</button>
          {status.enabled && <><button type="button" disabled={busy || !password} onClick={() => operate("regenerate")} className="rounded-xl border border-slate-300 px-4 py-2.5 text-sm font-semibold text-slate-700 disabled:opacity-50">Renovar recuperación</button>
          <button type="button" disabled={busy || !password} onClick={() => operate("disable")} className="rounded-xl border border-red-200 px-4 py-2.5 text-sm font-semibold text-red-700 disabled:opacity-50">Desactivar 2FA</button></>}</div>
      </form>}
      {pending && <div className="mt-6 space-y-4 border-t border-slate-100 pt-5">
        <h3 className="font-semibold text-slate-900">Vincula tu aplicación autenticadora</h3>
        <p className="text-sm text-slate-600">En la aplicación del teléfono, añade una cuenta y escanea este QR. En Microsoft Authenticator elige «Otra cuenta».</p>
        {image && <img className="mx-auto h-60 w-60 max-w-full" src={image} alt="QR para configurar el autenticador de tu cuenta" />}
        <p className="text-sm text-slate-600">También puedes introducir esta clave manualmente:</p>
        <code className="block break-all rounded-xl bg-slate-50 p-3 font-mono text-sm text-slate-800">{pending.secret}</code>
        <form onSubmit={confirm} className="space-y-3"><label className="block text-sm font-medium text-slate-700">Código de seis dígitos
          <input autoComplete="one-time-code" inputMode="numeric" pattern="[0-9]{6}" maxLength={6} required value={confirmation} onChange={(event) => setConfirmation(event.target.value)} disabled={busy}
            className="mt-2 block w-full rounded-xl border border-slate-300 px-3 py-2.5 font-mono text-lg" /></label>
          <div className="flex gap-3"><button disabled={busy} className="rounded-xl bg-indigo-600 px-4 py-2.5 text-sm font-semibold text-white disabled:opacity-50">Confirmar activación</button>
            <button type="button" disabled={busy} onClick={() => { setPending(null); setConfirmation(""); }} className="rounded-xl border border-slate-300 px-4 py-2.5 text-sm">Cancelar</button></div></form>
        <p className="text-xs text-slate-500">La configuración pendiente vence en cinco minutos. El código confirmado no se puede reutilizar en el siguiente acceso.</p>
      </div>}
    </section>}
    {codes.length > 0 && <section className="space-y-4 rounded-2xl border border-amber-200 bg-amber-50 p-6">
      <h2 className="flex items-center gap-2 text-lg font-semibold text-amber-950"><KeyRound />Guarda tus códigos de recuperación</h2>
      <p className="text-sm text-amber-900">Solo se muestran ahora. Cada código permite verificar un acceso cuando no tengas el teléfono y se utiliza una sola vez.</p>
      <ul className="grid gap-2 sm:grid-cols-2">{codes.map((code) => <li key={code}><code className="block break-all rounded-lg bg-white p-2 font-mono text-xs text-slate-900">{code}</code></li>)}</ul>
      <div className="flex flex-wrap gap-3"><button onClick={downloadCodes} className="rounded-xl bg-amber-900 px-4 py-2.5 text-sm font-semibold text-white">Descargar códigos</button>
        <button onClick={() => setCodes([])} className="rounded-xl border border-amber-300 px-4 py-2.5 text-sm font-semibold text-amber-950">Ya los guardé</button></div>
    </section>}
  </div>;
}
