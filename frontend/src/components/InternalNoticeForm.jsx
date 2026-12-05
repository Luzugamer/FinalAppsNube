import React, { useState } from "react";
import api from "../services/api";

export function InternalNoticeForm({ serviceId }) {
  const [message, setMessage] = useState("");
  const [saving, setSaving] = useState(false);
  const [feedback, setFeedback] = useState(null);

  const submit = async (event) => {
    event.preventDefault();
    if (saving || !message.trim()) return;
    setSaving(true);
    setFeedback(null);
    try {
      await api.post("/notifications/send", { servicio_id: serviceId, mensaje: message.trim() });
      setMessage("");
      setFeedback({ ok: true, text: "Aviso interno registrado. No se envió ningún mensaje al cliente." });
    } catch (error) {
      const detail = error?.response?.data?.detail;
      setFeedback({ ok: false, text: typeof detail === "string" ? detail : "No se pudo registrar el aviso interno." });
    } finally {
      setSaving(false);
    }
  };

  return (
    <form onSubmit={submit} className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
      <h2 className="font-semibold text-slate-900">Aviso interno de la orden</h2>
      <p id="notice-help" className="mt-1 text-sm text-slate-500">Guarda una anotación interna. No envía correos, SMS ni mensajes de WhatsApp.</p>
      <label htmlFor="internal-notice" className="mt-4 block text-sm font-medium text-slate-700">Mensaje</label>
      <textarea id="internal-notice" aria-describedby="notice-help" required maxLength={500} rows={3}
        value={message} disabled={saving} onChange={(event) => { setMessage(event.target.value); setFeedback(null); }}
        className="mt-1 w-full rounded-lg border border-slate-300 p-3 text-sm" />
      <p className="text-right text-xs text-slate-500">{message.length}/500</p>
      {feedback && <p role={feedback.ok ? "status" : "alert"} className={`mt-2 text-sm ${feedback.ok ? "text-green-700" : "text-red-700"}`}>{feedback.text}</p>}
      <button type="submit" disabled={saving || !message.trim()}
        className="mt-3 rounded-lg bg-indigo-600 px-4 py-2 text-sm font-semibold text-white disabled:opacity-50">
        {saving ? "Registrando…" : "Registrar aviso interno"}
      </button>
    </form>
  );
}
