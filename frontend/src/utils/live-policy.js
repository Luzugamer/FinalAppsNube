// Periodic snapshots repair lost Pub/Sub notices; stream events remain immediate.
export const CONNECTED_RECONCILIATION_MS = 90000;
export const FALLBACK_RECONCILIATION_MS = 30000;

export function canRunLive({ token, subscribers, visible, online }) {
  return Boolean(token && subscribers > 0 && visible && online);
}

export function startReconciliation({ status, refresh, isActive, schedule = setInterval, cancel = clearInterval }) {
  if (["paused", "offline"].includes(status)) return () => {};
  const interval = status === "connected" ? CONNECTED_RECONCILIATION_MS : FALLBACK_RECONCILIATION_MS;
  const timer = schedule(() => { if (isActive()) refresh(); }, interval);
  return () => cancel(timer);
}

export function paymentRefreshTargets(notice) {
  if (!notice || notice.resync) return ["payments", "services"];
  return ["payments", "services"].filter((topic) => notice.topics?.includes(topic));
}

export function shouldRefreshProductCatalog(previousItems, nextItems, notice) {
  if (!notice || notice.resync) return true;
  const consumption = (items) => (items || []).map(({ id, producto_id, cantidad }) =>
    [id, producto_id, cantidad]).sort((a, b) => a[0] - b[0]);
  return JSON.stringify(consumption(previousItems)) !== JSON.stringify(consumption(nextItems));
}
