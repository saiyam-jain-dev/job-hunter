/**
 * frontend/lib/api.js
 *
 * Auth-aware fetch wrapper for the JobHunter frontend.
 *
 * FastAPI sets HttpOnly access_token and refresh_token cookies on login/signup
 * and rotates them on POST /api/auth/refresh. Next.js rewrites /api/* to FastAPI.
 */

const BASE_URL =
  typeof process !== "undefined" && process.env.NEXT_PUBLIC_API_BASE
    ? process.env.NEXT_PUBLIC_API_BASE.replace(/\/$/, "")
    : "/api";

const REFRESH_PATH = "/auth/refresh";

let refreshPromise = null;

function buildUrl(input) {
  const raw = String(input);
  if (raw.startsWith("http://") || raw.startsWith("https://")) return raw;
  if (raw.startsWith("/api/") || raw === "/api") {
    return BASE_URL === "/api" ? raw : `${BASE_URL}${raw.slice(4)}`;
  }
  return `${BASE_URL}${raw.startsWith("/") ? raw : `/${raw}`}`;
}

// Auth is cookie-based only: both tokens are HttpOnly, so JS can never read
// them, and /api/auth/refresh returns {user} (new cookies), not a token body.
// The retry-after-refresh below works because the credentialed fetch picks
// up the rotated cookies automatically.
export async function performRefresh() {
  if (refreshPromise) return refreshPromise;
  refreshPromise = (async () => {
    const res = await fetch(buildUrl(REFRESH_PATH), {
      method: "POST",
      credentials: "include",
      headers: { "Content-Type": "application/json" },
    });
    if (!res.ok) throw new Error("Session expired");
    return true;
  })().finally(() => {
    refreshPromise = null;
  });
  return refreshPromise;
}

const PROTECTED_PREFIXES = ["/applications", "/saved", "/alerts", "/resume"];

async function handleResponse(res) {
  const text = await res.text();
  let data = null;
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = text;
    }
  }
  if (!res.ok) {
    const detail = data?.detail;
    const msg =
      typeof detail === "string"
        ? detail
        : Array.isArray(detail)
          ? detail[0]?.msg
          : data?.message;
    const error = new Error(msg || `Request failed (${res.status})`);
    error.status = res.status;
    error.data = data;
    throw error;
  }
  return data;
}

/**
 * Core fetch wrapper. Sends HttpOnly cookies, retries once on 401 after
 * refreshing the session, and clears client auth state if refresh fails.
 */
export async function apiRequest(input, init = {}) {
  const url = buildUrl(input);
  const headers = { ...init.headers };

  if (
    !(init.body instanceof FormData) &&
    !(init.body instanceof URLSearchParams) &&
    !headers["Content-Type"]
  ) {
    headers["Content-Type"] = "application/json";
  }

  let res = await fetch(url, { ...init, credentials: "include", headers });

  const isAuthRoute = url.includes("/auth/");
  if (res.status === 401 && !isAuthRoute) {
    try {
      await performRefresh();
      res = await fetch(url, { ...init, credentials: "include", headers });
    } catch (err) {
      // Only bounce to /login from pages that actually require auth;
      // elsewhere surface the error inline so typed input/state survives
      // (ProtectedRoute owns the redirect for protected pages).
      if (
        typeof window !== "undefined" &&
        PROTECTED_PREFIXES.some((prefix) => window.location.pathname.startsWith(prefix))
      ) {
        try {
          localStorage.removeItem("jh_auth");
        } catch {
          /* noop */
        }
        window.location.href = "/login";
      }
      throw err;
    }
  }

  return res;
}

export async function json(input, init = {}) {
  const res = await apiRequest(input, init);
  return handleResponse(res);
}

export const api = json;

export function jsonRequest(method, body, signal) {
  return {
    method,
    body: JSON.stringify(body),
    headers: { "Content-Type": "application/json" },
    signal,
  };
}

export async function multipart(path, body, init = {}) {
  const res = await apiRequest(path, {
    ...init,
    method: "POST",
    body,
  });
  return handleResponse(res);
}

export async function get(path, init = {}) {
  return json(path, { ...init, method: "GET" });
}
export async function post(path, body, init = {}) {
  const isForm = body instanceof FormData || body instanceof URLSearchParams;
  return json(path, {
    ...init,
    method: "POST",
    body: isForm ? body : JSON.stringify(body),
  });
}
export async function patch(path, body, init = {}) {
  return json(path, { ...init, method: "PATCH", body: JSON.stringify(body) });
}
export async function del(path, init = {}) {
  return json(path, { ...init, method: "DELETE" });
}

export { BASE_URL };
