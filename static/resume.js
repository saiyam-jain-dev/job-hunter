const resumeState = {
  base: null,
  editingBase: false,
  importing: false,
  resumeLoad: 0,
  job: null,
  jobRequest: null,
  resumeId: null,
  canTailor: false,
  tailored: null,
  application: null,
  template: "classic",
  operations: new Map(),
};

function cvList(value) {
  return Array.isArray(value) ? value : [];
}

function setResumeStatus(message, error = false, id = "resume-status") {
  const element = $(id);
  if (!element) {
    if (message) toast(message, error ? "error" : "");
    return;
  }
  element.textContent = message;
  element.classList.toggle("hidden", !message);
  element.classList.toggle("is-error-text", error);
}

function renderProviders(providers) {
  const names = { groq: "Groq", openrouter: "OpenRouter", gemini: "Gemini", openai: "OpenAI" };
  $("providers-list").innerHTML = cvList(providers).map((provider) => `
    <div class="provider-row">
      <div>
        <div class="provider-name">${esc(names[provider.id] || provider.name)}</div>
        <div class="provider-model">${esc(provider.model)}${provider.key_count ? ` · ${provider.key_count} ${provider.key_count === 1 ? "key" : "keys"}` : ""}</div>
      </div>
      <span class="provider-status${provider.configured ? " is-ready" : ""}">${provider.configured ? "Configured" : "No key"}</span>
    </div>
  `).join("");
}

function renderCvSheet(cv, container, editable = false, template = "classic") {
  cv ??= {};
  container.classList.add("cv-sheet");
  container.classList.toggle("classic", template === "classic");
  container.classList.toggle("modern", template === "modern");

  function field(tag, value, key, label, record = "", index = 0, bullet = null) {
    const edit = editable
      ? `contenteditable="plaintext-only" role="textbox" aria-label="${label}" data-placeholder="${label}" data-field="${key}"`
      : "";
    const path = editable && record ? `data-record="${record}" data-index="${index}"` : "";
    const item = editable && bullet !== null ? `data-bullet="${bullet}"` : "";
    return `<${tag} ${edit} ${path} ${item}>${esc(value)}</${tag}>`;
  }

  function section(label, content) {
    return content ? `<section><h2>${label}</h2>${content}</section>` : "";
  }

  function dates(entry, record, index) {
    if (!editable && !entry.start && !entry.end) return "";
    const start = editable || entry.start ? field("span", entry.start, "start", "Start date", record, index) : "";
    const end = editable || entry.end ? field("span", entry.end, "end", "End date", record, index) : "";
    return `<span class="cv-date">${[start, end].filter(Boolean).join(" to ")}</span>`;
  }

  const contact = [
    ["email", cv.email, "Email"],
    ["phone", cv.phone, "Phone"],
    ["location", cv.location, "Location"],
    ["links", cvList(cv.links).join(" | "), "Links separated by a vertical bar"],
  ].filter(([, value]) => value || editable)
    .map(([key, value, label]) => field("span", value, key, label))
    .join(" · ");

  const experience = cvList(cv.experience).map((entry, index) => {
    if (!entry || typeof entry !== "object") return "";
    const record = "experience";
    const title = field("strong", entry.title, "title", "Job title", record, index);
    const company = editable || entry.company ? field("span", entry.company, "company", "Employer", record, index) : "";
    const location = editable || entry.location ? field("span", entry.location, "location", "Work location", record, index) : "";
    const bullets = cvList(entry.bullets).map((value, bullet) => field("li", value, "bullets", "Experience bullet", record, index, bullet)).join("");
    return `<div class="cv-item">
      <div class="cv-item-heading"><span>${[title, company, location].filter(Boolean).join(" · ")}</span>${dates(entry, record, index)}</div>
      ${bullets ? `<ul class="cv-bullets">${bullets}</ul>` : ""}
    </div>`;
  }).join("");

  const education = cvList(cv.education).map((entry, index) => {
    if (!entry || typeof entry !== "object") return "";
    const record = "education";
    const degree = field("strong", entry.degree, "degree", "Degree", record, index);
    const school = editable || entry.school ? field("span", entry.school, "school", "School", record, index) : "";
    const score = editable || entry.score ? field("span", entry.score, "score", "Grade", record, index) : "";
    return `<div class="cv-item cv-item-heading">
      <span>${[degree, school, score].filter(Boolean).join(" · ")}</span>${dates(entry, record, index)}
    </div>`;
  }).join("");

  const projects = cvList(cv.projects).map((entry, index) => {
    if (!entry || typeof entry !== "object") return "";
    const record = "projects";
    const name = field("strong", entry.name, "name", "Project name", record, index);
    const description = editable || entry.description ? field("span", entry.description, "description", "Project description", record, index) : "";
    const link = editable || entry.link ? field("span", entry.link, "link", "Project link", record, index) : "";
    return `<p class="cv-project">${[name, description, link].filter(Boolean).join(" · ")}</p>`;
  }).join("");

  const certifications = cvList(cv.certifications).join(" | ");
  const header = `
    <header class="cv-heading">
      ${field("h1", cv.name, "name", "Name")}
      ${contact ? `<div class="cv-contact">${contact}</div>` : ""}
    </header>`;
  // Generic sections: render every heading present in the resume, in
  // its original order and wording — nothing hardcoded, nothing dropped.
  const resumeSections = cvList(cv.sections).filter((entry) => entry && entry.heading);
  if (resumeSections.length) {
    container.innerHTML = header + resumeSections.map((entry, index) => {
      const items = cvList(entry.items);
      const heading = field("h2", entry.heading, "heading", "Section heading", "sections", index);
      if (!items.length) return `<section>${heading}</section>`;
      if (items.length === 1) {
        return `<section>${heading}${field("p", items[0], "items", "Section item", "sections", index, 0)}</section>`;
      }
      const list = items.map((item, itemIndex) => field("li", item, "items", "Section item", "sections", index, itemIndex)).join("");
      return `<section>${heading}<ul class="cv-bullets">${list}</ul></section>`;
    }).join("");
    return;
  }
  container.innerHTML = `
    ${header}
    ${section("Summary", cv.summary ? field("p", cv.summary, "summary", "Summary") : "")}
    ${section("Skills", cvList(cv.skills).length ? field("p", cvList(cv.skills).join(", "), "skills", "Skills separated by commas") : "")}
    ${section("Experience", experience)}
    ${section("Projects", projects)}
    ${section("Education", education)}
    ${section("Certifications", certifications ? field("p", certifications, "certifications", "Certifications separated by a vertical bar") : "")}
  `;
}

function readCvSheet(original, container) {
  const cv = structuredClone(original);
  const delimiters = { skills: /[,\n]/, links: /[|\n]/, certifications: /[|\n]/ };
  for (const field of container.querySelectorAll("[data-field]")) {
    const { field: key, record, index, bullet } = field.dataset;
    const value = (field.innerText ?? field.textContent).trim();
    const entry = record ? cv[record][index] : cv;
    if (bullet !== undefined) entry[key][bullet] = value;
    else entry[key] = delimiters[key] ? value.split(delimiters[key]).map((item) => item.trim()).filter(Boolean) : value;
  }
  // Drop bullet lines the user cleared so empty strings are never persisted.
  for (const key of ["experience", "projects", "education"]) {
    for (const entry of cvList(cv[key])) {
      if (Array.isArray(entry?.bullets)) entry.bullets = entry.bullets.filter((bullet) => typeof bullet !== "string" || bullet.trim());
    }
  }
  if (Array.isArray(cv.sections)) {
    cv.sections = cv.sections
      .filter((entry) => typeof entry?.heading !== "string" || entry.heading.trim())
      .map((entry) => ({
        ...entry,
        items: Array.isArray(entry?.items)
          ? entry.items.filter((item) => typeof item !== "string" || item.trim())
          : entry.items,
      }));
  }
  return cv;
}

function renderBaseResume() {
  const preview = $("base-resume-preview");
  const { base, editingBase } = resumeState;
  $("resume-filename").textContent = base?.filename || "No resume uploaded";
  $("btn-edit-base")?.classList.toggle("hidden", !base || editingBase);
  $("btn-save-base")?.classList.toggle("hidden", !editingBase);
  $("btn-cancel-base")?.classList.toggle("hidden", !editingBase);
  if (!base) {
    preview.textContent = typeof account !== "undefined" && !account.user
      ? "Sign in and upload your resume to let AI tailor it for jobs and score your skill matches."
      : "Upload or paste your resume to see skill matches and let AI tailor it for jobs.";
    return;
  }
  const sheet = document.createElement("div");
  renderCvSheet(base.parsed, sheet, editingBase);
  preview.replaceChildren(sheet);
}

async function loadResume() {
  const load = ++resumeState.resumeLoad;
  try {
    const { resume } = await api("/api/resume");
    if (load !== resumeState.resumeLoad) return;
    if (resumeState.editingBase && resume?.id === resumeState.base?.id) return;
    resumeState.base = resume;
    resumeState.editingBase = false;
    renderBaseResume();
  } catch (error) {
    if (load === resumeState.resumeLoad) setResumeStatus(error.message, true);
  }
}

async function saveBaseResume() {
  if (!resumeState.base || !resumeState.editingBase || resumeState.importing) return;
  const sheet = $("base-resume-preview").querySelector(".cv-sheet");
  const save = $("btn-save-base");
  const cancel = $("btn-cancel-base");
  const resumeId = resumeState.base.id;
  const cv = readCvSheet(resumeState.base.parsed, sheet);
  const url = resumeId ? `/api/resume?resume_id=${encodeURIComponent(resumeId)}` : "/api/resume";
  resumeState.importing = save.disabled = cancel.disabled = true;
  sheet.inert = true;
  try {
    const result = await api(url, jsonRequest("PUT", cv));
    if (resumeState.base?.id !== resumeId) return;
    resumeState.resumeLoad += 1;
    resumeState.base.parsed = result.parsed;
    resumeState.editingBase = false;
    renderBaseResume();
    setResumeStatus("Resume saved.");
    $("btn-edit-base")?.focus();
    void loadJobs();
  } catch (error) {
    setResumeStatus(error.message, true);
  } finally {
    resumeState.importing = save.disabled = cancel.disabled = false;
    sheet.inert = false;
  }
}

async function uploadResume(kind) {
  if (resumeState.importing) return;
  const file = $("resume-file").files?.[0];
  const text = $("resume-paste").value.trim();
  if (kind === "file" && !file) return setResumeStatus("Choose a resume file first.", true);
  if (kind === "text" && !text) return setResumeStatus("Paste your resume text first.", true);

  const body = new FormData();
  body.append(kind, kind === "file" ? file : text);
  body.append("provider", $("resume-provider")?.value || "local");
  const buttons = [$("btn-upload-file"), $("btn-upload-text")];
  const selected = buttons[kind === "file" ? 0 : 1];
  const label = selected.textContent;
  resumeState.importing = true;
  buttons.forEach((button) => { button.disabled = true; });
  selected.textContent = "Importing…";
  setResumeStatus("");
  try {
    const result = await api("/api/resume", { method: "POST", body });
    resumeState.resumeLoad += 1;
    resumeState.base = result;
    resumeState.editingBase = false;
    renderBaseResume();
    if (kind === "file" && $("resume-file").files?.[0] === file) {
      $("resume-file").value = "";
      updateFileLabel();
    }
    if (kind === "text" && $("resume-paste").value.trim() === text) $("resume-paste").value = "";
    setResumeStatus(result.provider_used === "local-heuristic"
      ? "Resume imported with the local parser. Review the preview and edit any fields as needed."
      : "Resume imported.");
    void loadJobs();
  } catch (error) {
    setResumeStatus(error.message, true);
  } finally {
    resumeState.importing = false;
    buttons.forEach((button) => { button.disabled = false; });
    selected.textContent = label;
  }
}

function updateFileLabel() {
  const label = $("dropzone-label");
  label.dataset.prompt ??= label.textContent.trim();
  label.textContent = $("resume-file").files?.[0]?.name || label.dataset.prompt;
}

function resumeEmails(job) {
  return cvList(job?.hr_emails).filter((email) => typeof email === "string" && /^[^\s@,;<>]+@[^\s@,;<>]+\.[^\s@,;<>]+$/.test(email));
}

function mailAddress(email) {
  return encodeURIComponent(email).replace("%40", "@");
}

async function copyResumeText(value, confirmation) {
  if (!value.trim()) return setResumeStatus("The draft is empty.", true, "tailor-status");
  const request = resumeState.jobRequest;
  try {
    await navigator.clipboard.writeText(value);
    if (request && request === resumeState.jobRequest && !request.signal.aborted) {
      setResumeStatus(confirmation, false, "tailor-status");
    }
  } catch {
    if (request && request === resumeState.jobRequest && !request.signal.aborted) {
      setResumeStatus("Clipboard access is unavailable. Select and copy the text directly.", true, "tailor-status");
    }
  }
}

function applicationStatusLabel(status) {
  const labels = {
    prepared: "Prepared", applied: "Applied", interview: "Interview",
    offer: "Offer", rejected: "Rejected", withdrawn: "Withdrawn",
  };
  return labels[status] || status || "";
}

function updateApplicationButton(job = resumeState.job) {
  const button = $("jm-mark-applied");
  const signedIn = typeof account !== "undefined" && Boolean(account.user);
  button.classList.toggle("hidden", !job || !signedIn);
  if (!job || !signedIn) {
    button.disabled = true;
    return;
  }
  const status = resumeState.application?.status;
  if (!status) {
    button.disabled = false;
    button.textContent = "Mark applied";
    button.title = "Add this role to your application tracker";
    return;
  }
  const final = ["applied", "interview", "offer", "rejected", "withdrawn"].includes(status);
  button.disabled = final;
  button.textContent = final ? `Application: ${applicationStatusLabel(status)}` : "Mark applied";
  button.title = `Current application status: ${applicationStatusLabel(status)}`;
}

async function markJobApplied() {
  const job = resumeState.job;
  if (!job) return;
  if (!(typeof account !== "undefined" && account.user)) {
    openAuth("login");
    return;
  }
  const jobId = job.id;
  const request = resumeState.jobRequest;
  const active = () => resumeState.job?.id === jobId && $("job-modal").open &&
    (!request || (!request.signal.aborted && resumeState.jobRequest === request));
  const button = $("jm-mark-applied");
  button.disabled = true;
  try {
    const data = await api(`/api/jobs/${encodeURIComponent(jobId)}/apply`, jsonRequest("POST", {}));
    if (active()) {
      resumeState.application = data.application;
      updateApplicationButton(job);
      saveMessage("Application saved to your tracker.");
    }
    if (typeof loadStats === "function") loadStats();
    if (typeof tab !== "undefined" && tab === "applications") loadApplications();
  } catch (error) {
    if (active()) {
      saveMessage(error.message, true);
      updateApplicationButton(job);
    }
  }
}

function renderJobDetails(job) {
  $("jm-title").textContent = job.title;
  $("jm-sub").textContent = [job.company, job.location, platformName(job.platform)].filter(Boolean).join(" · ");
  const applyLink = $("jm-apply");
  const url = safeUrl(job.apply_url);
  if (url) applyLink.href = url;
  applyLink.classList.toggle("hidden", !url);
  setJobSaveButton(job);
  updateApplicationButton(job);

  const posted = job.posted_at ? formatDate(job.posted_at) : "";
  const application = resumeState.application;
  $("jm-badges").innerHTML = [
    job.is_active === 0 ? "Closed" : "",
    job.work_mode, job.job_type, job.department, job.salary, job.experience, posted ? `Posted ${posted}` : "",
    application ? `Application: ${applicationStatusLabel(application.status)}` : "",
  ].filter(Boolean).map((value) => `<span class="pill">${esc(value)}</span>`).join("");

  const contact = $("jm-hr-box");
  const emails = resumeEmails(job);
  contact.classList.toggle("hidden", !emails.length);
  contact.replaceChildren();
  if (emails.length) {
    const addresses = emails.map((email) => `<a class="hr-email-link" href="mailto:${mailAddress(email)}">${esc(email)}</a>`).join(", ");
    contact.innerHTML = `<div class="contact-links"><strong>Hiring contact</strong> ${addresses}</div><button type="button" class="btn btn-sm">Copy</button>`;
    contact.querySelector("button").addEventListener("click", () => copyResumeText(emails.join(", "), "Contact copied."));
  }

  const match = job.match?.match_percent;
  $("jm-match-box").classList.toggle("hidden", !Number.isFinite(match));
  $("jm-match-box").textContent = Number.isFinite(match) ? `${match}% resume match` : "";
  $("jm-desc").textContent = job.description || "The source did not provide a job description.";
}

function updateTailorControls() {
  const hasDraft = Boolean(resumeState.tailored);
  const busy = resumeState.job && resumeState.operations.has(resumeState.job.id);
  $("tailor-provider").classList.toggle("hidden", !resumeState.canTailor);
  $("btn-tailor").classList.toggle("hidden", !resumeState.canTailor || hasDraft);
  $("btn-tailor-fresh").classList.toggle("hidden", !resumeState.canTailor || !hasDraft);
  $("tailor-empty").classList.toggle("hidden", hasDraft);
  $("tailor-result").classList.toggle("hidden", !hasDraft);
  const signedIn = typeof account === "undefined" || Boolean(account.user);
  $("jm-open-resume").classList.toggle("hidden", resumeState.canTailor);
  if (!resumeState.canTailor) {
    $("jm-open-resume").textContent = signedIn ? "Go to my resume" : "Sign in";
  }
  $("tailor-empty-message").textContent = resumeState.canTailor
    ? "Create a version of your resume for this role. You can edit the resume, cover letter, and email draft before using them."
    : signedIn
      ? "Upload your resume to let AI tailor it for this job."
      : "Sign in and upload your resume so AI can tailor it for this job.";
  for (const id of ["tailor-provider", "btn-tailor", "btn-tailor-fresh", "btn-save-cv"]) $(id).disabled = Boolean(busy);
}

async function openJob(id) {
  const dialog = $("job-modal");
  resumeState.jobRequest?.abort();
  const request = new AbortController();
  resumeState.jobRequest = request;
  resumeState.job = null;
  resumeState.tailored = null;
  resumeState.application = null;
  $("tailor-result").inert = false;
  setJobSaveButton(null);
  updateApplicationButton(null);
  $("jm-apply").classList.add("hidden");
  $("jm-apply").removeAttribute("href");
  $("jm-title").textContent = "Job details";
  $("jm-sub").textContent = "";
  $("jm-content").classList.add("hidden");
  setResumeStatus("Loading job…", false, "jm-status");
  setResumeStatus("", false, "tailor-status");
  if (!dialog.open) dialog.showModal();

  try {
    await resumeState.operations.get(id)?.catch(() => {});
    if (request.signal.aborted || !dialog.open) return;
    const data = await api(`/api/jobs/${encodeURIComponent(id)}`, { signal: request.signal });
    if (request.signal.aborted || !dialog.open) return;
    resumeState.job = data.job;
    resumeState.resumeId = data.resume_id ?? null;
    resumeState.canTailor = data.has_resume;
    resumeState.tailored = data.tailored;
    resumeState.application = data.application || null;
    renderJobDetails(data.job);
    if (data.tailored) renderTailoredResult(data.tailored);
    updateTailorControls();
    $("jm-content").classList.remove("hidden");
    setResumeStatus("", false, "jm-status");
  } catch (error) {
    if (!request.signal.aborted && dialog.open) setResumeStatus(error.message, true, "jm-status");
  }
}

function updateDraftMailLink() {
  const address = resumeEmails(resumeState.job)[0];
  const link = $("btn-mailto-hr");
  link.classList.toggle("hidden", !address);
  if (!address) {
    link.removeAttribute("href");
    return;
  }
  const subject = encodeURIComponent($("tailor-hr-subject").value);
  const body = encodeURIComponent($("tailor-hr-body").value);
  link.href = `mailto:${mailAddress(address)}?subject=${subject}&body=${body}`;
}

function renderTailoredResult(result) {
  const provider = result.provider_used?.startsWith("local-")
    ? "Local draft"
    : result.provider_used === "ai"
      ? "AI draft"
      : result.provider_used;
  const changes = cvList(result.changes);
  $("tailor-changes").innerHTML = `
    <div class="tailor-change-head"><strong>Changes to your resume</strong>${provider ? `<span class="pill">${esc(provider)}</span>` : ""}</div>
    ${changes.length ? `<ul class="tailor-change-list">${changes.map((item) => `<li>${esc(item)}</li>`).join("")}</ul>` : "<p>No changes listed.</p>"}
  `;
  const keywordGroups = [
    ["Covered keywords", "pill-good", cvList(result.covered_keywords)],
    ["Missing keywords", "pill-dashed", cvList(result.missing_keywords)],
  ];
  $("tailor-keywords").innerHTML = keywordGroups.filter(([, , items]) => items.length).map(([label, style, items]) => `
    <div class="keyword-group"><p>${label}</p><div class="badge-row">
      ${items.map((keyword) => `<span class="pill ${style}">${esc(keyword)}</span>`).join("")}
    </div></div>
  `).join("");
  renderCvSheet(result.tailored_cv, $("printable-cv"), true, resumeState.template);
  $("tailor-cover").value = result.cover_letter || "";
  $("tailor-hr-subject").value = result.hr_email_subject || "";
  $("tailor-hr-body").value = result.hr_email_body || "";
  updateDraftMailLink();
}

function setCvTemplate(template) {
  resumeState.template = template;
  for (const name of ["classic", "modern"]) {
    const active = name === template;
    const button = $(`btn-tpl-${name}`);
    button.classList.toggle("active", active);
    button.setAttribute("aria-pressed", String(active));
    $("printable-cv").classList.toggle(name, active);
  }
}

async function changeTailoring(method, body, progressText, success) {
  const job = resumeState.job;
  const request = resumeState.jobRequest;
  if (!job || !resumeState.canTailor || resumeState.operations.has(job.id)) return;
  const initialFocus = document.activeElement;
  const operation = api(`/api/jobs/${encodeURIComponent(job.id)}/tailor`,
    jsonRequest(method, { ...body, resume_id: resumeState.resumeId }));
  resumeState.operations.set(job.id, operation);
  const active = () => !request.signal.aborted && $("job-modal").open && resumeState.jobRequest === request;
  const resultPanel = $("tailor-result");
  resultPanel.inert = true;
  setResumeStatus(progressText, false, "tailor-status");
  updateTailorControls();
  try {
    const result = await operation;
    if (active()) success(result);
  } catch (error) {
    if (active()) setResumeStatus(error.message, true, "tailor-status");
  } finally {
    resumeState.operations.delete(job.id);
    if (active()) {
      resultPanel.inert = false;
      updateTailorControls();
      if (document.activeElement === document.body && initialFocus?.matches("#btn-tailor, #btn-tailor-fresh, #btn-save-cv")) {
        (initialFocus.classList.contains("hidden") ? $("btn-save-cv") : initialFocus).focus();
      }
    }
  }
}

function generateTailoredResume(fresh) {
  if (fresh && !window.confirm("Replace this tailored resume and its drafts?")) return;
  return changeTailoring("POST", { provider: $("tailor-provider").value, fresh }, "Preparing your draft…", (result) => {
    resumeState.resumeId = result.resume_id ?? resumeState.resumeId;
    resumeState.tailored = result;
    renderTailoredResult(result);
    setResumeStatus("Draft ready to review.", false, "tailor-status");
  });
}

function saveTailoredResume() {
  if (!resumeState.tailored) return;
  const changes = {
    tailored_cv: readCvSheet(resumeState.tailored.tailored_cv, $("printable-cv")),
    cover_letter: $("tailor-cover").value,
    hr_email_subject: $("tailor-hr-subject").value,
    hr_email_body: $("tailor-hr-body").value,
  };
  return changeTailoring("PUT", changes, "Saving your edits…", () => {
    resumeState.tailored = { ...resumeState.tailored, ...changes };
    setResumeStatus("Application drafts saved.", false, "tailor-status");
  });
}

function printTailoredResume() {
  if (!resumeState.tailored || $("print-resume")) return;
  const cv = readCvSheet(resumeState.tailored.tailored_cv, $("printable-cv"));
  const page = document.createElement("article");
  page.id = "print-resume";
  renderCvSheet(cv, page, false, resumeState.template);
  const css = document.createElement("style");
  css.textContent = `
    @media screen { #print-resume { display: none; } }
    @media print {
      @page { size: A4; margin: 14mm; }
      body.printing-resume > :not(#print-resume) { display: none !important; }
      html:has(body.printing-resume), body.printing-resume { overflow: visible !important; }
      body.printing-resume { display: block; background: #fff; margin: 0; }
      #print-resume { display: block; width: auto; max-width: none; margin: 0; padding: 0; color: #111; box-shadow: none; border: 0; font-size: 10.5pt; overflow: visible; }
      #print-resume h2, #print-resume .cv-item-heading { break-after: avoid; }
      #print-resume li { break-inside: avoid; }
    }
  `;
  document.head.append(css);
  document.body.append(page);
  document.body.classList.add("printing-resume");
  let printCleaned = false;
  let printFallbackTimer = null;
  function clearPrintPage() {
    if (printCleaned) return;
    printCleaned = true;
    clearTimeout(printFallbackTimer);
    window.removeEventListener("afterprint", clearPrintPage);
    document.body.classList.remove("printing-resume");
    css.remove();
    page.remove();
  }
  window.addEventListener("afterprint", clearPrintPage, { once: true });
  printFallbackTimer = setTimeout(clearPrintPage, 1500);
  try {
    window.print();
  } catch (error) {
    clearPrintPage();
    setResumeStatus(error.message, true, "tailor-status");
  }
}

async function saveProviderKeys() {
  const keys = { groq: "groq_api_key", openrouter: "openrouter_api_keys", gemini: "gemini_api_key", openai: "openai_api_key" };
  const body = {};
  for (const [provider, key] of Object.entries(keys)) {
    const value = $(`key-${provider}`).value.trim();
    if (value) body[key] = value;
  }
  if (!Object.keys(body).length) return toast("Enter at least one API key.");
  const button = $("btn-save-keys");
  button.disabled = true;
  try {
    const { providers } = await api("/api/settings/keys", jsonRequest("POST", body));
    renderProviders(providers);
    for (const [provider, key] of Object.entries(keys)) {
      const input = $(`key-${provider}`);
      if (input.value.trim() === body[key]) input.value = "";
    }
    toast("API keys updated for this session.");
  } catch (error) {
    toast(error.message, "error");
  } finally {
    button.disabled = false;
  }
}

function initResume() {
  const dialog = $("job-modal");
  $("jm-close").addEventListener("click", () => dialog.close());
  dialog.addEventListener("click", (event) => {
    if (event.target !== dialog) return;
    const bounds = dialog.getBoundingClientRect();
    if (event.clientX < bounds.left || event.clientX > bounds.right ||
        event.clientY < bounds.top || event.clientY > bounds.bottom) dialog.close();
  });
  dialog.addEventListener("close", () => {
    if (dialog.open) return;
    resumeState.jobRequest?.abort();
    resumeState.job = null;
    resumeState.application = null;
    $("tailor-result").inert = false;
  });
  $("jm-mark-applied").addEventListener("click", markJobApplied);
  $("jm-open-resume").addEventListener("click", () => {
    dialog.close();
    if (typeof account !== "undefined" && !account.user) {
      openAuth("login");
      return;
    }
    switchTab("resume");
    $("resume-dropzone").focus();
  });
  $("btn-tailor").addEventListener("click", () => generateTailoredResume(false));
  $("btn-tailor-fresh").addEventListener("click", () => generateTailoredResume(true));
  $("btn-save-cv").addEventListener("click", saveTailoredResume);
  $("btn-print-cv").addEventListener("click", printTailoredResume);
  for (const name of ["classic", "modern"]) $(`btn-tpl-${name}`).addEventListener("click", () => setCvTemplate(name));
  setCvTemplate(resumeState.template);

  for (const id of ["tailor-hr-subject", "tailor-hr-body"]) $(id).addEventListener("input", updateDraftMailLink);
  $("btn-copy-cover")?.addEventListener("click", () => copyResumeText($("tailor-cover").value, "Cover letter copied."));
  $("btn-copy-hr-email").addEventListener("click", () => {
    const subject = $("tailor-hr-subject").value.trim();
    const body = $("tailor-hr-body").value;
    copyResumeText(subject ? `Subject: ${subject}\n\n${body}` : body, "Email draft copied.");
  });

  const dropzone = $("resume-dropzone");
  if (dropzone.tagName === "BUTTON") dropzone.addEventListener("click", () => $("resume-file").click());
  dropzone.addEventListener("dragover", (event) => {
    event.preventDefault();
    dropzone.classList.add("dragover");
  });
  dropzone.addEventListener("dragleave", () => dropzone.classList.remove("dragover"));
  dropzone.addEventListener("drop", (event) => {
    event.preventDefault();
    dropzone.classList.remove("dragover");
    if (!event.dataTransfer.files.length) return;
    $("resume-file").files = event.dataTransfer.files;
    updateFileLabel();
  });
  $("resume-file").addEventListener("change", updateFileLabel);
  updateFileLabel();
  $("btn-upload-file").addEventListener("click", () => uploadResume("file"));
  $("btn-upload-text").addEventListener("click", () => uploadResume("text"));
  $("btn-save-keys").addEventListener("click", saveProviderKeys);
  $("btn-edit-base")?.addEventListener("click", () => {
    resumeState.editingBase = true;
    renderBaseResume();
    $("base-resume-preview").querySelector('[data-field="name"]').focus();
  });
  $("btn-cancel-base")?.addEventListener("click", () => {
    resumeState.editingBase = false;
    renderBaseResume();
    $("btn-edit-base").focus();
  });
  $("btn-save-base")?.addEventListener("click", saveBaseResume);
}
