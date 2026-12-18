import assert from "node:assert/strict";
import { test } from "node:test";

const KEY = "AQID"; // bytes 1,2,3

async function run({ sub, status = "ok", owner = null, username = "1" }) {
  const calls = [];
  const store = new Map(owner ? [["candlr-push-user", owner]] : []);
  const make = (key) => ({
    endpoint: "https://push.example/x",
    options: { applicationServerKey: Uint8Array.from(key).buffer },
    toJSON: () => ({ endpoint: "https://push.example/x", keys: {} }),
    unsubscribe: async () => { calls.push("browser-unsubscribe"); current = null; },
  });
  let current = sub ? make(sub) : null;
  const reg = { pushManager: {
    getSubscription: async () => current,
    subscribe: async () => (current ??= make([1, 2, 3])),
  } };
  const globals = {
    navigator: { serviceWorker: { ready: Promise.resolve(reg), register: async () => reg } },
    PushManager: {},
    Notification: { permission: "granted" },
    localStorage: { getItem: (k) => store.get(k) ?? null, setItem: (k, v) => store.set(k, v), removeItem: (k) => store.delete(k) },
    fetch: async (url) => {
      calls.push(url.split("/").pop());
      return { ok: true, json: async () => ({ status, public_key: KEY }) };
    },
  };
  for (const [name, value] of Object.entries(globals)) Object.defineProperty(globalThis, name, { value, configurable: true });
  const { syncPush } = await import(`../src/lib/push.js?${Math.random()}`);
  return { result: await syncPush(username, KEY), calls };
}

const RENEWED = ["sync", "unsubscribe", "browser-unsubscribe", "subscribe"];

test("a subscription the server knows is left alone", async () => {
  assert.deepEqual(await run({ sub: [1, 2, 3] }), { result: "ok", calls: ["sync"] });
});
test("one the server dropped is replaced", async () => {
  assert.deepEqual(await run({ sub: [1, 2, 3], status: "missing" }), { result: "ok", calls: RENEWED });
});
test("one made with an old VAPID key is replaced", async () => {
  assert.deepEqual(await run({ sub: [9, 9, 9] }), { result: "ok", calls: RENEWED });
});
test("another account's subscription is not taken over", async () => {
  assert.deepEqual(await run({ sub: [1, 2, 3], status: "other" }), { result: "other", calls: ["sync"] });
});
test("a subscription the browser lost comes back for its owner only", async () => {
  assert.deepEqual(await run({ owner: "1" }), { result: "ok", calls: ["subscribe"] });
  assert.deepEqual(await run({ owner: "2" }), { result: "off", calls: [] });
});
