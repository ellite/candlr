// FastAPI returns `detail` as a string for HTTPException and as an array of
// validation errors (objects with `loc` and `msg`) for 422 responses. `labels`
// maps a request field name to its translated label, so the message can say
// which field failed: "Password: String should have at least 8 characters".
export function errorDetail(
  text: string,
  fallback: string,
  labels: Record<string, string> = {},
): string {
  try {
    const detail = JSON.parse(text).detail;
    if (typeof detail === "string" && detail) return detail;
    if (Array.isArray(detail)) {
      const msgs = detail
        .map((d) => {
          if (typeof d === "string") return d;
          if (typeof d?.msg !== "string" || !d.msg) return "";
          const field = Array.isArray(d.loc) ? d.loc[d.loc.length - 1] : undefined;
          const label = typeof field === "string" ? (labels[field] ?? field) : "";
          return label ? `${label}: ${d.msg}` : d.msg;
        })
        .filter(Boolean);
      if (msgs.length) return msgs.join("\n");
    }
  } catch {}
  return fallback;
}
