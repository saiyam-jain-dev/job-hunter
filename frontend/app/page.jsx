"use client";

import { Suspense, useCallback, useEffect, useRef, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { json, post } from "../lib/api";
import { formatDateTime, numberFormat, platformName } from "../lib/format";
import JobCard from "../components/JobCard";

const PAGE_SIZE = 12;
const WORK_MODES = ["All", "Remote", "Hybrid", "On-site"];

const ROLE_OPTIONS = [
  { value: "", label: "All roles" },
  { value: "ai_ml", label: "AI / ML Engineer" },
  { value: "backend", label: "Backend" },
  { value: "frontend", label: "Frontend" },
  { value: "fullstack", label: "Fullstack / SDE" },
  { value: "mobile", label: "Mobile (Android / iOS)" },
  { value: "devops", label: "DevOps / Cloud / SRE" },
  { value: "data", label: "Data Engineering / Analytics" },
  { value: "security", label: "Security" },
  { value: "product", label: "Product Management" },
  { value: "design", label: "Design / UX" },
  { value: "qa", label: "QA / SDET" },
];

const EXPERIENCE_OPTIONS = [
  { value: "", label: "All experience" },
  { value: "internship", label: "Internship" },
  { value: "entry", label: "Entry / Junior (0–2 yrs)" },
  { value: "mid", label: "Mid-level (2–5 yrs)" },
  { value: "senior", label: "Senior (5+ yrs)" },
  { value: "lead", label: "Lead / Manager (8+ yrs)" },
];

const PLACE_PRESETS = ["India", "USA", "UK", "Germany", "Canada", "Europe", "Remote"];

function JobsPageContent() {
  const router = useRouter();
  const searchParams = useSearchParams();

  const [jobs, setJobs] = useState([]);
  const [total, setTotal] = useState(0);
  const [hasResume, setHasResume] = useState(false);
  const [stats, setStats] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);

  const [queryInput, setQueryInput] = useState(searchParams.get("q") || "");
  const [locationInput, setLocationInput] = useState(searchParams.get("location") || "");
  const [smartMode, setSmartMode] = useState(false);
  const [smartPlan, setSmartPlan] = useState(null);
  // Ref mirror of the plan so fetchJobs can reuse it (server re-expands the
  // query with an LLM call per page unless plan.query matches) without the
  // plan object identity retriggering the fetch effect.
  const smartPlanRef = useRef(null);
  const [syncing, setSyncing] = useState(false);

  const q = searchParams.get("q") || "";
  const platform = searchParams.get("platform") || "";
  const workMode = searchParams.get("work_mode") || "";
  const role = searchParams.get("role") || "";
  const location = searchParams.get("location") || "";
  const experience = searchParams.get("experience") || "";
  const hasHr = searchParams.get("has_hr") === "true";
  const sort = searchParams.get("sort") || "newest";
  const currentPage = Math.max(1, Number(searchParams.get("page")) || 1);

  useEffect(() => {
    setQueryInput(q);
  }, [q]);

  useEffect(() => {
    setLocationInput(location);
  }, [location]);

  const loadStats = useCallback(() => {
    json("/api/stats")
      .then((data) => setStats(data))
      .catch(() => {});
  }, []);

  useEffect(() => {
    loadStats();
  }, [loadStats]);

  const fetchJobs = useCallback(() => {
    let active = true;
    setLoading(true);
    setError(null);

    if (smartMode && q.trim()) {
      post("/api/jobs/smart-search", {
        query: q.trim(),
        platform,
        work_mode: workMode,
        role,
        location,
        experience,
        has_hr: hasHr,
        sort,
        limit: PAGE_SIZE,
        offset: (currentPage - 1) * PAGE_SIZE,
        ...(smartPlanRef.current?.query === q.trim() ? { plan: smartPlanRef.current } : {}),
      })
        .then((data) => {
          if (!active) return;
          setJobs(data.items || []);
          setTotal(data.total ?? 0);
          setHasResume(Boolean(data.has_resume));
          smartPlanRef.current = data.plan || null;
          setSmartPlan(data.plan || null);
        })
        .catch((err) => {
          if (active) setError(err.message || "Smart search failed");
        })
        .finally(() => {
          if (active) setLoading(false);
        });
      return () => {
        active = false;
      };
    }

    smartPlanRef.current = null;
    setSmartPlan(null);
    const params = new URLSearchParams();
    if (q.trim()) params.set("q", q.trim());
    if (platform) params.set("platform", platform);
    if (workMode) params.set("work_mode", workMode);
    if (role) params.set("role", role);
    if (location.trim()) params.set("location", location.trim());
    if (experience) params.set("experience", experience);
    if (hasHr) params.set("has_hr", "true");
    if (sort) params.set("sort", sort);
    params.set("limit", String(PAGE_SIZE));
    params.set("offset", String((currentPage - 1) * PAGE_SIZE));

    json(`/api/jobs?${params}`)
      .then((data) => {
        if (!active) return;
        setJobs(data.items || []);
        setTotal(data.total ?? 0);
        setHasResume(Boolean(data.has_resume));
      })
      .catch((err) => {
        if (active) setError(err.message || "Failed to load jobs");
      })
      .finally(() => {
        if (active) setLoading(false);
      });

    return () => {
      active = false;
    };
  }, [q, platform, workMode, role, location, experience, hasHr, sort, currentPage, smartMode]);

  useEffect(() => {
    return fetchJobs();
  }, [fetchJobs]);

  const updateParams = (updates) => {
    const sp = new URLSearchParams(searchParams.toString());
    Object.entries(updates).forEach(([key, value]) => {
      if (value === null || value === undefined || value === "" || value === false) {
        sp.delete(key);
      } else {
        sp.set(key, String(value));
      }
    });
    if (!("page" in updates)) {
      sp.delete("page");
    }
    const qs = sp.toString();
    router.push(qs ? `/?${qs}` : "/");
  };

  const handleSearchSubmit = (e) => {
    e.preventDefault();
    updateParams({
      q: queryInput.trim(),
      location: locationInput.trim(),
    });
  };

  const handleSync = async () => {
    setSyncing(true);
    try {
      // mode/limit are query params on the server, not a JSON body.
      await json("/api/sync?mode=fast&limit=85", { method: "POST" });
      // Poll sync_state until the run actually finishes (a fixed 2.5s timer
      // marked it done long before 85 boards were checked).
      let sawRunning = false;
      for (let attempt = 0; attempt < 30; attempt += 1) {
        const stats = await json("/api/stats").catch(() => null);
        const state = stats?.sync_state;
        if (state?.running) sawRunning = true;
        else if (state && (sawRunning || attempt >= 2)) break;
        await new Promise((resolve) => setTimeout(resolve, 2000));
      }
      loadStats();
      fetchJobs();
      window.dispatchEvent(new CustomEvent("jh:stats-refresh"));
    } catch (err) {
      setError(err.message || "Failed to start sync");
    } finally {
      setSyncing(false);
    }
  };

  const resetFilters = () => {
    setQueryInput("");
    setLocationInput("");
    setSmartMode(false);
    smartPlanRef.current = null;
    setSmartPlan(null);
    router.push("/");
  };

  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const hasFilters = Boolean(
    q || platform || workMode || role || location || experience || hasHr || smartMode
  );
  const platforms = stats?.platforms || [];
  const syncMinutes = Math.max(1, Math.round((stats?.sync_interval_seconds || 300) / 60));

  return (
    <div className="space-y-6">
      {/* Header & Overview */}
      <div className="flex flex-col sm:flex-row sm:items-end justify-between gap-4">
        <div>
          <h1 className="text-2xl sm:text-3xl font-bold tracking-tight text-slate-900">
            Job board
          </h1>
          <p className="mt-1 text-sm text-slate-600">
            Live openings from global ATS boards, remote portals, and Indian tech platforms.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-3 self-start sm:self-auto">
          <span className="inline-flex items-center gap-1.5 text-xs font-medium text-slate-500">
            <span className="h-2 w-2 rounded-full bg-emerald-500" />
            <span>
              Auto-syncs every {syncMinutes} min
              {stats?.last_sync?.finished_at
                ? ` • Last: ${formatDateTime(stats.last_sync.finished_at)}`
                : ""}
            </span>
          </span>
          <button
            type="button"
            onClick={handleSync}
            disabled={syncing}
            className="inline-flex items-center gap-2 rounded-xl border border-slate-200 bg-white px-4 py-2 text-sm font-semibold text-slate-700 shadow-card hover:bg-slate-50 disabled:opacity-60 transition-colors"
          >
            <span className={syncing ? "animate-spin" : ""}>↻</span>
            <span>{syncing ? "Syncing feed…" : "Refresh feed"}</span>
          </button>
        </div>
      </div>

      {/* Live Stats Cards */}
      {stats && (
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-3 sm:gap-4">
          <div className="rounded-2xl border border-slate-200/90 bg-white p-4 shadow-card">
            <div className="text-xs font-medium text-slate-500">Active jobs</div>
            <div className="mt-1 text-2xl font-bold text-slate-900 tabular-nums">
              {numberFormat.format(stats.total_jobs || 0)}
            </div>
          </div>
          <div className="rounded-2xl border border-slate-200/90 bg-white p-4 shadow-card">
            <div className="text-xs font-medium text-slate-500">Synced boards</div>
            <div className="mt-1 text-2xl font-bold text-slate-900 tabular-nums">
              {numberFormat.format(stats.synced_sources || 0)}
            </div>
          </div>
          <div className="rounded-2xl border border-slate-200/90 bg-white p-4 shadow-card">
            <div className="text-xs font-medium text-slate-500">With HR email</div>
            <div className="mt-1 text-2xl font-bold text-indigo-600 tabular-nums">
              {numberFormat.format(stats.jobs_with_hr_email || 0)}
            </div>
          </div>
          <div className="rounded-2xl border border-slate-200/90 bg-white p-4 shadow-card">
            <div className="text-xs font-medium text-slate-500">Saved by you</div>
            <div className="mt-1 text-2xl font-bold text-emerald-600 tabular-nums">
              {numberFormat.format(stats.saved_jobs || 0)}
            </div>
          </div>
        </div>
      )}

      {/* Search & Accurate Filters */}
      <div className="rounded-2xl border border-slate-200/90 bg-white p-4 sm:p-5 shadow-card space-y-4">
        <form onSubmit={handleSearchSubmit} className="grid gap-2.5 sm:grid-cols-12">
          <div className="sm:col-span-5">
            <input
              type="search"
              aria-label="Search keywords"
              value={queryInput}
              onChange={(e) => setQueryInput(e.target.value)}
              placeholder="Keywords, company, or skill (e.g. Python, React)…"
              className="w-full rounded-xl border border-slate-200 bg-slate-50/70 px-3.5 py-2.5 text-sm text-slate-900 focus:bg-white focus:outline-none focus:ring-2 focus:ring-indigo-500 focus:border-indigo-500 transition-all"
            />
          </div>

          <div className="sm:col-span-4">
            <input
              type="search"
              aria-label="Place or location"
              list="place-presets"
              value={locationInput}
              onChange={(e) => setLocationInput(e.target.value)}
              placeholder="Place (e.g. India, Bengaluru, San Francisco, UK)…"
              className="w-full rounded-xl border border-slate-200 bg-slate-50/70 px-3.5 py-2.5 text-sm text-slate-900 focus:bg-white focus:outline-none focus:ring-2 focus:ring-indigo-500 focus:border-indigo-500 transition-all"
            />
            <datalist id="place-presets">
              {PLACE_PRESETS.map((p) => (
                <option key={p} value={p} />
              ))}
            </datalist>
          </div>

          <div className="sm:col-span-3 flex items-center gap-2">
            <button
              type="button"
              onClick={() => setSmartMode((v) => !v)}
              aria-pressed={smartMode}
              className={`rounded-xl border px-3 py-2.5 text-xs sm:text-sm font-medium transition-colors whitespace-nowrap ${
                smartMode
                  ? "border-indigo-300 bg-indigo-50 text-indigo-700"
                  : "border-slate-200 bg-white text-slate-700 hover:bg-slate-50"
              }`}
              title="Expand search terms with AI"
            >
              ✦ Smart
            </button>
            <button
              type="submit"
              className="flex-1 rounded-xl bg-indigo-600 px-4 py-2.5 text-sm font-semibold text-white hover:bg-indigo-700 shadow-sm transition-colors"
            >
              Search
            </button>
          </div>
        </form>

        {smartPlan && (
          <div className="rounded-xl border border-indigo-100 bg-indigo-50/70 px-3.5 py-2.5 text-xs text-indigo-900 flex flex-wrap items-center gap-2">
            <span className="font-semibold">AI expanded query:</span>
            <span>{smartPlan.intent_summary || smartPlan.keywords?.join(", ")}</span>
            {smartPlan.keywords?.map((kw) => (
              <span
                key={kw}
                className="rounded-md bg-white border border-indigo-200 px-2 py-0.5 text-[11px] font-medium text-indigo-700"
              >
                {kw}
              </span>
            ))}
          </div>
        )}

        <div className="flex flex-col gap-3 pt-1">
          <div className="flex flex-wrap items-center justify-between gap-2">
            {/* Work mode pills */}
            <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="Work mode">
              {WORK_MODES.map((mode) => {
                const value = mode === "All" ? "" : mode;
                const active = workMode === value;
                return (
                  <button
                    key={mode}
                    type="button"
                    onClick={() => updateParams({ work_mode: value })}
                    className={`rounded-lg px-3 py-1.5 text-xs font-semibold transition-colors ${
                      active
                        ? "bg-slate-900 text-white"
                        : "bg-slate-100 text-slate-600 hover:bg-slate-200/70 hover:text-slate-900"
                    }`}
                  >
                    {mode}
                  </button>
                );
              })}
            </div>

            {/* Quick Place Pills */}
            <div className="flex flex-wrap items-center gap-1.5">
              {["India", "USA", "UK", "Europe"].map((place) => {
                const active = location.toLowerCase() === place.toLowerCase();
                return (
                  <button
                    key={place}
                    type="button"
                    onClick={() =>
                      updateParams({ location: active ? "" : place })
                    }
                    className={`rounded-lg border px-2.5 py-1 text-xs font-medium transition-colors ${
                      active
                        ? "border-indigo-300 bg-indigo-50 text-indigo-700"
                        : "border-slate-200 bg-white text-slate-600 hover:bg-slate-50"
                    }`}
                  >
                    {place}
                  </button>
                );
              })}
            </div>
          </div>

          {/* Role, Experience, Platform, HR, Sort */}
          <div className="flex flex-wrap items-center gap-2.5 min-w-0">
            <select
              aria-label="Filter by role"
              value={role}
              onChange={(e) => updateParams({ role: e.target.value })}
              className="max-w-full rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 focus:outline-none focus:ring-2 focus:ring-indigo-500"
            >
              {ROLE_OPTIONS.map((opt) => (
                <option key={opt.value || "all"} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </select>

            <select
              aria-label="Filter by experience"
              value={experience}
              onChange={(e) => updateParams({ experience: e.target.value })}
              className="max-w-full rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 focus:outline-none focus:ring-2 focus:ring-indigo-500"
            >
              {EXPERIENCE_OPTIONS.map((opt) => (
                <option key={opt.value || "all"} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </select>

            <select
              aria-label="Filter by source platform"
              value={platform}
              onChange={(e) => updateParams({ platform: e.target.value })}
              className="max-w-full rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 focus:outline-none focus:ring-2 focus:ring-indigo-500"
            >
              <option value="">All platforms ({platforms.length})</option>
              {platforms.map((p) => (
                <option key={p.platform} value={p.platform}>
                  {platformName(p.platform)} ({numberFormat.format(p.jobs)})
                </option>
              ))}
            </select>

            <label className="inline-flex items-center gap-2 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 cursor-pointer hover:bg-slate-50">
              <input
                type="checkbox"
                checked={hasHr}
                onChange={(e) => updateParams({ has_hr: e.target.checked })}
                className="rounded border-slate-300 text-indigo-600 focus:ring-indigo-500"
              />
              <span>HR email only</span>
            </label>

            <select
              aria-label="Sort jobs"
              value={sort}
              onChange={(e) => updateParams({ sort: e.target.value })}
              className="max-w-full rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 focus:outline-none focus:ring-2 focus:ring-indigo-500"
            >
              <option value="newest">Newest first</option>
              <option value="oldest">Oldest first</option>
              <option value="match" disabled={!hasResume}>
                {hasResume ? "Best resume match" : "Best match (upload resume)"}
              </option>
            </select>

            {hasFilters && (
              <button
                type="button"
                onClick={resetFilters}
                className="text-xs font-semibold text-indigo-600 hover:text-indigo-700 px-2 py-1"
              >
                Clear filters
              </button>
            )}
          </div>
        </div>
      </div>

      {/* Results Header */}
      <div className="flex items-center justify-between text-xs font-medium text-slate-500 px-1">
        <span>
          {loading
            ? "Loading jobs…"
            : `${numberFormat.format(total)} matching ${total === 1 ? "job" : "jobs"}`}
        </span>
        <span>
          Page {currentPage} of {totalPages}
        </span>
      </div>

      {error && (
        <div className="rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-700">
          {error}
        </div>
      )}

      {/* Job Grid */}
      {loading ? (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4 min-w-0">
          {Array.from({ length: 6 }).map((_, i) => (
            <div
              key={i}
              className="h-52 rounded-2xl border border-slate-200 bg-white p-5 animate-pulse"
            >
              <div className="flex gap-3">
                <div className="w-11 h-11 rounded-xl bg-slate-200" />
                <div className="flex-1 space-y-2">
                  <div className="h-4 w-3/4 rounded bg-slate-200" />
                  <div className="h-3 w-1/2 rounded bg-slate-100" />
                </div>
              </div>
              <div className="mt-6 space-y-2">
                <div className="h-3 w-full rounded bg-slate-100" />
                <div className="h-3 w-5/6 rounded bg-slate-100" />
              </div>
            </div>
          ))}
        </div>
      ) : jobs.length === 0 ? (
        <div className="rounded-2xl border border-dashed border-slate-300 bg-white p-12 text-center">
          <p className="text-base font-semibold text-slate-900">No jobs match those filters</p>
          <p className="mt-1 text-sm text-slate-500">
            Try clearing filters or broadening your role, place, or experience criteria.
          </p>
          {hasFilters && (
            <button
              type="button"
              onClick={resetFilters}
              className="mt-4 rounded-xl bg-indigo-600 px-4 py-2 text-sm font-semibold text-white hover:bg-indigo-700"
            >
              Reset all filters
            </button>
          )}
        </div>
      ) : (
        <>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4 min-w-0">
            {jobs.map((job) => (
              <JobCard
                key={job.id}
                job={job}
                onSaveChange={() => loadStats()}
              />
            ))}
          </div>

          {totalPages > 1 && (
            <div className="flex items-center justify-between pt-2">
              <span className="text-xs text-slate-500">
                Showing {(currentPage - 1) * PAGE_SIZE + 1}–
                {Math.min(currentPage * PAGE_SIZE, total)} of {numberFormat.format(total)}
              </span>
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={() => updateParams({ page: currentPage - 1 })}
                  disabled={currentPage <= 1}
                  className="rounded-lg border border-slate-200 bg-white px-3.5 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-40 disabled:cursor-not-allowed"
                >
                  ← Previous
                </button>
                <button
                  type="button"
                  onClick={() => updateParams({ page: currentPage + 1 })}
                  disabled={currentPage >= totalPages}
                  className="rounded-lg border border-slate-200 bg-white px-3.5 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-40 disabled:cursor-not-allowed"
                >
                  Next →
                </button>
              </div>
            </div>
          )}
        </>
      )}
    </div>
  );
}

export default function JobsPage() {
  return (
    <Suspense
      fallback={
        <div className="py-12 text-center text-sm text-slate-500">Loading job board…</div>
      }
    >
      <JobsPageContent />
    </Suspense>
  );
}
