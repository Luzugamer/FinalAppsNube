// Fetch streaming supports the same Authorization header as the REST API.
// Authentication material is never placed in the URL or event payload.
export function createSseParser(onEvent) {
  let buffer = "";
  return (chunk) => {
    buffer += chunk;
    if (buffer.length > 65536) throw new Error("Event stream exceeded its frame limit");
    let match;
    while ((match = /\r?\n\r?\n/.exec(buffer))) {
      const frame = buffer.slice(0, match.index);
      buffer = buffer.slice(match.index + match[0].length);
      let event = "message";
      const lines = [];
      for (const line of frame.split(/\r?\n/)) {
        if (line.startsWith("event:")) event = line.slice(6).trim();
        if (line.startsWith("data:")) lines.push(line.slice(5).trimStart());
      }
      if (lines.length) onEvent(event, JSON.parse(lines.join("\n")));
    }
  };
}

export function createRefreshQueue(refresh, delay = 200) {
  let timer = null, running = false, pending = false, closed = false;
  let pendingNotice;
  const request = (notice) => {
    if (closed) return;
    if (notice) pendingNotice = mergeRefreshNotices(pendingNotice, notice);
    pending = true;
    if (!running && timer === null) timer = setTimeout(run, delay);
  };
  const run = async () => {
    timer = null;
    if (closed) return;
    running = true; pending = false;
    const notice = pendingNotice;
    pendingNotice = undefined;
    try { await refresh(notice); } catch { /* The view keeps its previous data and error handling. */ }
    finally { running = false; if (pending) request(); }
  };
  return { request, close() { closed = true; if (timer !== null) clearTimeout(timer); } };
}

export function mergeRefreshNotices(previous, next) {
  if (!previous) return next;
  return { topics: [...new Set([...(previous.topics || []), ...(next.topics || [])])],
    service_ids: [...new Set([...(previous.service_ids || []), ...(next.service_ids || [])])],
    company_ids: [...new Set([...(previous.company_ids || []), ...(next.company_ids || [])])],
    resync: Boolean(previous.resync || next.resync) };
}

export function noticeMatches(notice, topics, serviceId, companyId) {
  if (!notice?.topics?.some((topic) => topics.includes(topic))) return false;
  if (companyId != null && notice.company_ids?.length && !notice.company_ids.includes(Number(companyId))) return false;
  return notice.resync || serviceId == null || notice.service_ids?.includes(Number(serviceId));
}

export function startLiveStream({ url, token, onEvent, onStatus, onSessionEnd, fetchImpl = fetch, idleMilliseconds = 45000, retryBaseMilliseconds = 1000 }) {
  const controller = new AbortController();
  let retryTimer;
  const wait = (milliseconds) => new Promise((resolve) => {
    const done = () => { clearTimeout(retryTimer); controller.signal.removeEventListener("abort", done); resolve(); };
    retryTimer = setTimeout(done, milliseconds);
    controller.signal.addEventListener("abort", done, { once: true });
  });
  (async () => {
    let attempt = 0;
    while (!controller.signal.aborted) {
      onStatus(attempt ? "reconnecting" : "connecting");
      let reader;
      try {
        const response = await fetchImpl(url, { headers: { Authorization: `Bearer ${token}`, Accept: "text/event-stream" },
          signal: controller.signal, cache: "no-store", redirect: "error" });
        if ([400, 401, 403].includes(response.status)) { onSessionEnd(); return; }
        if (!response.ok || !response.headers.get("content-type")?.startsWith("text/event-stream") || !response.body) throw new Error("Live connection unavailable");
        reader = response.body.getReader();
        const decoder = new TextDecoder();
        const parse = createSseParser((kind, data) => {
          if (kind === "session-ended") { onSessionEnd(); controller.abort(); return; }
          if (kind === "ready") { attempt = 0; onStatus("connected"); }
          if (kind === "ready" || kind === "invalidate") onEvent(data);
        });
        while (!controller.signal.aborted) {
          let idleTimer;
          const timeout = new Promise((_, reject) => { idleTimer = setTimeout(() => reject(new Error("Live heartbeat timeout")), idleMilliseconds); });
          let part;
          try { part = await Promise.race([reader.read(), timeout]); } finally { clearTimeout(idleTimer); }
          const { value, done } = part;
          if (done) break;
          parse(decoder.decode(value, { stream: true }));
        }
      } catch { /* Reconnect with a fresh snapshot after a network or Redis interruption. */ }
      finally { if (reader) { try { await reader.cancel(); } catch {} reader.releaseLock(); } }
      if (!controller.signal.aborted) {
        onStatus("reconnecting");
        await wait(Math.min(30000, retryBaseMilliseconds * 2 ** Math.min(attempt++, 5)) * (0.8 + Math.random() * 0.4));
      }
    }
  })();
  return () => { controller.abort(); clearTimeout(retryTimer); };
}
