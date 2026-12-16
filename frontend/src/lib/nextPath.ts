// A return destination must stay on this installation, including after URL
// normalization (backslashes can otherwise turn a path into another host).
export function nextPath(raw: string | null): string {
  if (!raw || !raw.startsWith("/") || raw.startsWith("//") || /[\\\x00-\x1f]/.test(raw)) return "/";
  const url = new URL(raw, "https://candlr.invalid");
  return url.origin === "https://candlr.invalid" ? url.pathname + url.search + url.hash : "/";
}
