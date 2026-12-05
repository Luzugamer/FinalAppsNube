import test from "node:test";
import assert from "node:assert/strict";
import { setTimeout as delay } from "node:timers/promises";
import { createRefreshQueue, createSseParser, noticeMatches, startLiveStream } from "../src/utils/live-stream.js";

test("SSE frames can be fragmented, use CRLF and include heartbeat comments", () => {
  const events = [];
  const parse = createSseParser((kind, data) => events.push([kind, data]));
  parse(": keepalive\n\nevent: inva");
  parse('lidate\r\ndata: {"topics":["services"],\r\ndata: "service_ids":[7]}\r\n');
  parse('\r\nevent: ready\ndata: {"resync":true}\n\n');
  assert.deepEqual(events, [["invalidate", { topics: ["services"], service_ids: [7] }], ["ready", { resync: true }]]);
});

test("malformed or unbounded messages fail instead of accumulating memory", () => {
  assert.throws(() => createSseParser(() => {})("data: invalid\n\n"));
  assert.throws(() => createSseParser(() => {})("x".repeat(65537)));
});

test("views refresh only for their topics, order and company; reconnection requests a snapshot", () => {
  const notice = { topics: ["services"], company_ids: [8], service_ids: [7] };
  assert.equal(noticeMatches(notice, ["services"], 7, 8), true);
  assert.equal(noticeMatches(notice, ["services"], 6, 8), false);
  assert.equal(noticeMatches(notice, ["dashboard"], 7, 8), false);
  assert.equal(noticeMatches(notice, ["services"], 7, 9), false);
  assert.equal(noticeMatches({ topics: ["services"], resync: true }, ["services"], 7, 8), true);
});

test("bursts trigger one refresh and pending work never overlaps an in-flight refresh", async () => {
  let calls = 0, active = 0, maximum = 0;
  const queue = createRefreshQueue(async () => { calls++; maximum = Math.max(maximum, ++active); await delay(20); active--; }, 5);
  for (let i = 0; i < 30; i++) queue.request();
  await delay(12);
  for (let i = 0; i < 30; i++) queue.request();
  await delay(80);
  queue.close();
  assert.equal(calls, 2);
  assert.equal(maximum, 1);
});

test("unmounting cancels a pending refresh", async () => {
  let calls = 0;
  const queue = createRefreshQueue(() => { calls++; }, 10);
  queue.request(); queue.close();
  await delay(25);
  assert.equal(calls, 0);
});

function response(text) {
  return new Response(new ReadableStream({ start(controller) { controller.enqueue(new TextEncoder().encode(text)); controller.close(); } }),
    { headers: { "content-type": "text/event-stream" } });
}

test("stream authentication uses a header and session-ended terminates the connection", async () => {
  let options, requested;
  const notices = [], statuses = [];
  let finish;
  const done = new Promise((resolve) => { finish = resolve; });
  const stop = startLiveStream({ url: "http://local/api/events/stream", token: "private-test-token", onEvent: (data) => notices.push(data),
    onStatus: (status) => statuses.push(status), onSessionEnd: finish,
    fetchImpl: async (url, init) => { requested = url; options = init; return response('event: ready\ndata: {"resync":true}\n\nevent: session-ended\ndata: {}\n\n'); } });
  await done; stop();
  assert.equal(requested, "http://local/api/events/stream");
  assert.equal(options.headers.Authorization, "Bearer private-test-token");
  assert.equal(options.redirect, "error");
  assert.deepEqual(notices, [{ resync: true }]);
  assert.ok(statuses.includes("connected"));
});

test("HTTP authentication rejection stops without retrying credentials", async () => {
  let calls = 0, finish;
  const done = new Promise((resolve) => { finish = resolve; });
  const stop = startLiveStream({ url: "/api/events/stream", token: "test", onEvent() {}, onStatus() {}, onSessionEnd: finish,
    fetchImpl: async () => { calls++; return new Response("", { status: 401 }); } });
  await done; await delay(20); stop();
  assert.equal(calls, 1);
});

test("a dropped connection reconnects and delivers the fresh ready snapshot", async () => {
  let calls = 0, finish;
  const notices = [];
  const done = new Promise((resolve) => { finish = resolve; });
  const stop = startLiveStream({ url: "/api/events/stream", token: "test", onEvent: (notice) => notices.push(notice),
    onStatus() {}, onSessionEnd: finish, retryBaseMilliseconds: 5,
    fetchImpl: async () => { calls++; return response('event: ready\ndata: {"resync":true}\n\n' +
      (calls === 2 ? 'event: session-ended\ndata: {}\n\n' : '')); } });
  await done; stop();
  assert.equal(calls, 2);
  assert.deepEqual(notices, [{ resync: true }, { resync: true }]);
});

test("a stalled stream is cancelled and reconnected after the heartbeat deadline", async () => {
  let calls = 0, cancelled = false, finish;
  const done = new Promise((resolve) => { finish = resolve; });
  const stop = startLiveStream({ url: "/api/events/stream", token: "test", onEvent() {}, onStatus() {}, onSessionEnd: finish,
    idleMilliseconds: 10, retryBaseMilliseconds: 5,
    fetchImpl: async () => {
      calls++;
      if (calls > 1) return new Response("", { status: 401 });
      return new Response(new ReadableStream({ cancel() { cancelled = true; } }), { headers: { "content-type": "text/event-stream" } });
    } });
  await done; stop();
  assert.equal(calls, 2);
  assert.equal(cancelled, true);
});
