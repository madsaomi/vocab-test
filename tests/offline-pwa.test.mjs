import assert from "node:assert/strict";
import { randomUUID } from "node:crypto";
import { readFile } from "node:fs/promises";
import path from "node:path";
import test from "node:test";
import vm from "node:vm";
import {
  clearUserCacheAndDrafts,
  getOfflineDraft,
  getTypingDraft,
  saveOfflineDraft,
  saveTypingDraft,
  syncOfflineDrafts,
} from "../src/lib/offline-drafts.ts";

const rootDir = path.resolve(import.meta.dirname, "..");

function createMemoryStorage(initial = {}) {
  const map = new Map(Object.entries(initial));
  return {
    get length() {
      return map.size;
    },
    key(index) {
      return [...map.keys()][index] ?? null;
    },
    getItem(k) {
      return map.has(k) ? map.get(k) : null;
    },
    setItem(k, v) {
      map.set(k, String(v));
    },
    removeItem(k) {
      map.delete(k);
    },
    clear() {
      map.clear();
    },
    _dump() {
      return Object.fromEntries(map.entries());
    },
  };
}

function loadServiceWorker(mockCaches) {
  const listeners = new Map();
  const selfObj = {
    location: { origin: "http://localhost:3000" },
    skipWaiting: async () => {},
    clients: { claim: async () => {} },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
  };
  const context = vm.createContext({
    self: selfObj,
    caches: mockCaches,
    URL,
    Promise,
    fetch: async () => {
      throw new Error("Unexpected network fetch in SW test");
    },
  });
  return {
    context,
    listeners,
    async init() {
      const code = await readFile(path.join(rootDir, "public", "sw.js"), "utf8");
      vm.runInContext(code, context, { filename: "public/sw.js" });
    },
  };
}

test("public/sw.js handles CLEAR_USER_CACHE by deleting all caches and acknowledging via MessagePort", async () => {
  const cacheStore = new Map([
    ["stanford-vocab-shell-v1", new Set(["/icon.svg"])],
    ["extra-user-cache", new Set(["/stale"])],
  ]);
  const deletedKeys = [];
  const mockCaches = {
    async keys() {
      return [...cacheStore.keys()];
    },
    async delete(key) {
      deletedKeys.push(key);
      return cacheStore.delete(key);
    },
    async open(name) {
      if (!cacheStore.has(name)) cacheStore.set(name, new Set());
      return {
        async addAll(items) {
          for (const item of items) cacheStore.get(name).add(item);
        },
      };
    },
    async match() {
      return undefined;
    },
  };

  const sw = loadServiceWorker(mockCaches);
  await sw.init();

  const messageHandlers = sw.listeners.get("message") ?? [];
  assert.ok(messageHandlers.length > 0, "sw.js must register a message listener");

  const waitPromises = [];
  const postedBack = [];
  const mockPort = {
    postMessage(payload) {
      postedBack.push(payload);
    },
  };

  for (const handler of messageHandlers) {
    handler({
      data: { type: "CLEAR_USER_CACHE" },
      ports: [mockPort],
      waitUntil(promise) {
        waitPromises.push(promise);
      },
    });
  }

  assert.ok(waitPromises.length > 0, "CLEAR_USER_CACHE must call event.waitUntil");
  await Promise.all(waitPromises);

  assert.deepEqual(deletedKeys.sort(), ["extra-user-cache", "stanford-vocab-shell-v1"]);
  assert.equal(cacheStore.size, 0);
  assert.deepEqual(JSON.parse(JSON.stringify(postedBack)), [{ type: "CLEAR_USER_CACHE_DONE" }]);
});

test("public/sw.js never caches /api/*, /account/*, or non-GET requests", async () => {
  const mockCaches = {
    async keys() {
      return [];
    },
    async delete() {
      return true;
    },
    async open() {
      return { async addAll() {} };
    },
    async match() {
      return undefined;
    },
  };
  const sw = loadServiceWorker(mockCaches);
  await sw.init();

  const fetchHandlers = sw.listeners.get("fetch") ?? [];
  assert.ok(fetchHandlers.length > 0);

  for (const req of [
    { method: "GET", url: "http://localhost:3000/api/me" },
    { method: "POST", url: "http://localhost:3000/api/sessions/123/answers" },
    { method: "GET", url: "http://localhost:3000/account" },
    { method: "GET", url: "http://localhost:3000/account/assignments/123/check" },
  ]) {
    let responded = false;
    for (const handler of fetchHandlers) {
      handler({
        request: req,
        respondWith() {
          responded = true;
        },
      });
    }
    assert.equal(responded, false, `sw.js must not intercept ${req.method} ${req.url}`);
  }
});

test("syncOfflineDrafts sends drafts with stable client_event_id, deduplicates concurrent runs, and handles status codes", async () => {
  const sessionA = randomUUID();
  const sessionB = randomUUID();
  const eventA = randomUUID();
  const eventB = randomUUID();
  const keyA = `sv_offline_draft_v1:check:${sessionA}:0:1`;
  const keyB = `sv_offline_draft_v1:followup:${sessionB}:1:2`;

  const storage = createMemoryStorage({
    [keyA]: JSON.stringify({
      client_event_id: eventA,
      session_kind: "check",
      session_id: sessionA,
      round_number: 0,
      question: 1,
      step: "write",
      answer: "lantern",
      saved_at: new Date().toISOString(),
    }),
    [keyB]: JSON.stringify({
      client_event_id: eventB,
      session_kind: "followup",
      session_id: sessionB,
      round_number: 1,
      question: 2,
      step: "correction_skip",
      answer: "",
      saved_at: new Date().toISOString(),
    }),
  });

  const calls = [];
  let releaseFirst;
  const firstGate = new Promise((resolve) => {
    releaseFirst = resolve;
  });

  const slowFetch = async (input, init) => {
    const url = String(input);
    const parsedBody = JSON.parse(String(init?.body ?? "{}"));
    calls.push({ url, method: init?.method, body: parsedBody });
    if (calls.length === 1) {
      await firstGate;
    }
    if (url.includes(sessionA)) {
      return new Response(
        JSON.stringify({
          session_id: sessionA,
          session_kind: "check",
          round_number: 0,
          question: 1,
          phase: "pronunciation",
          answer: "lantern",
          accepted: true,
          replayed: true,
          client_event_id: eventA,
        }),
        { status: 200, headers: { "content-type": "application/json" } },
      );
    }
    return new Response(JSON.stringify({ error: "already_answered" }), {
      status: 409,
      headers: { "content-type": "application/json" },
    });
  };

  // Trigger two concurrent sync calls; single-flight lock must avoid duplicate POSTs
  const p1 = syncOfflineDrafts(storage, slowFetch);
  const p2 = syncOfflineDrafts(storage, slowFetch);
  releaseFirst();
  await Promise.all([p1, p2]);

  assert.equal(calls.length, 2, "Concurrent syncOfflineDrafts calls must only send each draft once");
  const callA = calls.find((c) => c.url === `/api/sessions/${sessionA}/answers`);
  const callB = calls.find((c) => c.url === `/api/sessions/${sessionB}/answers`);
  assert.ok(callA);
  assert.ok(callB);
  assert.equal(callA.method, "POST");
  assert.equal(callA.body.client_event_id, eventA);
  assert.equal(callA.body.answer, "lantern");
  assert.equal(callB.body.client_event_id, eventB);

  // Both 200 (replayed) and 409 drafts must be removed after sync, with no answer keys written to storage
  assert.equal(storage.getItem(keyA), null);
  assert.equal(storage.getItem(keyB), null);
  assert.deepEqual(storage._dump(), {});
});

test("saveOfflineDraft rejects answer keys, preserves client_event_id, and transient failures retain drafts", async () => {
  const sessionId = randomUUID();
  const storage = createMemoryStorage();
  const ctx = { sessionKind: "review", sessionId, roundNumber: 0, question: 1 };

  // Hard invariant: never store word/expected/correct_spelling/audio/reference_audio/verdict
  for (const forbidden of ["word", "expected", "correct_spelling", "audio", "reference_audio", "verdict"]) {
    assert.throws(
      () =>
        saveOfflineDraft(
          {
            session_kind: "review",
            session_id: sessionId,
            round_number: 0,
            question: 1,
            step: "write",
            answer: "harbor",
            [forbidden]: "secret",
          },
          storage,
        ),
      /answer key/i,
    );
  }

  // Saving twice for the same slot preserves the original client_event_id
  const firstDraft = saveOfflineDraft(
    {
      session_kind: "review",
      session_id: sessionId,
      round_number: 0,
      question: 1,
      step: "write",
      answer: "harbor",
    },
    storage,
  );
  const secondDraft = saveOfflineDraft(
    {
      session_kind: "review",
      session_id: sessionId,
      round_number: 0,
      question: 1,
      step: "write",
      answer: "harbor-edited",
    },
    storage,
  );
  assert.equal(secondDraft.client_event_id, firstDraft.client_event_id);
  assert.equal(getOfflineDraft(ctx, storage)?.answer, "harbor-edited");

  saveTypingDraft(ctx, "harbor-typing", storage);
  assert.equal(getTypingDraft(ctx, storage), "harbor-typing");

  const key = `sv_offline_draft_v1:review:${sessionId}:0:1`;
  for (const outcome of [
    async () => new Response(JSON.stringify({ error: "unauthorized" }), { status: 401 }),
    async () => new Response(JSON.stringify({ error: "rate_limited" }), { status: 429 }),
    async () => new Response(JSON.stringify({ error: "server_error" }), { status: 500 }),
    async () => {
      throw new TypeError("Failed to fetch");
    },
  ]) {
    let sentBody;
    const result = await syncOfflineDrafts(storage, async (_url, init) => {
      sentBody = JSON.parse(String(init?.body ?? "{}"));
      return outcome();
    });

    assert.equal(result.failed, 1);
    assert.ok(storage.getItem(key) !== null, "Transient error must preserve draft for retry");
    assert.equal(sentBody.client_event_id, firstDraft.client_event_id);
    for (const forbidden of ["word", "expected", "audio", "reference_audio", "verdict"]) {
      assert.equal(Object.hasOwn(sentBody, forbidden), false, `Must not send forbidden key ${forbidden}`);
    }
  }
});

test("clearUserCacheAndDrafts clears draft/typing keys, dispatches CLEAR_USER_CACHE, and never hangs", async () => {
  const storage = createMemoryStorage({
    "sv_offline_draft_v1:check:abc:0:1": "{}",
    "sv_typing_draft_v1:check:abc:0:1": "draft text",
    unrelated_key: "keep-me",
  });

  const postedMessages = [];
  await clearUserCacheAndDrafts({
    storage,
    serviceWorker: {
      controller: {
        postMessage(msg, transfer) {
          postedMessages.push(msg);
          const port = transfer?.[0];
          if (port) {
            port.postMessage({ type: "CLEAR_USER_CACHE_DONE" });
          }
        },
      },
    },
    timeoutMs: 500,
  });

  assert.equal(storage.getItem("sv_offline_draft_v1:check:abc:0:1"), null);
  assert.equal(storage.getItem("sv_typing_draft_v1:check:abc:0:1"), null);
  assert.equal(storage.getItem("unrelated_key"), "keep-me");
  assert.ok(postedMessages.some((m) => m?.type === "CLEAR_USER_CACHE"));

  // Verify bounded timeout when SW does not respond
  storage.setItem("sv_offline_draft_v1:check:def:0:1", "{}");
  const started = Date.now();
  await clearUserCacheAndDrafts({
    storage,
    serviceWorker: {
      controller: {
        postMessage() {
          // intentionally never ack
        },
      },
      ready: new Promise(() => {}),
    },
    timeoutMs: 150,
  });
  const elapsed = Date.now() - started;
  assert.equal(storage.getItem("sv_offline_draft_v1:check:def:0:1"), null);
  assert.ok(elapsed < 1000, `clearUserCacheAndDrafts took ${elapsed}ms; expected bounded timeout`);
});
