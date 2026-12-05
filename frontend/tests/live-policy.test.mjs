import test from "node:test";
import assert from "node:assert/strict";
import { setTimeout as delay } from "node:timers/promises";
import { canRunLive, paymentRefreshTargets, shouldRefreshProductCatalog, startReconciliation } from "../src/utils/live-policy.js";
import { createRefreshQueue } from "../src/utils/live-stream.js";

function clock() {
  let now = 0, identifier = 0;
  const timers = new Map();
  return {
    schedule(callback, interval) { const id = ++identifier; timers.set(id, { callback, interval, due: now + interval }); return id; },
    cancel(id) { timers.delete(id); },
    advance(milliseconds) {
      const end = now + milliseconds;
      while (true) {
        const next = [...timers.entries()].sort((a, b) => a[1].due - b[1].due)[0];
        if (!next || next[1].due > end) break;
        now = next[1].due;
        next[1].callback();
        if (timers.has(next[0])) next[1].due += next[1].interval;
      }
      now = end;
    },
  };
}

test("screens without consumers and hidden/offline sessions do not open SSE", () => {
  const active = { token: "test", subscribers: 1, visible: true, online: true };
  assert.equal(canRunLive(active), true);
  for (const override of [{ token: null }, { subscribers: 0 }, { visible: false }, { online: false }])
    assert.equal(canRunLive({ ...active, ...override }), false);
});

test("connected screens reconcile twice in three minutes instead of six times", () => {
  const time = clock();
  let calls = 0;
  const stop = startReconciliation({ ...time, status: "connected", isActive: () => true, refresh: () => calls++ });
  time.advance(180000);
  assert.equal(calls, 2);
  stop();
});

test("a missing notice is repaired by the 90-second snapshot", () => {
  const time = clock();
  let displayed = 1;
  const database = { version: 2 };
  const stop = startReconciliation({ ...time, status: "connected", isActive: () => true, refresh: () => { displayed = database.version; } });
  time.advance(89999);
  assert.equal(displayed, 1);
  time.advance(1);
  assert.equal(displayed, 2);
  stop();
});

test("unavailable SSE retains the 30-second fallback", () => {
  for (const status of ["connecting", "reconnecting"]) {
    const time = clock(); let calls = 0;
    const stop = startReconciliation({ ...time, status, isActive: () => true, refresh: () => calls++ });
    time.advance(90000);
    assert.equal(calls, 3);
    stop();
  }
});

test("hidden screens do not query and stopping cancels later snapshots", () => {
  const time = clock(); let visible = false, calls = 0;
  const stop = startReconciliation({ ...time, status: "connected", isActive: () => visible, refresh: () => calls++ });
  time.advance(180000); assert.equal(calls, 0);
  visible = true;
  time.advance(90000); assert.equal(calls, 1);
  stop(); time.advance(180000); assert.equal(calls, 1);
});

test("paused and offline states schedule no background reconciliation", () => {
  for (const status of ["paused", "offline"])
    startReconciliation({ status, isActive: () => true, schedule() { assert.fail("Unexpected timer"); }, refresh() {} })();
});

test("a payment-only event reloads payments while a full snapshot reloads both datasets", () => {
  assert.deepEqual(paymentRefreshTargets({ topics: ["payments", "dashboard"] }), ["payments"]);
  assert.deepEqual(paymentRefreshTargets({ topics: ["services", "payments"] }), ["payments", "services"]);
  assert.deepEqual(paymentRefreshTargets({ topics: ["payments"], resync: true }), ["payments", "services"]);
});

test("status-only updates do not reload stock but consumption and snapshots do", () => {
  const items = [{ id: 4, producto_id: 8, cantidad: 1 }, { id: 5, producto_id: 9, cantidad: 2 }];
  const event = { topics: ["services"] };
  assert.equal(shouldRefreshProductCatalog(items, [...items].reverse(), event), false);
  assert.equal(shouldRefreshProductCatalog(items, [...items, { id: 6, producto_id: 3, cantidad: 1 }], event), true);
  assert.equal(shouldRefreshProductCatalog(items, [{ ...items[0], cantidad: 2 }, items[1]], event), true);
  assert.equal(shouldRefreshProductCatalog(items, items, { ...event, resync: true }), true);
});

test("coalescing retains both datasets and a pending full reconciliation", async () => {
  const received = [];
  const queue = createRefreshQueue((notice) => { received.push(notice); }, 5);
  queue.request({ topics: ["payments"], service_ids: [1] });
  queue.request({ topics: ["services"], service_ids: [2], resync: true });
  await delay(30);
  queue.close();
  assert.equal(received.length, 1);
  assert.deepEqual(paymentRefreshTargets(received[0]), ["payments", "services"]);
  assert.equal(received[0].resync, true);
  assert.deepEqual(received[0].service_ids, [1, 2]);
});

test("events arriving during a request keep their own pending refresh reason", async () => {
  const received = [];
  let entered, release;
  const started = new Promise((resolve) => { entered = resolve; });
  const waiting = new Promise((resolve) => { release = resolve; });
  const queue = createRefreshQueue(async (notice) => {
    received.push(notice);
    if (received.length === 1) { entered(); await waiting; }
  }, 5);
  queue.request({ topics: ["payments"] });
  await started;
  queue.request({ topics: ["services"], resync: true });
  release(); await delay(30); queue.close();
  assert.equal(received.length, 2);
  assert.equal(received[0].resync, undefined);
  assert.equal(received[1].resync, true);
});
