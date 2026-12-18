// Web push subscription handling, shared by the layout and the settings page.
// The browser and the server each hold half of a subscription, and either half
// can disappear on its own: browsers expire or drop subscriptions, and the
// server deletes ones the push service reports as gone. syncPush() repairs that
// on page load, so "on" in the browser means the server can actually reach it.

// Which account turned notifications on in this browser.
const OWNER_KEY = "candlr-push-user";

export function pushSupported() {
  return "serviceWorker" in navigator && "PushManager" in globalThis && "Notification" in globalThis;
}

function keyBytes(base64) {
  const padded = (base64 + "=".repeat((4 - (base64.length % 4)) % 4)).replace(/-/g, "+").replace(/_/g, "/");
  return Uint8Array.from(atob(padded), (c) => c.charCodeAt(0));
}

function usesKey(sub, key) {
  const current = sub.options?.applicationServerKey;
  if (!current) return true; // Not exposed by this browser, so assume it matches.
  const bytes = new Uint8Array(current);
  return bytes.length === key.length && bytes.every((b, i) => b === key[i]);
}

function post(path, sub) {
  const { endpoint, keys } = sub.toJSON();
  return fetch(`/api/notifications/webpush/${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ endpoint, keys }),
  });
}

/** Subscribes this browser and registers it to the signed-in account. */
export async function enablePush(username, publicKey) {
  await navigator.serviceWorker.register("/sw.js");
  const reg = await navigator.serviceWorker.ready;
  const key = keyBytes(publicKey);
  const existing = await reg.pushManager.getSubscription();
  // A subscription made with an older VAPID key can't be reused or replaced
  // in place: the push service rejects every message sent to it.
  if (existing && !usesKey(existing, key)) await existing.unsubscribe();
  const sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: key });
  const res = await post("subscribe", sub);
  if (res.ok) localStorage.setItem(OWNER_KEY, String(username));
  return res;
}

export async function disablePush(sub) {
  await fetch("/api/notifications/webpush/unsubscribe", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ endpoint: sub.endpoint }),
  });
  await sub.unsubscribe();
  localStorage.removeItem(OWNER_KEY);
}

async function sync(username, publicKey) {
  if (!pushSupported() || Notification.permission !== "granted") return "off";
  const reg = await navigator.serviceWorker.ready;
  const sub = await reg.pushManager.getSubscription();
  const owned = localStorage.getItem(OWNER_KEY) === String(username);
  if (!sub && !owned) return "off";

  if (!publicKey) {
    const res = await fetch("/api/notifications/webpush/public-key");
    publicKey = res.ok ? (await res.json()).public_key : null;
    if (!publicKey) return "off";
  }

  if (sub) {
    const res = await post("sync", sub);
    if (!res.ok) return "off";
    const { status } = await res.json();
    if (status === "other") return "other";
    if (status === "ok" && usesKey(sub, keyBytes(publicKey))) {
      localStorage.setItem(OWNER_KEY, String(username));
      return "ok";
    }
    // The server dropped it (usually because it is dead) or the key changed.
    await disablePush(sub);
    localStorage.setItem(OWNER_KEY, String(username)); // Retry next load if this fails.
  }
  return (await enablePush(username, publicKey)).ok ? "ok" : "off";
}

let pending;

/** Runs once per page. Resolves to "ok", "off" or "other" (another account's). */
export function syncPush(username, publicKey) {
  pending ??= sync(username, publicKey).catch((err) => {
    console.warn("[push] Sync failed:", err);
    return "off";
  });
  return pending;
}
