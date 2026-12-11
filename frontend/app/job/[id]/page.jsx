"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { json, post } from "../../../lib/api";
import {
  APPLICATION_STATUSES,
  companyMonogram,
  formatDate,
  platformName,
  safeUrl,
} from "../../../lib/format";

function formatTailoredCvText(cv) {
  if (!cv) return "";
  const lines = [];
  if (cv.name) lines.push(cv.name);
  const contact = [cv.email, cv.phone, cv.location].filter(Boolean).join(" | ");
  if (contact) lines.push(contact);
  if (cv.summary) {
    lines.push("", "SUMMARY", cv.summary);
  }
  if (Array.isArray(cv.skills) && cv.skills.length) {
    lines.push("", "SKILLS", cv.skills.join(", "));
  }
  if (Array.isArray(cv.experience) && cv.experience.length) {
    lines.push("", "EXPERIENCE");
    cv.experience.forEach((exp) => {
      const header = [exp.title, exp.company, [exp.start, exp.end].filter(Boolean).join(" - ")].filter(Boolean).join(" | ");
      if (header) lines.push(header);
      (exp.bullets || []).forEach((b) => lines.push(`- ${b}`));
    });
  }
  return lines.join("\n");
}

export default function JobDetailPage() {
  const { id } = useParams();
  const router = useRouter();
  // useParams() already URL-decodes; decoding again corrupts IDs containing
  // a literal "%2F" and throws URIError on IDs with a bare "%".
  const decodedId = id ? String(id) : "";

  const [job, setJob] = useState(null);
  const [tailored, setTailored] = useState(null);
  const [application, setApplication] = useState(null);
  const [hasResume, setHasResume] = useState(false);
  const [resumeId, setResumeId] = useState(null);

  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [savingBookmark, setSavingBookmark] = useState(false);
  const [tailoring, setTailoring] = useState(false);
  const [applying, setApplying] = useState(false);
  const [notes, setNotes] = useState("");
  const [status, setStatus] = useState("applied");
  const [copied, setCopied] = useState("");

  useEffect(() => {
    if (!decodedId) return;
    let active = true;
    setLoading(true);
    setError("");
    json(`/api/jobs/${encodeURIComponent(decodedId)}`)
      .then((data) => {
        if (!active) return;
        setJob(data.job || null);
        setTailored(data.tailored || null);
        setApplication(data.application || null);
        setHasResume(Boolean(data.has_resume));
        setResumeId(data.resume_id || null);
        if (data.application) {
          setStatus(data.application.status || "applied");
          setNotes(data.application.notes || "");
        }
      })
      .catch((err) => {
        if (active) setError(err.message || "Failed to load job");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [decodedId]);

  const copyText = async (label, value) => {
    if (!value) return;
    try {
      await navigator.clipboard.writeText(value);
      setCopied(label);
      setTimeout(() => setCopied(""), 2000);
    } catch {
      /* noop */
    }
  };

  const handleToggleSave = async () => {
    if (!job) return;
    setSavingBookmark(true);
    const nextSaved = !job.is_saved;
    try {
      await json(`/api/jobs/${encodeURIComponent(job.id)}/saved`, {
        method: "PUT",
        body: JSON.stringify({ saved: nextSaved }),
      });
      setJob((prev) => ({ ...prev, is_saved: nextSaved }));
      window.dispatchEvent(new CustomEvent("jh:stats-refresh"));
    } catch (err) {
      setError(err.message || "Could not update bookmark");
    } finally {
      setSavingBookmark(false);
    }
  };

  const handleTailor = async (fresh = false, provider = "auto") => {
    if (!job) return;
    setTailoring(true);
    setError("");
    try {
      const res = await post(`/api/jobs/${encodeURIComponent(job.id)}/tailor`, {
        provider,
        fresh,
        resume_id: resumeId,
      });
      setTailored(res);
    } catch (err) {
      setError(err.message || "Could not tailor resume");
    } finally {
      setTailoring(false);
    }
  };

  const handleApply = async (targetStatus = status) => {
    if (!job) return;
    setApplying(true);
    setError("");
    try {
      const res = await post(`/api/jobs/${encodeURIComponent(job.id)}/apply`, {
        status: targetStatus,
        notes,
        resume_id: resumeId,
      });
      setApplication(res.application);
      setStatus(res.application?.status || targetStatus);
      window.dispatchEvent(new CustomEvent("jh:stats-refresh"));
      router.push("/applications");
    } catch (err) {
      setError(err.message || "Could not save application");
    } finally {
      setApplying(false);
    }
  };

  if (loading) {
    return (
      <div className="space-y-4">
        <div className="h-8 w-36 rounded-lg bg-slate-200 animate-pulse" />
        <div className="grid gap-6 lg:grid-cols-3">
          <div className="lg:col-span-2 h-96 rounded-2xl border border-slate-200 bg-white animate-pulse" />
          <div className="h-72 rounded-2xl border border-slate-200 bg-white animate-pulse" />
        </div>
      </div>
    );
  }

  if (!job) {
    return (
      <div className="rounded-2xl border border-slate-200 bg-white p-8 text-center space-y-4">
        <p className="text-sm font-medium text-rose-600">{error || "Job not found"}</p>
        <Link
          href="/"
          className="inline-flex rounded-xl bg-indigo-600 px-4 py-2 text-sm font-semibold text-white hover:bg-indigo-700"
        >
          ← Back to job board
        </Link>
      </div>
    );
  }

  const monogram = companyMonogram(job.company);
  const applyHref = safeUrl(job.apply_url);
  const hrEmails = Array.isArray(job.hr_emails) ? job.hr_emails : [];
  const skills = Array.isArray(job.skills) ? job.skills : [];
  const match = job.match;
  const tailoredCv = tailored?.tailored_cv;

  const metaItems = [
    { label: "Location", value: job.location || "Not listed" },
    { label: "Work mode", value: job.work_mode && job.work_mode !== "Unspecified" ? job.work_mode : "Not specified" },
    { label: "Platform", value: platformName(job.platform) },
    { label: "Posted", value: formatDate(job.posted_at) || "Recent" },
    ...(job.salary ? [{ label: "Salary", value: job.salary }] : []),
    ...(job.job_type ? [{ label: "Job type", value: job.job_type }] : []),
    ...(job.department ? [{ label: "Department", value: job.department }] : []),
    ...(job.experience ? [{ label: "Experience", value: job.experience }] : []),
  ];

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between gap-4">
        <Link
          href="/"
          className="inline-flex items-center gap-1.5 text-sm font-medium text-slate-600 hover:text-slate-900"
        >
          <span>←</span>
          <span>Back to job board</span>
        </Link>

        {application && (
          <span className="inline-flex items-center gap-1.5 rounded-full border border-emerald-200 bg-emerald-50 px-3 py-1 text-xs font-semibold text-emerald-700">
            Status: {APPLICATION_STATUSES[application.status] || application.status}
          </span>
        )}
      </div>

      {error && (
        <div role="alert" className="rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-700">
          {error}
        </div>
      )}

      <div className="grid gap-6 lg:grid-cols-3 items-start">
        {/* Main Job Content */}
        <div className="lg:col-span-2 space-y-6">
          <section className="rounded-2xl border border-slate-200/90 bg-white p-5 sm:p-7 shadow-card space-y-6">
            <div className="flex items-start gap-4">
              <div
                className="shrink-0 w-14 h-14 rounded-2xl flex items-center justify-center font-bold text-lg border border-black/5"
                style={{ backgroundColor: monogram.background, color: monogram.ink }}
              >
                {monogram.letters}
              </div>
              <div className="min-w-0 flex-1">
                <h1 className="text-xl sm:text-2xl font-bold text-slate-900 tracking-tight break-words">
                  {job.title}
                </h1>
                <p className="mt-1 text-base font-medium text-indigo-600">
                  {job.company}
                </p>
              </div>
            </div>

            <div className="grid grid-cols-2 sm:grid-cols-4 gap-4 rounded-xl border border-slate-100 bg-slate-50/70 p-4">
              {metaItems.map((m) => (
                <div key={m.label} className="min-w-0">
                  <div className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                    {m.label}
                  </div>
                  <div className="mt-1 text-sm font-medium text-slate-800 break-words">
                    {m.value}
                  </div>
                </div>
              ))}
            </div>

            {skills.length > 0 && (
              <div>
                <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-400 mb-2.5">
                  Detected skills
                </h2>
                <div className="flex flex-wrap gap-1.5">
                  {skills.map((s) => (
                    <span
                      key={s}
                      className="rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1 text-xs font-medium text-slate-700"
                    >
                      {s}
                    </span>
                  ))}
                </div>
              </div>
            )}

            {hrEmails.length > 0 && (
              <div className="rounded-xl border border-indigo-100 bg-indigo-50/60 p-4 flex flex-wrap items-center justify-between gap-3">
                <div>
                  <div className="text-xs font-semibold uppercase tracking-wider text-indigo-700">
                    HR / Recruiting Contacts
                  </div>
                  <div className="mt-1 flex flex-wrap gap-2">
                    {hrEmails.map((email) => (
                      <button
                        key={email}
                        type="button"
                        onClick={() => copyText(email, email)}
                        className="inline-flex items-center gap-1.5 rounded-lg bg-white border border-indigo-200 px-2.5 py-1 text-xs font-medium text-indigo-700 hover:bg-indigo-100"
                      >
                        <span>{email}</span>
                        <span className="text-[10px] text-indigo-500">
                          {copied === email ? "Copied" : "Copy"}
                        </span>
                      </button>
                    ))}
                  </div>
                </div>
              </div>
            )}

            <div className="border-t border-slate-100 pt-5">
              <h2 className="text-base font-semibold text-slate-900 mb-3">
                Role description
              </h2>
              {job.description ? (
                <div className="text-sm text-slate-700 leading-7 whitespace-pre-wrap break-words">
                  {job.description}
                </div>
              ) : (
                <div className="rounded-xl border border-dashed border-slate-200 bg-slate-50 p-5 text-sm text-slate-600 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
                  <span>
                    This board only publishes summary links in its feed. Open the official posting to read full details.
                  </span>
                  {applyHref && (
                    <a
                      href={applyHref}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="shrink-0 inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3.5 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-100"
                    >
                      Open posting ↗
                    </a>
                  )}
                </div>
              )}
            </div>
          </section>

          {/* Tailored CV, Adjustments, Cover Letter & HR Email */}
          {tailored && (
            <section className="rounded-2xl border border-indigo-200 bg-white p-5 sm:p-7 shadow-card space-y-5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h2 className="text-lg font-bold text-slate-900">
                    Tailored Resume &amp; Outreach Kit
                  </h2>
                  <p className="text-xs text-slate-500">
                    Generated with {tailored.provider_used === "ai" ? "AI" : tailored.provider_used || "local"} matcher
                  </p>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  {tailoredCv && (
                    <button
                      type="button"
                      onClick={() => copyText("cv", formatTailoredCvText(tailoredCv))}
                      className="rounded-lg border border-indigo-200 bg-indigo-50 px-3 py-1.5 text-xs font-semibold text-indigo-700 hover:bg-indigo-100"
                    >
                      {copied === "cv" ? "CV Copied ✓" : "Copy Tailored CV"}
                    </button>
                  )}
                  <button
                    type="button"
                    onClick={() => handleTailor(true, "auto")}
                    disabled={tailoring}
                    className="rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50"
                  >
                    Regenerate AI
                  </button>
                </div>
              </div>

              {(tailored.covered_keywords?.length > 0 || tailored.missing_keywords?.length > 0) && (
                <div className="grid gap-3 sm:grid-cols-2">
                  <div className="rounded-xl border border-emerald-200 bg-emerald-50/50 p-3.5">
                    <div className="text-[11px] font-semibold uppercase tracking-wider text-emerald-700 mb-1.5">
                      Matched keywords ({tailored.covered_keywords?.length || 0})
                    </div>
                    <div className="flex flex-wrap gap-1">
                      {(tailored.covered_keywords || []).map((k) => (
                        <span key={k} className="rounded bg-white border border-emerald-200 px-2 py-0.5 text-xs text-emerald-800">
                          {k}
                        </span>
                      ))}
                      {!tailored.covered_keywords?.length && <span className="text-xs text-slate-500">None</span>}
                    </div>
                  </div>
                  <div className="rounded-xl border border-amber-200 bg-amber-50/50 p-3.5">
                    <div className="text-[11px] font-semibold uppercase tracking-wider text-amber-800 mb-1.5">
                      Missing from base CV ({tailored.missing_keywords?.length || 0})
                    </div>
                    <div className="flex flex-wrap gap-1">
                      {(tailored.missing_keywords || []).map((k) => (
                        <span key={k} className="rounded bg-white border border-amber-200 px-2 py-0.5 text-xs text-amber-900">
                          {k}
                        </span>
                      ))}
                      {!tailored.missing_keywords?.length && <span className="text-xs text-slate-500">Full coverage!</span>}
                    </div>
                  </div>
                </div>
              )}

              {Array.isArray(tailored.changes) && tailored.changes.length > 0 && (
                <div>
                  <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-400 mb-2">
                    Suggested Resume Adjustments
                  </h3>
                  <ul className="list-disc pl-5 space-y-1 text-sm text-slate-700">
                    {tailored.changes.map((c, idx) => (
                      <li key={idx}>{c}</li>
                    ))}
                  </ul>
                </div>
              )}

              {tailoredCv && (
                <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-4 space-y-3">
                  <div className="flex items-center justify-between">
                    <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-500">
                      Tailored CV Preview
                    </h3>
                    <span className="text-xs text-slate-500">{tailoredCv.name}</span>
                  </div>
                  {tailoredCv.summary && (
                    <div>
                      <div className="text-[11px] font-semibold text-slate-400 uppercase">Summary</div>
                      <p className="text-sm text-slate-800 mt-0.5 leading-relaxed">{tailoredCv.summary}</p>
                    </div>
                  )}
                  {Array.isArray(tailoredCv.skills) && tailoredCv.skills.length > 0 && (
                    <div>
                      <div className="text-[11px] font-semibold text-slate-400 uppercase mb-1">
                        Prioritized Skills
                      </div>
                      <div className="flex flex-wrap gap-1">
                        {tailoredCv.skills.map((s) => (
                          <span key={s} className="rounded-md bg-white border border-slate-200 px-2 py-0.5 text-xs text-slate-700">
                            {s}
                          </span>
                        ))}
                      </div>
                    </div>
                  )}
                  {Array.isArray(tailoredCv.experience) && tailoredCv.experience.length > 0 && (
                    <div className="space-y-2">
                      <div className="text-[11px] font-semibold text-slate-400 uppercase">Experience</div>
                      {tailoredCv.experience.map((exp, idx) => (
                        <div key={idx} className="rounded-lg bg-white border border-slate-200 p-3">
                          {(exp.title || exp.company) && (
                            <div className="text-xs font-semibold text-slate-900 mb-1">
                              {[exp.title, exp.company].filter(Boolean).join(" — ")}
                            </div>
                          )}
                          {Array.isArray(exp.bullets) && exp.bullets.length > 0 && (
                            <ul className="list-disc pl-4 space-y-0.5 text-xs text-slate-700">
                              {exp.bullets.map((b, bi) => (
                                <li key={bi}>{b}</li>
                              ))}
                            </ul>
                          )}
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              )}

              {tailored.cover_letter && (
                <div className="rounded-xl border border-slate-200 bg-slate-50 p-4 space-y-2">
                  <div className="flex items-center justify-between">
                    <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-500">
                      Cover Letter
                    </h3>
                    <button
                      type="button"
                      onClick={() => copyText("cover", tailored.cover_letter)}
                      className="text-xs font-semibold text-indigo-600 hover:text-indigo-700"
                    >
                      {copied === "cover" ? "Copied ✓" : "Copy"}
                    </button>
                  </div>
                  <p className="text-sm text-slate-700 whitespace-pre-wrap leading-relaxed">
                    {tailored.cover_letter}
                  </p>
                </div>
              )}

              {tailored.hr_email_body && (
                <div className="rounded-xl border border-slate-200 bg-slate-50 p-4 space-y-2">
                  <div className="flex items-center justify-between">
                    <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-500">
                      Recruiter Outreach Email
                    </h3>
                    <button
                      type="button"
                      onClick={() =>
                        copyText(
                          "hr",
                          `Subject: ${tailored.hr_email_subject}\n\n${tailored.hr_email_body}`
                        )
                      }
                      className="text-xs font-semibold text-indigo-600 hover:text-indigo-700"
                    >
                      {copied === "hr" ? "Copied ✓" : "Copy"}
                    </button>
                  </div>
                  {tailored.hr_email_subject && (
                    <p className="text-xs font-semibold text-slate-800">
                      Subject: {tailored.hr_email_subject}
                    </p>
                  )}
                  <p className="text-sm text-slate-700 whitespace-pre-wrap leading-relaxed">
                    {tailored.hr_email_body}
                  </p>
                </div>
              )}
            </section>
          )}
        </div>

        {/* Sticky Action Sidebar */}
        <aside className="lg:sticky lg:top-24 space-y-4">
          {match && (
            <div className="rounded-2xl border border-slate-200/90 bg-white p-5 shadow-card space-y-3">
              <div className="flex items-center justify-between">
                <span className="text-sm font-semibold text-slate-900">Resume match</span>
                <span className="text-lg font-bold text-indigo-600 tabular-nums">
                  {match.match_percent}%
                </span>
              </div>
              <div className="w-full h-2 rounded-full bg-slate-100 overflow-hidden">
                <div
                  className="h-full rounded-full bg-indigo-600"
                  style={{ width: `${Math.min(100, Math.max(0, match.match_percent))}%` }}
                />
              </div>
              {Array.isArray(match.missing_keywords) && match.missing_keywords.length > 0 && (
                <div className="text-xs text-slate-500">
                  <span className="font-medium text-slate-700">Missing keywords: </span>
                  {match.missing_keywords.slice(0, 6).join(", ")}
                </div>
              )}
            </div>
          )}

          <div className="rounded-2xl border border-slate-200/90 bg-white p-5 shadow-card space-y-4">
            <h2 className="text-sm font-semibold text-slate-900">Apply &amp; Track</h2>

            <div className="flex gap-2">
              <button
                type="button"
                onClick={handleToggleSave}
                disabled={savingBookmark}
                className={`flex-1 rounded-xl border px-3 py-2.5 text-sm font-semibold transition-colors ${
                  job.is_saved
                    ? "border-indigo-200 bg-indigo-50 text-indigo-700"
                    : "border-slate-200 bg-white text-slate-700 hover:bg-slate-50"
                }`}
              >
                {job.is_saved ? "★ Saved" : "☆ Save"}
              </button>

              {applyHref && (
                <a
                  href={applyHref}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="flex-1 text-center rounded-xl border border-slate-200 bg-white px-3 py-2.5 text-sm font-semibold text-slate-700 hover:bg-slate-50"
                >
                  Apply site ↗
                </a>
              )}
            </div>

            {hasResume ? (
              <div className="space-y-2">
                <button
                  type="button"
                  onClick={() => handleTailor(false, "auto")}
                  disabled={tailoring}
                  className="w-full rounded-xl border border-indigo-200 bg-indigo-50 px-4 py-2.5 text-sm font-semibold text-indigo-700 hover:bg-indigo-100 disabled:opacity-60 transition-colors"
                >
                  {tailoring ? "Tailoring resume…" : "✦ Tailor Resume & Cover Letter"}
                </button>
                <button
                  type="button"
                  onClick={() => handleTailor(true, "local")}
                  disabled={tailoring}
                  className="w-full rounded-xl border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-600 hover:bg-slate-50 disabled:opacity-60"
                >
                  ⚡ Instant Local Tailor (&lt;10ms)
                </button>
              </div>
            ) : (
              <Link
                href="/resume"
                className="block w-full text-center rounded-xl border border-dashed border-slate-300 bg-slate-50 px-4 py-2.5 text-xs font-medium text-slate-600 hover:bg-slate-100"
              >
                Upload resume to enable AI tailoring →
              </Link>
            )}

            <div className="border-t border-slate-100 pt-4 space-y-3">
              <div>
                <label htmlFor="application-status" className="block text-xs font-medium text-slate-600 mb-1">
                  Application status
                </label>
                <select
                  id="application-status"
                  name="status"
                  value={status}
                  onChange={(e) => setStatus(e.target.value)}
                  className="w-full rounded-xl border border-slate-200 bg-white px-3 py-2 text-sm text-slate-800 focus:outline-none focus:ring-2 focus:ring-indigo-500"
                >
                  {Object.entries(APPLICATION_STATUSES).map(([val, label]) => (
                    <option key={val} value={val}>
                      {label}
                    </option>
                  ))}
                </select>
              </div>

              <div>
                <label htmlFor="application-notes" className="block text-xs font-medium text-slate-600 mb-1">
                  Notes
                </label>
                <textarea
                  id="application-notes"
                  name="notes"
                  rows={2}
                  value={notes}
                  onChange={(e) => setNotes(e.target.value)}
                  placeholder="Referral, recruiter name, follow-up date…"
                  className="w-full rounded-xl border border-slate-200 bg-white px-3 py-2 text-sm text-slate-800 focus:outline-none focus:ring-2 focus:ring-indigo-500"
                />
              </div>

              <button
                type="button"
                onClick={() => handleApply(status)}
                disabled={applying}
                className="w-full rounded-xl bg-indigo-600 px-4 py-2.5 text-sm font-semibold text-white hover:bg-indigo-700 disabled:opacity-60 shadow-sm transition-colors"
              >
                {applying
                  ? "Saving…"
                  : application
                    ? "Update application"
                    : "Mark applied"}
              </button>
            </div>
          </div>
        </aside>
      </div>
    </div>
  );
}
