/**
 * frontend/lib/auth.js
 *
 * Client-side auth bookkeeping.
 *
 * access_token and refresh_token are HttpOnly cookies set by the FastAPI
 * backend, so they are never stored in localStorage or non-HttpOnly cookies.
 * Only non-sensitive UI state (authenticated flag + public user profile) is
 * cached in localStorage for synchronous rendering.
 */

const LS_KEY = "jh_auth";

export function isAuthenticated() {
  if (typeof window === "undefined") return false;
  try {
    return (
      (JSON.parse(localStorage.getItem(LS_KEY) || "null") || {}).authenticated ===
      true
    );
  } catch {
    return false;
  }
}

export function getAuth() {
  if (typeof window === "undefined") return null;
  try {
    return JSON.parse(localStorage.getItem(LS_KEY) || "null");
  } catch {
    return null;
  }
}

export function setAuth({ user, authenticated = true } = {}) {
  if (typeof window === "undefined") return;
  const payload = {
    authenticated,
    user: user || null,
    loggedInAt: Date.now(),
  };
  try {
    localStorage.setItem(LS_KEY, JSON.stringify(payload));
  } catch {
    /* noop */
  }
  window.dispatchEvent(
    new CustomEvent("jh:auth-change", { detail: { authenticated, user } })
  );
}

export function clearAuth() {
  if (typeof window === "undefined") return;
  try {
    localStorage.removeItem(LS_KEY);
  } catch {
    /* noop */
  }
  window.dispatchEvent(
    new CustomEvent("jh:auth-change", { detail: { authenticated: false, user: null } })
  );
}
