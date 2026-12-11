"use client";

import { useEffect, useState } from "react";
import { json } from "../../lib/api";
import { formatDateTime } from "../../lib/format";

export default function ResumePage() {
  const [resume, setResume] = useState(null);
  const [rawText, setRawText] = useState("");
  const [provider, setProvider] = useState("local");
  const [loading, setLoading] = useState(true);
  const [uploading, setUploading] = useState(false);
  const [savingEdit, setSavingEdit] = useState(false);
  const [skillsInput, setSkillsInput] = useState("");
  const [summaryInput, setSummaryInput] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  const loadResume = (isActive = () => true) => {
    setLoading(true);
    json("/api/resume")
      .then((data) => {
        if (!isActive()) return;
        const res = data?.resume || null;
        setResume(res);
        if (res?.parsed) {
          setSkillsInput(
            Array.isArray(res.parsed.skills) ? res.parsed.skills.join(", ") : ""
          );
          setSummaryInput(res.parsed.summary || "");
        }
      })
      .catch(() => {})
      .finally(() => {
        if (isActive()) setLoading(false);
      });
  };

  useEffect(() => {
    let active = true;
    loadResume(() => active);
    return () => {
      active = false;
    };
  }, []);

  const upload = async (e) => {
    e.preventDefault();
    setUploading(true);
    setError("");
    setNotice("");
    try {
      const fd = new FormData();
      const file = e.currentTarget.elements.file?.files?.[0];
      // A chosen file wins over any pasted text left in the box.
      if (file) {
        fd.append("file", file);
      } else if (rawText.trim()) {
        fd.append("text", rawText.trim());
      } else {
        throw new Error("Choose a PDF/DOCX/TXT file or paste your resume text.");
      }
      fd.append("provider", provider);
      const data = await json("/api/resume", { method: "POST", body: fd });
      setResume(data);
      if (data?.parsed) {
        setSkillsInput(
          Array.isArray(data.parsed.skills) ? data.parsed.skills.join(", ") : ""
        );
        setSummaryInput(data.parsed.summary || "");
      }
      setRawText("");
      setNotice("Resume parsed and saved.");
    } catch (err) {
      setError(err.message || "Upload failed");
    } finally {
      setUploading(false);
    }
  };

  const saveEdits = async (e) => {
    e.preventDefault();
    if (!resume?.parsed) return;
    setSavingEdit(true);
    setError("");
    setNotice("");
    try {
      const updated = {
        ...resume.parsed,
        summary: summaryInput.trim(),
        skills: skillsInput
          .split(",")
          .map((s) => s.trim())
          .filter(Boolean),
      };
      const res = await json(`/api/resume?resume_id=${resume.id}`, {
        method: "PUT",
        body: JSON.stringify(updated),
      });
      setResume((prev) => ({ ...prev, parsed: res.parsed }));
      setNotice("Resume updates saved.");
    } catch (err) {
      setError(err.message || "Failed to save edits");
    } finally {
      setSavingEdit(false);
    }
  };

  const parsed = resume?.parsed || {};

  return (
    <div className="max-w-4xl mx-auto space-y-6">
      <div>
        <h1 className="text-2xl sm:text-3xl font-bold tracking-tight text-slate-900">
          My resume
        </h1>
        <p className="mt-1 text-sm text-slate-600">
          Upload your resume once to unlock job match scores, keyword gaps, and AI tailoring.
        </p>
      </div>

      {error && (
        <div role="alert" className="rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-700">
          {error}
        </div>
      )}
      {notice && (
        <div role="status" className="rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-700">
          {notice}
        </div>
      )}

      <form
        onSubmit={upload}
        className="rounded-2xl border border-slate-200/90 bg-white p-5 sm:p-6 shadow-card space-y-4"
      >
        <h2 className="text-base font-bold text-slate-900">
          {resume ? "Replace resume" : "Upload or paste resume"}
        </h2>

        <div>
          <label htmlFor="resume-text" className="block text-xs font-semibold uppercase tracking-wider text-slate-500 mb-1.5">
            Paste resume text
          </label>
          <textarea
            id="resume-text"
            name="text"
            value={rawText}
            onChange={(e) => setRawText(e.target.value)}
            rows={5}
            placeholder="Paste your resume text here…"
            className="w-full rounded-xl border border-slate-200 bg-slate-50/70 px-3.5 py-2.5 text-sm text-slate-900 focus:bg-white focus:outline-none focus:ring-2 focus:ring-indigo-500"
          />
        </div>

        <div className="flex flex-col sm:flex-row sm:items-center gap-3">
          <label htmlFor="resume-file" className="sr-only">
            Upload resume file
          </label>
          <input
            id="resume-file"
            name="file"
            type="file"
            accept=".pdf,.docx,.txt,.md"
            className="flex-1 text-sm text-slate-600 file:mr-3 file:rounded-lg file:border-0 file:bg-indigo-50 file:px-3.5 file:py-2 file:text-xs file:font-semibold file:text-indigo-700 hover:file:bg-indigo-100"
          />

          <label htmlFor="resume-provider" className="sr-only">
            Parser provider
          </label>
          <select
            id="resume-provider"
            name="provider"
            value={provider}
            onChange={(e) => setProvider(e.target.value)}
            className="rounded-xl border border-slate-200 bg-white px-3 py-2 text-xs font-medium text-slate-700"
          >
            <option value="local">Local parser (instant)</option>
            <option value="auto">Auto (LLM if configured)</option>
          </select>

          <button
            type="submit"
            disabled={uploading}
            className="rounded-xl bg-indigo-600 px-5 py-2.5 text-sm font-semibold text-white hover:bg-indigo-700 disabled:opacity-60 transition-colors"
          >
            {uploading ? "Parsing…" : "Upload & Parse"}
          </button>
        </div>
      </form>

      {loading ? (
        <div className="h-48 rounded-2xl border border-slate-200 bg-white animate-pulse" />
      ) : resume ? (
        <div className="rounded-2xl border border-slate-200/90 bg-white p-5 sm:p-6 shadow-card space-y-5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h2 className="text-lg font-bold text-slate-900">
                {parsed.name || resume.filename || "Parsed Resume"}
              </h2>
              <p className="text-xs text-slate-500">
                {[parsed.email, parsed.location].filter(Boolean).join(" • ") || "Saved profile"}
              </p>
            </div>
            {resume.updated_at && (
              <span className="text-xs text-slate-400">
                Updated {formatDateTime(resume.updated_at)}
              </span>
            )}
          </div>

          <form onSubmit={saveEdits} className="space-y-4">
            <div>
              <label htmlFor="resume-summary" className="block text-xs font-semibold uppercase tracking-wider text-slate-500 mb-1.5">
                Summary
              </label>
              <textarea
                id="resume-summary"
                name="summary"
                rows={3}
                value={summaryInput}
                onChange={(e) => setSummaryInput(e.target.value)}
                className="w-full rounded-xl border border-slate-200 bg-slate-50/70 px-3.5 py-2 text-sm text-slate-900 focus:bg-white focus:outline-none focus:ring-2 focus:ring-indigo-500"
              />
            </div>

            <div>
              <label htmlFor="resume-skills" className="block text-xs font-semibold uppercase tracking-wider text-slate-500 mb-1.5">
                Skills (comma-separated)
              </label>
              <input
                id="resume-skills"
                name="skills"
                type="text"
                value={skillsInput}
                onChange={(e) => setSkillsInput(e.target.value)}
                className="w-full rounded-xl border border-slate-200 bg-slate-50/70 px-3.5 py-2 text-sm text-slate-900 focus:bg-white focus:outline-none focus:ring-2 focus:ring-indigo-500"
              />
            </div>

            <div className="flex justify-end">
              <button
                type="submit"
                disabled={savingEdit}
                className="rounded-xl border border-slate-200 bg-white px-4 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-50"
              >
                {savingEdit ? "Saving…" : "Save edits"}
              </button>
            </div>
          </form>

          {Array.isArray(parsed.experience) && parsed.experience.length > 0 && (
            <div className="border-t border-slate-100 pt-4 space-y-2.5">
              <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
                Experience
              </h3>
              <div className="grid gap-3 sm:grid-cols-2">
                {parsed.experience.map((exp, i) => (
                  <div
                    key={i}
                    className="rounded-xl border border-slate-200 bg-slate-50/70 p-3.5"
                  >
                    <div className="text-sm font-semibold text-slate-900">{exp.title}</div>
                    <div className="text-xs text-slate-500">{exp.company}</div>
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      ) : null}
    </div>
  );
}
