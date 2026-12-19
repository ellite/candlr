// Same DEMO_MODE variable the backend reads (which is what enforces it); the
// accepted spellings match pydantic's booleans. process.env for the same reason
// as in api.ts.
export const isDemoMode = (): boolean =>
  ["1", "true", "t", "yes", "y", "on"].includes((process.env.DEMO_MODE ?? "").toLowerCase());
