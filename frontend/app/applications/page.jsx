"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { del, json, post } from "../../lib/api";
import { APPLICATION_STATUSES, formatDate, platformName } from "../../lib/format";
import ProtectedRoute from "../../components/ProtectedRoute";

const STATUS_KEYS = Object.keys(APPLICATION_STATUSES);

function statusStyle(status) {
  switch (status) {
    case "applied":
      return "bg-indigo-50 text-indigo-700 border-indigo-200";
    case "interview":
      return "bg-amber-50 text-amber-700 border-amber-200";
    case "offer":
      return "bg-emerald-50 text-emerald-700 border-emerald-200";
    case "rejected":
      return "bg-rose-50 text-rose-700 border-rose-200";
    case "withdrawn":
      return "bg-slate-100 text-slate-600 border-slate-200";
    default:
      return "bg-slate-100 text-slate-700 border-slate-200";
  }
}

function ApplicationsContent() {
  const [applications, setApplications] = useState([]);
  const [filterStatus, setFilterStatus] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  // Per-row busy set: a single busyId let row B clobber row A's state (and
  // A's finally clear B's), so concurrent row actions interfered.
  const [busyIds, setBusyIds] = useState(() => new Set());
  const [showAll, setShowAll] = useState(false);

  useEffect(() => {
    let active = true;
    setLoading(true);
    json("/api/applications")
      .then((data) => {
        if (!active) return;
        setApplications(
          data.items || data.applications || (Array.isArray(data) ? data : [])
        );
        setError(null);
      })
      .catch((err) => {
        if (active) setError(err.message || "Failed to load applications");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, []);

  const setBusy = (id, busy) => {
    setBusyIds((prev) => {
      const next = new Set(prev);
      if (busy) next.add(id);
      else next.delete(id);
      return next;
    });
  };

  const updateStatus = async (app, nextStatus) => {
    setBusy(app.id, true);
    try {
      const res = await post("/api/applications", {
        job_id: app.job_id,
        status: nextStatus,
      });
      const updated = res?.item || { ...app, status: nextStatus };
      setApplications((list) =>
        list.map((item) => (item.id === app.id ? { ...item, ...updated } : item))
      );
      setError(null);
    } catch (err) {
      setError(err.message || "Failed to update status");
    } finally {
      setBusy(app.id, false);
    }
  };

  const removeApp = async (app) => {
    setBusy(app.id, true);
    try {
      await del(`/api/applications/${app.id}`);
      setApplications((list) => list.filter((item) => item.id !== app.id));
      window.dispatchEvent(new CustomEvent("jh:stats-refresh"));
    } catch (err) {
      setError(err.message || "Failed to delete application");
    } finally {
      setBusy(app.id, false);
    }
  };

  const filtered = filterStatus
    ? applications.filter((a) => a.status === filterStatus)
    : applications;

  const visibleApplications = showAll ? filtered : filtered.slice(0, 50);

  return (
    <div className="space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl sm:text-3xl font-bold tracking-tight text-slate-900">
            Applications
          </h1>
          <p className="mt-1 text-sm text-slate-600">
            Track every application stage, notes, and outcomes.
          </p>
        </div>
        <Link
          href="/"
          className="self-start sm:self-auto rounded-xl border border-slate-200 bg-white px-4 py-2 text-sm font-semibold text-slate-700 hover:bg-slate-50 shadow-card"
        >
          Find more roles →
        </Link>
      </div>

      {/* Filter pills */}
      <div className="flex flex-wrap gap-1.5">
        <button
          type="button"
          onClick={() => {
            setFilterStatus("");
            setShowAll(false);
          }}
          className={`rounded-lg px-3 py-1.5 text-xs font-semibold transition-colors ${
            filterStatus === ""
              ? "bg-slate-900 text-white"
              : "bg-white border border-slate-200 text-slate-600 hover:bg-slate-50"
          }`}
        >
          All ({applications.length})
        </button>
        {STATUS_KEYS.map((key) => {
          const count = applications.filter((a) => a.status === key).length;
          return (
            <button
              key={key}
              type="button"
              onClick={() => {
                setFilterStatus(key);
                setShowAll(false);
              }}
              className={`rounded-lg px-3 py-1.5 text-xs font-semibold transition-colors ${
                filterStatus === key
                  ? "bg-slate-900 text-white"
                  : "bg-white border border-slate-200 text-slate-600 hover:bg-slate-50"
              }`}
            >
              {APPLICATION_STATUSES[key]} ({count})
            </button>
          );
        })}
      </div>

      {error && (
        <div role="alert" className="rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-700">
          {error}
        </div>
      )}

      {loading ? (
        <div className="h-56 rounded-2xl border border-slate-200 bg-white animate-pulse" />
      ) : filtered.length === 0 ? (
        <div className="rounded-2xl border border-dashed border-slate-300 bg-white p-12 text-center">
          <p className="text-base font-semibold text-slate-900">
            {applications.length === 0
              ? "No applications tracked yet"
              : "No applications in this stage"}
          </p>
          <p className="mt-1 text-sm text-slate-500">
            Open any job and click Mark applied to track your pipeline here.
          </p>
        </div>
      ) : (
        <>
        <div className="space-y-3">
          {visibleApplications.map((app) => (
            <div
              key={app.id}
              className="rounded-2xl border border-slate-200/90 bg-white p-4 sm:p-5 shadow-card flex flex-col md:flex-row md:items-center justify-between gap-4"
            >
              <div className="min-w-0 space-y-1">
                <div className="flex flex-wrap items-center gap-2">
                  <Link
                    href={`/job/${encodeURIComponent(app.job_id)}`}
                    className="text-base font-semibold text-slate-900 hover:text-indigo-600 transition-colors"
                  >
                    {app.title || app.job_id}
                  </Link>
                  <span
                    className={`rounded-md border px-2 py-0.5 text-xs font-semibold ${statusStyle(
                      app.status
                    )}`}
                  >
                    {APPLICATION_STATUSES[app.status] || app.status}
                  </span>
                </div>
                <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-slate-500">
                  {app.company && <span className="font-medium text-slate-700">{app.company}</span>}
                  {app.location && <span>{app.location}</span>}
                  {app.platform && <span>{platformName(app.platform)}</span>}
                  <span>Updated {formatDate(app.updated_at) || "recently"}</span>
                </div>
                {app.notes && (
                  <p className="text-xs text-slate-600 pt-1">{app.notes}</p>
                )}
              </div>

              <div className="flex flex-wrap items-center gap-2 shrink-0">
                <select
                  aria-label="Update application status"
                  value={app.status}
                  disabled={busyIds.has(app.id)}
                  onChange={(e) => updateStatus(app, e.target.value)}
                  className="rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 focus:outline-none focus:ring-2 focus:ring-indigo-500"
                >
                  {STATUS_KEYS.map((key) => (
                    <option key={key} value={key}>
                      {APPLICATION_STATUSES[key]}
                    </option>
                  ))}
                </select>
                <Link
                  href={`/job/${encodeURIComponent(app.job_id)}`}
                  className="rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50"
                >
                  Details
                </Link>
                <button
                  type="button"
                  disabled={busyIds.has(app.id)}
                  onClick={() => removeApp(app)}
                  className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-1.5 text-xs font-semibold text-rose-700 hover:bg-rose-100 disabled:opacity-50"
                >
                  Remove
                </button>
              </div>
            </div>
          ))}
        </div>

        {!showAll && filtered.length > 50 && (
          <div className="flex items-center justify-center pt-1">
            <button
              type="button"
              onClick={() => setShowAll(true)}
              className="rounded-lg border border-slate-200 bg-white px-3.5 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-50 shadow-card"
            >
              Show more ({filtered.length - 50} more)
            </button>
          </div>
        )}
        </>
      )}
    </div>
  );
}

export default function ApplicationsPage() {
  return (
    <ProtectedRoute>
      <ApplicationsContent />
    </ProtectedRoute>
  );
}
