"use client";

import { useEffect, useState } from "react";
import { del, json, post } from "../../lib/api";
import { PLATFORMS, formatDateTime, platformName } from "../../lib/format";
import ProtectedRoute from "../../components/ProtectedRoute";

function AlertsContent() {
  const [searches, setSearches] = useState([]);
  const [notifications, setNotifications] = useState([]);
  const [unread, setUnread] = useState(0);
  const [form, setForm] = useState({
    name: "",
    query: "",
    platform: "",
    work_mode: "",
    has_hr: false,
  });
  // Fall back to the shared platform names (as the static UI does); replace
  // with the sources that actually have jobs once /api/stats responds.
  const [platforms, setPlatforms] = useState(() =>
    Object.entries(PLATFORMS)
      .sort((a, b) => a[1].localeCompare(b[1]))
      .map(([platform, label]) => ({ platform, label }))
  );
  const [loading, setLoading] = useState(true);
  const [creating, setCreating] = useState(false);
  const [error, setError] = useState(null);
  const [formError, setFormError] = useState("");

  const loadAll = () => {
    setLoading(true);
    Promise.all([
      json("/api/saved-searches"),
      json("/api/notifications"),
    ])
      .then(([searchesRes, notifRes]) => {
        setSearches(searchesRes.items || []);
        setNotifications(notifRes.items || []);
        setUnread(notifRes.unread || 0);
        setError(null);
      })
      .catch((err) => {
        setError(err.message || "Failed to load alerts");
      })
      .finally(() => setLoading(false));
  };

  useEffect(() => {
    loadAll();
  }, []);

  useEffect(() => {
    let active = true;
    json("/api/stats")
      .then((data) => {
        if (!active) return;
        const list = data?.platforms;
        if (!Array.isArray(list) || list.length === 0) return;
        const options = list
          .map((p) =>
            typeof p === "string"
              ? { platform: p, label: platformName(p) }
              : { platform: p.platform, label: platformName(p.platform) }
          )
          .filter((o) => o.platform);
        if (options.length) setPlatforms(options);
      })
      .catch(() => {});
    return () => {
      active = false;
    };
  }, []);

  const createSearch = async (e) => {
    e.preventDefault();
    setError(null);
    setFormError("");
    // Mirror the server rule (query/platform/work_mode cannot all be empty)
    // inline instead of surfacing its 400. No single criterion is marked
    // required, since any one of the three is enough on its own.
    if (!form.query.trim() && !form.platform && !form.work_mode) {
      setFormError(
        "Add at least one criterion — keywords, a source platform, or a work mode — to save a search."
      );
      return;
    }
    setCreating(true);
    try {
      const res = await post("/api/saved-searches", {
        ...form,
        platform: form.platform || "",
      });
      if (res?.item) setSearches((prev) => [res.item, ...prev]);
      setForm({ name: "", query: "", platform: "", work_mode: "", has_hr: false });
    } catch (err) {
      setError(err.message || "Failed to save search");
    } finally {
      setCreating(false);
    }
  };

  const deleteSearch = async (id) => {
    try {
      await del(`/api/saved-searches/${id}`);
      setSearches((prev) => prev.filter((s) => s.id !== id));
    } catch (err) {
      setError(err.message || "Failed to delete saved search");
    }
  };

  const markAllRead = async () => {
    try {
      await post("/api/notifications/read", {});
      const now = new Date().toISOString();
      setNotifications((prev) =>
        prev.map((n) => (n.read_at ? n : { ...n, read_at: now }))
      );
      setUnread(0);
      window.dispatchEvent(new CustomEvent("jh:stats-refresh"));
    } catch (err) {
      setError(err.message || "Failed to mark notifications read");
    }
  };

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl sm:text-3xl font-bold tracking-tight text-slate-900">
          Saved searches &amp; alerts
        </h1>
        <p className="mt-1 text-sm text-slate-600">
          Get notified automatically when matching roles are synced.
        </p>
      </div>

      {error && (
        <div role="alert" className="rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-700">
          {error}
        </div>
      )}

      <div className="grid gap-6 lg:grid-cols-2 items-start">
        {/* Saved Searches */}
        <section className="rounded-2xl border border-slate-200/90 bg-white p-5 sm:p-6 shadow-card space-y-5">
          <h2 className="text-base font-bold text-slate-900">Create alert</h2>

          <form onSubmit={createSearch} className="space-y-3">
            <div className="grid gap-3 sm:grid-cols-2">
              <div>
                <label htmlFor="alert-name" className="sr-only">
                  Label
                </label>
                <input
                  id="alert-name"
                  name="name"
                  type="text"
                  value={form.name}
                  onChange={(e) => setForm({ ...form, name: e.target.value })}
                  placeholder="Label (e.g. Remote Python)"
                  className="w-full rounded-xl border border-slate-200 bg-slate-50/70 px-3.5 py-2 text-sm focus:bg-white focus:outline-none focus:ring-2 focus:ring-indigo-500"
                />
              </div>
              <div>
                <label htmlFor="alert-query" className="sr-only">
                  Keywords
                </label>
                <input
                  id="alert-query"
                  name="query"
                  type="text"
                  aria-describedby={formError ? "alert-form-error" : undefined}
                  value={form.query}
                  onChange={(e) => setForm({ ...form, query: e.target.value })}
                  placeholder="Keywords (e.g. Python, AI)"
                  className="w-full rounded-xl border border-slate-200 bg-slate-50/70 px-3.5 py-2 text-sm focus:bg-white focus:outline-none focus:ring-2 focus:ring-indigo-500"
                />
              </div>
            </div>

            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="flex flex-wrap items-center gap-3">
                <div>
                  <label htmlFor="alert-platform" className="sr-only">
                    Source platform
                  </label>
                  <select
                    id="alert-platform"
                    name="platform"
                    aria-describedby={formError ? "alert-form-error" : undefined}
                    value={form.platform}
                    onChange={(e) =>
                      setForm({ ...form, platform: e.target.value })
                    }
                    className="rounded-xl border border-slate-200 bg-white px-3 py-2 text-xs font-medium text-slate-700 focus:outline-none focus:ring-2 focus:ring-indigo-500"
                  >
                    <option value="">Any source</option>
                    {platforms.map((p) => (
                      <option key={p.platform} value={p.platform}>
                        {p.label || platformName(p.platform)}
                      </option>
                    ))}
                  </select>
                </div>
                <div>
                  <label htmlFor="alert-work-mode" className="sr-only">
                    Work mode
                  </label>
                  <select
                    id="alert-work-mode"
                    name="work_mode"
                    aria-describedby={formError ? "alert-form-error" : undefined}
                    value={form.work_mode}
                    onChange={(e) => setForm({ ...form, work_mode: e.target.value })}
                    className="rounded-xl border border-slate-200 bg-white px-3 py-2 text-xs font-medium text-slate-700 focus:outline-none focus:ring-2 focus:ring-indigo-500"
                  >
                    <option value="">Any work mode</option>
                    <option value="Remote">Remote</option>
                    <option value="Hybrid">Hybrid</option>
                    <option value="On-site">On-site</option>
                  </select>
                </div>
                <label htmlFor="alert-has-hr" className="inline-flex items-center gap-2 text-xs font-medium text-slate-700 cursor-pointer">
                  <input
                    id="alert-has-hr"
                    name="has_hr"
                    type="checkbox"
                    checked={form.has_hr}
                    onChange={(e) => setForm({ ...form, has_hr: e.target.checked })}
                    className="rounded border-slate-300 text-indigo-600 focus:ring-indigo-500"
                  />
                  <span>HR email only</span>
                </label>
              </div>

              <button
                type="submit"
                disabled={creating}
                className="rounded-xl bg-indigo-600 px-4 py-2 text-xs font-semibold text-white hover:bg-indigo-700 disabled:opacity-50"
              >
                {creating ? "Saving…" : "+ Save search"}
              </button>
            </div>

            {formError && (
              <p id="alert-form-error" role="alert" className="text-xs font-medium text-rose-600">
                {formError}
              </p>
            )}
          </form>

          <div className="border-t border-slate-100 pt-4 space-y-2.5">
            <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
              Active searches ({searches.length})
            </h3>
            {loading ? (
              <div className="h-24 rounded-xl bg-slate-100 animate-pulse" />
            ) : searches.length === 0 ? (
              <p className="text-sm text-slate-500">No saved searches yet.</p>
            ) : (
              searches.map((s) => (
                <div
                  key={s.id}
                  className="flex items-center justify-between gap-3 rounded-xl border border-slate-200 bg-slate-50/70 px-3.5 py-2.5"
                >
                  <div className="min-w-0">
                    <div className="text-sm font-semibold text-slate-800 truncate">
                      {s.name || s.query || "Saved search"}
                    </div>
                    <div className="text-xs text-slate-500 flex flex-wrap gap-2">
                      {s.query && <span>Query: {s.query}</span>}
                      {s.platform && <span>• {platformName(s.platform)}</span>}
                      {s.work_mode && <span>• {s.work_mode}</span>}
                      {s.has_hr ? <span>• HR email</span> : null}
                    </div>
                  </div>
                  <button
                    type="button"
                    onClick={() => deleteSearch(s.id)}
                    className="shrink-0 rounded-lg border border-slate-200 bg-white px-2.5 py-1 text-xs font-medium text-rose-600 hover:bg-rose-50"
                  >
                    Delete
                  </button>
                </div>
              ))
            )}
          </div>
        </section>

        {/* Notifications */}
        <section className="rounded-2xl border border-slate-200/90 bg-white p-5 sm:p-6 shadow-card space-y-4">
          <div className="flex items-center justify-between gap-3">
            <div>
              <h2 className="text-base font-bold text-slate-900">Notifications</h2>
              <p className="text-xs text-slate-500">
                {unread} unread {unread === 1 ? "alert" : "alerts"}
              </p>
            </div>
            {unread > 0 && (
              <button
                type="button"
                onClick={markAllRead}
                className="rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-semibold text-indigo-600 hover:bg-indigo-50"
              >
                Mark all read
              </button>
            )}
          </div>

          {loading ? (
            <div className="h-32 rounded-xl bg-slate-100 animate-pulse" />
          ) : notifications.length === 0 ? (
            <div className="rounded-xl border border-dashed border-slate-200 p-8 text-center">
              <p className="text-sm font-medium text-slate-700">No notifications yet</p>
              <p className="text-xs text-slate-500 mt-1">
                New matches from your saved searches will appear here.
              </p>
            </div>
          ) : (
            <div className="space-y-2.5">
              {notifications.map((n) => (
                <div
                  key={n.id}
                  className={`rounded-xl border px-4 py-3 ${
                    n.read_at
                      ? "border-slate-200 bg-white"
                      : "border-indigo-200 bg-indigo-50/50"
                  }`}
                >
                  <div className="flex items-start justify-between gap-2">
                    <div className="text-sm font-semibold text-slate-900">{n.title}</div>
                    {!n.read_at && (
                      <span className="shrink-0 h-2 w-2 mt-1.5 rounded-full bg-indigo-600" />
                    )}
                  </div>
                  {n.body && <p className="text-xs text-slate-600 mt-1">{n.body}</p>}
                  <div className="text-[11px] text-slate-400 mt-1.5">
                    {formatDateTime(n.created_at)}
                  </div>
                </div>
              ))}
            </div>
          )}
        </section>
      </div>
    </div>
  );
}

export default function AlertsPage() {
  return (
    <ProtectedRoute>
      <AlertsContent />
    </ProtectedRoute>
  );
}
