import React, { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";

import { useAuth } from "./AuthContext";
import api from "../services/api";
import { createRefreshQueue, noticeMatches, startLiveStream } from "../utils/live-stream";
import { canRunLive, startReconciliation } from "../utils/live-policy";

const LiveContext = createContext(null);

export function LiveProvider({ children }) {
  const { user, logout } = useAuth();
  const [status, setStatus] = useState("connecting");
  const [epoch, setEpoch] = useState(0);
  const [hasSubscribers, setHasSubscribers] = useState(false);
  const listeners = useRef(new Set());
  const logoutRef = useRef(logout);
  logoutRef.current = logout;
  const subscribe = useCallback((listener) => {
    listeners.current.add(listener);
    setHasSubscribers(true);
    return () => { listeners.current.delete(listener); setHasSubscribers(listeners.current.size > 0); };
  }, []);
  const emit = useCallback((notice) => { listeners.current.forEach((listener) => listener(notice)); }, []);

  useEffect(() => {
    const resume = () => setEpoch((value) => value + 1);
    document.addEventListener("visibilitychange", resume);
    window.addEventListener("online", resume);
    window.addEventListener("offline", resume);
    return () => {
      document.removeEventListener("visibilitychange", resume);
      window.removeEventListener("online", resume);
      window.removeEventListener("offline", resume);
    };
  }, []);

  useEffect(() => {
    const token = user?.access_token;
    if (!canRunLive({ token, subscribers: hasSubscribers ? 1 : 0, visible: !document.hidden, online: navigator.onLine !== false })) {
      setStatus(navigator.onLine === false ? "offline" : "paused");
      return undefined;
    }
    let active = true;
    const stop = startLiveStream({ url: `${api.defaults.baseURL.replace(/\/$/, "")}/events/stream`, token,
      onEvent: (notice) => { if (active) emit(notice); }, onStatus: (value) => { if (active) setStatus(value); },
      onSessionEnd: () => { if (active && localStorage.getItem("token") === token) logoutRef.current(); } });
    return () => { active = false; stop(); };
  }, [user?.access_token, epoch, emit, hasSubscribers]);

  useEffect(() => {
    if (!user?.access_token || !hasSubscribers || document.hidden || navigator.onLine === false) return undefined;
    return startReconciliation({ status,
      isActive: () => listeners.current.size > 0 && !document.hidden && navigator.onLine !== false,
      refresh: () => emit({ topics: ["dashboard", "services", "payments"], resync: true }) });
  }, [emit, status, user?.access_token, hasSubscribers, epoch]);

  const value = useMemo(() => ({ status, subscribe }), [status, subscribe]);
  return <LiveContext.Provider value={value}>{children}</LiveContext.Provider>;
}

export function useLiveStatus() { return useContext(LiveContext)?.status || "paused"; }

export function useLiveRefresh(topics, refresh, { serviceId, companyId } = {}) {
  const live = useContext(LiveContext);
  const refreshRef = useRef(refresh);
  refreshRef.current = refresh;
  const key = topics.join(",");
  const subscribe = live?.subscribe;
  useEffect(() => {
    if (!subscribe) return undefined;
    const queue = createRefreshQueue((notice) => refreshRef.current(notice));
    const unsubscribe = subscribe((notice) => {
      if (noticeMatches(notice, key.split(","), serviceId, companyId)) queue.request(notice);
    });
    return () => { unsubscribe(); queue.close(); };
  }, [subscribe, key, serviceId, companyId]);
}
