"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { json } from "../lib/api";
import { companyMonogram, formatDate, platformName } from "../lib/format";

function workModeBadge(mode) {
  switch (mode) {
    case "Remote":
      return "bg-emerald-50 text-emerald-700 border-emerald-200";
    case "Hybrid":
      return "bg-amber-50 text-amber-700 border-amber-200";
    case "On-site":
      return "bg-slate-100 text-slate-700 border-slate-200";
    default:
      return null;
  }
}

export default function JobCard({ job, onSaveChange }) {
  const [saving, setSaving] = useState(false);
  const [isSaved, setIsSaved] = useState(Boolean(job.is_saved));

  useEffect(() => {
    setIsSaved(Boolean(job.is_saved));
  }, [job.is_saved]);

  const monogram = companyMonogram(job.company);
  const matchPercent = job.match?.match_percent;
  const modeStyle = workModeBadge(job.work_mode);
  const skills = Array.isArray(job.skills) ? job.skills : [];
  const detailHref = `/job/${encodeURIComponent(job.id)}`;

  const handleSave = async (e) => {
    e.preventDefault();
    e.stopPropagation();
    setSaving(true);
    const nextSaved = !isSaved;
    try {
      await json(`/api/jobs/${encodeURIComponent(job.id)}/saved`, {
        method: "PUT",
        body: JSON.stringify({ saved: nextSaved }),
      });
      setIsSaved(nextSaved);
      onSaveChange?.(job.id, nextSaved);
      if (typeof window !== "undefined") {
        window.dispatchEvent(new CustomEvent("jh:stats-refresh"));
      }
    } catch (err) {
      alert(err.message || "Failed to update saved job");
    } finally {
      setSaving(false);
    }
  };

  return (
    <article className="min-w-0 overflow-hidden group flex flex-col justify-between rounded-2xl border border-slate-200/90 bg-white p-4 sm:p-5 shadow-card hover:border-indigo-300 hover:shadow-elevated transition-all">
      <div className="min-w-0">
        <div className="flex items-start justify-between gap-3 min-w-0">
          <div className="flex items-start gap-3 min-w-0 flex-1">
            <div
              className="shrink-0 w-10 h-10 sm:w-11 sm:h-11 rounded-xl flex items-center justify-center font-bold text-sm border border-black/5"
              style={{ backgroundColor: monogram.background, color: monogram.ink }}
            >
              {monogram.letters}
            </div>
            <div className="min-w-0 flex-1">
              <Link
                href={detailHref}
                className="block text-base font-semibold text-slate-900 group-hover:text-indigo-600 transition-colors line-clamp-2 break-words"
              >
                {job.title}
              </Link>
              <div className="mt-0.5 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-sm text-slate-600 min-w-0">
                <span className="font-medium text-slate-700 truncate max-w-full">
                  {job.company}
                </span>
                {job.location && (
                  <>
                    <span className="text-slate-300">•</span>
                    <span className="truncate max-w-full text-slate-500">
                      {job.location}
                    </span>
                  </>
                )}
              </div>
            </div>
          </div>

          <div className="shrink-0 flex flex-col items-end gap-1.5">
            {typeof matchPercent === "number" && (
              <span
                className={`rounded-full px-2.5 py-0.5 text-xs font-semibold tabular-nums border ${
                  matchPercent >= 70
                    ? "bg-emerald-50 text-emerald-700 border-emerald-200"
                    : matchPercent >= 40
                      ? "bg-indigo-50 text-indigo-700 border-indigo-200"
                      : "bg-slate-50 text-slate-600 border-slate-200"
                }`}
              >
                {matchPercent}% match
              </span>
            )}
            {job.posted_at && (
              <span className="text-xs text-slate-400 whitespace-nowrap">
                {formatDate(job.posted_at)}
              </span>
            )}
          </div>
        </div>

        <div className="mt-3.5 flex flex-wrap items-center gap-1.5">
          {modeStyle && (
            <span
              className={`inline-flex items-center rounded-md border px-2 py-0.5 text-xs font-medium ${modeStyle}`}
            >
              {job.work_mode}
            </span>
          )}
          {job.platform && (
            <span className="inline-flex items-center rounded-md border border-slate-200 bg-slate-50 px-2 py-0.5 text-xs font-medium text-slate-600">
              {platformName(job.platform)}
            </span>
          )}
          {job.salary && (
            <span className="inline-flex items-center rounded-md border border-emerald-200 bg-emerald-50/70 px-2 py-0.5 text-xs font-medium text-emerald-700 max-w-full truncate">
              {job.salary}
            </span>
          )}
          {job.has_hr_email === 1 && (
            <span className="inline-flex items-center rounded-md border border-indigo-200 bg-indigo-50 px-2 py-0.5 text-xs font-medium text-indigo-700">
              HR email
            </span>
          )}
          {skills.slice(0, 4).map((skill) => (
            <span
              key={skill}
              className="inline-flex items-center rounded-md bg-slate-100 px-2 py-0.5 text-xs text-slate-600"
            >
              {skill}
            </span>
          ))}
          {skills.length > 4 && (
            <span className="text-xs text-slate-400">+{skills.length - 4}</span>
          )}
        </div>

        <p className="mt-3 text-sm text-slate-600 leading-relaxed line-clamp-2 break-words">
          {job.excerpt || "Open details to load full role description and apply."}
        </p>
      </div>

      <div className="mt-4 pt-3.5 border-t border-slate-100 flex items-center justify-between gap-3">
        <button
          type="button"
          onClick={handleSave}
          disabled={saving}
          className={`inline-flex items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-semibold transition-colors ${
            isSaved
              ? "border-indigo-200 bg-indigo-50 text-indigo-700 hover:bg-indigo-100"
              : "border-slate-200 bg-white text-slate-700 hover:bg-slate-50"
          }`}
        >
          <span>{isSaved ? "★ Saved" : "☆ Save"}</span>
        </button>

        <Link
          href={detailHref}
          className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-indigo-700 transition-colors"
        >
          <span>View &amp; Apply</span>
          <span aria-hidden="true">→</span>
        </Link>
      </div>
    </article>
  );
}
