const base = "";

type UnauthorizedHandler = (() => void) | null;
let onUnauthorized: UnauthorizedHandler = null;

/* Called when the server rejects a request because the session is missing or
   expired, so the app can show the login page again. */
export function setUnauthorizedHandler(handler: UnauthorizedHandler) {
  onUnauthorized = handler;
}

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  const r = await fetch(base + path, {
    credentials: "same-origin",
    headers: { "Content-Type": "application/json" },
    ...init,
  });
  if (r.status === 401 && onUnauthorized && !path.startsWith("/api/auth/")) {
    onUnauthorized();
  }
  if (!r.ok) {
    let msg = r.statusText;
    try {
      const j = await r.json();
      msg = j.detail || j.error || JSON.stringify(j);
    } catch {}
    throw new Error(msg);
  }
  return r.json();
}

export const api = {
  get: <T>(path: string) => req<T>(path),
  /* Body is a second generic so callers can pass a generated request type
     (see api-types.ts) and have the object literal checked against it. */
  post: <T, Body = unknown>(path: string, body?: Body) =>
    req<T>(path, { method: "POST", body: JSON.stringify(body ?? {}) }),
  put: <T, Body = unknown>(path: string, body?: Body) =>
    req<T>(path, { method: "PUT", body: JSON.stringify(body ?? {}) }),
  del: <T>(path: string) => req<T>(path, { method: "DELETE" }),
};

export const fmt = (n: number | null | undefined, digits = 2) =>
  n === null || n === undefined || Number.isNaN(n)
    ? "—"
    : n.toLocaleString(undefined, { minimumFractionDigits: digits, maximumFractionDigits: digits });

export const pct = (n: number | null | undefined, digits = 2) =>
  n === null || n === undefined ? "—" : `${n.toFixed(digits)}%`;

/* Items per minute for a count that built up over elapsed seconds. */
export const perMin = (n: number | null | undefined, elapsed: number | null | undefined) =>
  elapsed === null || elapsed === undefined || elapsed <= 0
    ? "—"
    : fmt((n ?? 0) / (elapsed / 60), 2);

/* Elapsed time for long-running work: seconds, then minutes, then hours. */
export const dur = (n: number | null | undefined) => {
  if (n === null || n === undefined || Number.isNaN(n)) return "—";
  const s = Math.max(0, Math.round(n));
  if (s < 60) return `${s} s`;
  if (s < 3600) return `${Math.floor(s / 60)} min ${s % 60} s`;
  return `${Math.floor(s / 3600)} h ${Math.floor((s % 3600) / 60)} min`;
};
