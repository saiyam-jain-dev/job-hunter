"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { json } from "../../lib/api";
import JobCard from "../../components/JobCard";

const PAGE_SIZE = 12;

export default function SavedPage() {
  const [jobs, setJobs] = useState([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);

  useEffect(() => {
    let active = true;
    setLoading(true);
    const offset = (page - 1) * PAGE_SIZE;
    json(`/api/jobs?saved_only=true&limit=${PAGE_SIZE}&offset=${offset}`)
      .then((data) => {
        if (!active) return;
        const items =
          data.items || data.jobs || (Array.isArray(data) ? data : []);
        setJobs(items);
        setTotal(data.total ?? items.length);
        setError(null);
      })
      .catch((err) => {
        if (active) setError(err.message || "Failed to load saved jobs");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [page]);

  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));

  const handleSaveChange = (jobId, saved) => {
    if (!saved) {
      const wasLastOnPage = jobs.length <= 1;
      setJobs((list) => list.filter((j) => j.id !== jobId));
      setTotal((prev) => Math.max(0, prev - 1));
      // Avoid an empty page (other than the first) after unsaving its last job.
      if (wasLastOnPage && page > 1) {
        setPage((prev) => Math.max(1, prev - 1));
      }
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl sm:text-3xl font-bold tracking-tight text-slate-900">
            Saved jobs
          </h1>
          <p className="mt-1 text-sm text-slate-600">
            Roles you bookmarked to review and apply to later.
          </p>
        </div>
        <Link
          href="/"
          className="self-start sm:self-auto rounded-xl border border-slate-200 bg-white px-4 py-2 text-sm font-semibold text-slate-700 hover:bg-slate-50 shadow-card"
        >
          Browse jobs →
        </Link>
      </div>

      {error && (
        <div role="alert" className="rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-700">
          {error}
        </div>
      )}

      {loading ? (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4 min-w-0">
          {Array.from({ length: 4 }).map((_, i) => (
            <div
              key={i}
              className="h-48 rounded-2xl border border-slate-200 bg-white p-5 animate-pulse"
            />
          ))}
        </div>
      ) : jobs.length === 0 ? (
        <div className="rounded-2xl border border-dashed border-slate-300 bg-white p-12 text-center">
          <p className="text-base font-semibold text-slate-900">No saved jobs yet</p>
          <p className="mt-1 text-sm text-slate-500">
            Click Save on any job card on the board to keep track of it here.
          </p>
          <Link
            href="/"
            className="mt-4 inline-flex rounded-xl bg-indigo-600 px-4 py-2 text-sm font-semibold text-white hover:bg-indigo-700"
          >
            Explore jobs
          </Link>
        </div>
      ) : (
        <>
          <div className="flex items-center justify-between text-xs font-medium text-slate-500 px-1">
            <span>
              {total} saved {total === 1 ? "job" : "jobs"}
            </span>
            <span>
              Page {page} of {totalPages}
            </span>
          </div>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4 min-w-0">
            {jobs.map((job) => (
              <JobCard key={job.id} job={job} onSaveChange={handleSaveChange} />
            ))}
          </div>

          {totalPages > 1 && (
            <div className="flex items-center justify-between pt-2">
              <span className="text-xs text-slate-500">
                Showing {(page - 1) * PAGE_SIZE + 1}–
                {Math.min(page * PAGE_SIZE, total)} of {total}
              </span>
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={() => setPage((prev) => Math.max(1, prev - 1))}
                  disabled={page <= 1}
                  className="rounded-lg border border-slate-200 bg-white px-3.5 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-40 disabled:cursor-not-allowed"
                >
                  ← Previous
                </button>
                <button
                  type="button"
                  onClick={() => setPage((prev) => Math.min(totalPages, prev + 1))}
                  disabled={page >= totalPages}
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
