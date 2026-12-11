const $ = (id) => document.getElementById(id);
const numbers = new Intl.NumberFormat();
const platforms = {
  himalayas: "Himalayas", jobicy: "Jobicy", remotive: "Remotive", arbeitnow: "Arbeitnow", remoteok: "Remote OK",
  greenhouse: "Greenhouse", lever: "Lever", ashby: "Ashby", workable: "Workable", recruitee: "Recruitee",
  pinpoint: "Pinpoint", breezy: "Breezy", personio: "Personio", smartrecruiters: "SmartRecruiters",
  bamboohr: "BambooHR", workday: "Workday", teamtailor: "Teamtailor", custom: "Company site", manual: "Manual posting",
  eightfold: "Eightfold", jibe: "Jibe", oraclecloud: "Oracle Cloud", softgarden: "Softgarden",
  jazzhr: "JazzHR", jobvite: "Jobvite", jobscore: "JobScore", icims: "iCIMS",
  successfactors: "SuccessFactors", join: "Join", recruiterbox: "Recruiterbox",
  paylocity: "Paylocity", paycom: "Paycom", ukg: "UKG", dayforce: "Dayforce",
  governmentjobs: "GovernmentJobs", phenom: "Phenom", cornerstone: "Cornerstone",
  crelate: "Crelate", gohire: "GoHire", comeet: "Comeet", taleo: "Taleo", usajobs: "USAJOBS",
  instahyre: "Instahyre", cutshort: "Cutshort", internshala: "Internshala", hasjob: "Hasjob",
  freshersworld: "Freshersworld", workingnomads: "Working Nomads", hnjobs: "Hacker News",
};
const icons = {
  brand: '<path d="M4 4h16v16H4zM8 8h8M8 12h8M8 16h4"/>',
  jobs: '<rect x="3" y="7" width="18" height="13" rx="2"/><path d="M8 7V5a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2M3 12a22 22 0 0 0 18 0M12 12v2"/>',
  bookmark: '<path d="M6 5a2 2 0 0 1 2-2h8a2 2 0 0 1 2 2v16l-6-4-6 4z"/>',
  applications: '<rect x="3" y="7" width="18" height="13" rx="2"/><path d="M8 7V5a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2M3 12h18M10 12v2h4v-2"/>',
  bell: '<path d="M18 8a6 6 0 0 0-12 0c0 7-3 9-3 9h18s-3-2-3-9"/><path d="M13.7 21a2 2 0 0 1-3.4 0"/>',
  user: '<circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/>',
  sources: '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 9h18M7 13h4m-4 3h8"/>',
  resume: '<path d="M7 3h7l4 4v12a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2zM14 3v5h4M8 12h7m-7 4h7"/>',
  search: '<circle cx="10.5" cy="10.5" r="6.5"/><path d="m16 16 4 4"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  refresh: '<path d="M20 7v5h-5m5-1a8 8 0 1 0-2 7"/>',
  mail: '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="m3 7 9 6 9-6"/>',
  close: '<path d="m6 6 12 12M18 6 6 18"/>',
  external: '<path d="M14 4h6v6m0-6-9 9m6 0v6a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V8a1 1 0 0 1 1-1h6"/>',
  upload: '<path d="M4 15v4a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-4m-8 1V4m-5 5 5-5 5 5"/>',
};
const pages = {
  jobs: ["Job board", "Browse openings from company career sites and job boards."],
  saved: ["Saved jobs", "Keep the roles you want to come back to in one place."],
  applications: ["Applications", "Track every role you have applied to and where it stands."],
  alerts: ["Alerts", "Save searches and see new roles that match them."],
  sources: ["Career sites", "Find company career sites and check them for new openings."],
  resume: ["My resume", "Manage the resume you use to find matches and draft applications."],
};
const jobs = { mode: "", smart: false, plan: null, request: null, count: 0, timer: null };
const sources = { request: null, count: 0, timer: null };
const account = { user: null, authMode: "login" };
const alerts = { request: null, notifications: [], searches: [] };
const applicationsState = { request: null, items: [] };
const pendingSaves = new Set();
const pendingSites = new Set();
const pendingActions = new Set();
let tab;
let statsRequest;
let toastTimer;
let syncBusy = false;
let syncStarting = false;
let syncTimer;
let pollTimer;
let syncStreamStarted = false;
let syncEventSource = null;

function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, (char) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[char]);
}

function platformName(value) { return platforms[value] || value || "Unknown"; }

function svgIcon(name, extraClass = "") {
  return icons[name] ? `<svg class="icon ${extraClass}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${icons[name]}</svg>` : "";
}

function formatDate(value) {
  if (!value) return "";
  const date = new Date(/^\d{4}-\d{2}-\d{2}$/.test(value) ? `${value}T00:00:00` : value);
  if (Number.isNaN(date.getTime())) return "";
  const year = date.getFullYear() === new Date().getFullYear() ? undefined : "numeric";
  return date.toLocaleDateString(undefined, { day: "numeric", month: "short", year });
}

function safeUrl(value) {
  if (!value) return "";
  try {
    const url = new URL(value);
    if (!["https:", "http:"].includes(url.protocol) || url.username || url.password) return "";
    if (url.hostname === "localhost" && url.pathname === "/manual") return "";
    return url.href;
  } catch { return ""; }
}

function toast(message, tone = "") {
  const element = $("toast");
  clearTimeout(toastTimer);
  element.textContent = message;
  element.classList.toggle("is-error", tone === "error");
  toastTimer = setTimeout(() => { element.textContent = ""; }, 4400);
}

let refreshingAuth = null;

// Combine a caller AbortController with a hard timeout so a wedged or
// overloaded server fails into the error+retry UI instead of leaving
// "Finding roles…" spinning forever. Returns the combined signal and
// a cancel() to clear the timer when the request settles.
function withTimeout(request, ms) {
  const timeout = new AbortController();
  const timer = setTimeout(() => timeout.abort(), ms);
  const signal = typeof AbortSignal !== "undefined" && AbortSignal.any
    ? AbortSignal.any([request.signal, timeout.signal])
    : request.signal;
  return { signal, cancel: () => clearTimeout(timer) };
}

async function fetchWithRetry(url, options) {
  try {
    return await fetch(url, options);
  } catch (error) {
    // A caller-driven abort (newer request supersedes this one) is not a
    // failure and must never surface as "Failed to fetch".
    if (options.signal?.aborted || error?.name === "AbortError") throw error;
    // Transient network failure (server restarting, connection reset under
    // load): retry idempotent GETs once before giving up.
    const method = (options.method || "GET").toUpperCase();
    if (method !== "GET") throw error;
    await new Promise((resolve) => setTimeout(resolve, 700));
    if (options.signal?.aborted) throw error;
    return fetch(url, options);
  }
}

async function api(url, options = {}) {
  let response;
  try {
    response = await fetchWithRetry(url, options);
  } catch (error) {
    if (options.signal?.aborted || error?.name === "AbortError") throw error;
    const friendly = new Error("Could not reach the server. Check your connection and try again.");
    friendly.status = 0;
    throw friendly;
  }
  // Access tokens last 15 minutes; transparently rotate via the refresh
  // cookie once (shared across concurrent calls) before surfacing a 401.
  if (response.status === 401 && !url.startsWith("/api/auth/")) {
    if (!refreshingAuth) {
      refreshingAuth = fetch("/api/auth/refresh", { method: "POST" })
        .then((res) => res.ok)
        .catch(() => false)
        .finally(() => { refreshingAuth = null; });
    }
    if (await refreshingAuth) response = await fetchWithRetry(url, options);
  }
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const error = new Error(typeof data.detail === "string" ? data.detail : data.detail?.[0]?.msg || `Request failed (${response.status}).`);
    error.status = response.status;
    throw error;
  }
  return data;
}

function jsonRequest(method, body, signal) {
  return { method, body: JSON.stringify(body), headers: { "Content-Type": "application/json" }, signal };
}

function formatCount(count, noun) { return `${numbers.format(count)} ${noun}${count === 1 ? "" : "s"}`; }

function readTab() {
  const hash = location.hash.slice(1);
  return Object.hasOwn(pages, hash) ? hash : "jobs";
}

function switchTab(next) {
  if (!Object.hasOwn(pages, next)) return;
  if (location.hash !== `#${next}`) history.pushState(null, "", `#${next}`);
  showTab(next, true);
}

function showTab(next, focus = false) {
  if (next === tab) return;
  for (const list of [jobs, sources, alerts, applicationsState]) {
    clearTimeout(list.timer);
    list.request?.abort();
  }
  tab = next;
  const jobView = tab === "jobs" || tab === "saved";
  const [title, description] = pages[tab];
  $("page-title").textContent = title;
  $("page-description").textContent = description;
  document.title = `${title} | JobHunter`;
  $("tab-jobs").classList.toggle("hidden", !jobView);
  $("tab-resume").classList.toggle("hidden", tab !== "resume");
  $("tab-sources").classList.toggle("hidden", tab !== "sources");
  $("tab-applications").classList.toggle("hidden", tab !== "applications");
  $("tab-alerts").classList.toggle("hidden", tab !== "alerts");
  $("board-summary").classList.toggle("hidden", tab !== "jobs");
  $("btn-ai-search").classList.toggle("hidden", tab === "saved");
  $("btn-fast-sync").classList.toggle("hidden", !account.user?.is_admin || (tab !== "jobs" && tab !== "sources"));
  $("btn-add-modal").classList.toggle("hidden", ["resume", "applications", "alerts"].includes(tab) || (tab === "sources" && !account.user?.is_admin));
  $("add-label").textContent = tab === "sources" ? "Add career site" : "Add posting";
  document.querySelectorAll(".main-nav [data-tab]").forEach((link) => {
    if (link.dataset.tab === tab) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  });
  if (tab === "saved") disableSmartSearch();
  if (tab === "resume") loadResume();
  refreshResults();
  if (focus) {
    window.scrollTo(0, 0);
    $("main").focus({ preventScroll: true });
  }
}

function refreshResults() {
  if (tab === "jobs" || tab === "saved") loadJobs();
  if (tab === "sources") loadSources();
  if (tab === "applications") loadApplications();
  if (tab === "alerts") loadAlerts();
}

async function loadStats() {
  statsRequest?.abort();
  const request = new AbortController();
  statsRequest = request;
  const timed = withTimeout(request, 20000);
  try {
    const stats = await api("/api/stats", { signal: timed.signal });
    if (request.signal.aborted) return;
    $("stat-jobs").textContent = numbers.format(stats.total_jobs);
    $("stat-sources").textContent = numbers.format(stats.synced_sources);
    $("stat-hr").textContent = numbers.format(stats.jobs_with_hr_email);
    $("nav-saved-count").textContent = numbers.format(stats.saved_jobs || 0);
    $("nav-saved-count").classList.toggle("hidden", !stats.saved_jobs);
    $("nav-applications-count").textContent = numbers.format(stats.applications || 0);
    $("nav-applications-count").classList.toggle("hidden", !stats.applications);
    $("nav-alert-count").textContent = numbers.format(stats.unread_notifications || 0);
    $("nav-alert-count").classList.toggle("hidden", !stats.unread_notifications);
    if (account.user?.is_admin) renderProviders(stats.providers);
    if (stats.sync_state?.running) showSyncState(stats.sync_state);
    if (!syncBusy) {
      const failed = stats.last_sync?.status === "error";
      const date = formatDate(stats.last_sync?.finished_at);
      $("feed-dot").className = `status-dot${failed ? " is-error" : date ? " is-good" : ""}`;
      $("feed-label").textContent = failed ? "Refresh failed" : "Feed status";
      $("feed-time").textContent = date ? `Last checked ${date}` : "No completed refresh yet";
    }
  } catch (error) {
    if (request.signal.aborted) return;
    for (const id of ["stat-jobs", "stat-sources", "stat-hr"]) if ($(id).textContent === "…") $(id).textContent = "N/A";
    if (!syncBusy) $("feed-time").textContent = "Status unavailable";
  } finally {
    timed.cancel();
  }
}

function updateSyncButtons() {
  const busy = syncBusy || syncStarting;
  $("btn-fast-sync").disabled = busy;
  $("btn-deep-sync").disabled = busy;
  $("sync-icon").classList.toggle("is-spinning", busy);
  $("sync-button-label").textContent = busy ? "Refreshing…" : "Refresh feed";
}

function showSyncState(state) {
  const progress = $("sync-progress");
  if (state.running) {
    clearTimeout(syncTimer);
    syncBusy = true;
    $("sync-banner").classList.remove("hidden");
    $("sync-status-title").textContent = "Refreshing feed";
    const text = state.total ? `${state.checked || 0} of ${state.total} sites checked` : "Looking for sites to check…";
    $("sync-status-msg").textContent = text;
    progress.hidden = !state.total;
    if (state.total) {
      progress.max = state.total;
      progress.value = state.checked || 0;
    }
    $("feed-dot").className = "status-dot is-busy";
    $("feed-label").textContent = "Feed updating";
    $("feed-time").textContent = text;
  } else if ((syncBusy || syncStarting) && state.status) {
    syncBusy = false;
    syncStarting = false;
    progress.hidden = true;
    $("sync-status-title").textContent = state.status === "done" ? "Feed refreshed" : "Refresh interrupted";
    $("sync-status-msg").textContent = state.message || "";
    $("sync-banner").classList.remove("hidden");
    clearTimeout(syncTimer);
    syncTimer = setTimeout(() => $("sync-banner").classList.add("hidden"), 8500);
    loadStats();
    refreshResults();
  }
  updateSyncButtons();
}

function initSyncStream() {
  // The stream endpoint requires auth (401 for anonymous visitors, which
  // EventSource would retry forever). Only start it once signed in; callers
  // re-invoke this after login/loadAccount.
  if (syncStreamStarted || !account.user) return;
  syncStreamStarted = true;
  const stream = syncEventSource = new EventSource("/api/sync/stream");
  // Single owner for the fallback polling timer: every scheduling path
  // clears first, so poll()'s finally and onerror cannot stack up
  // duplicate polling chains (the timer handle used to be overwritten).
  function schedulePoll(delay) {
    clearTimeout(pollTimer);
    pollTimer = setTimeout(poll, delay);
  }
  stream.onmessage = (event) => {
    try { showSyncState(JSON.parse(event.data)); } catch { /* ignore malformed frames */ }
  };
  async function poll() {
    clearTimeout(pollTimer);
    try {
      const { sync_state: state } = await api("/api/stats");
      if (state) showSyncState(state);
    } catch {
      // EventSource reconnects when the server is available again.
    } finally {
      if (stream.readyState !== EventSource.OPEN) schedulePoll(3500);
    }
  }
  stream.onerror = () => schedulePoll(2000);
  stream.onopen = () => clearTimeout(pollTimer);
}

async function startSync(mode) {
  if (!account.user) {
    openAuth("login");
    return;
  }
  if (syncBusy || syncStarting) return;
  syncStarting = true;
  updateSyncButtons();
  try {
    const result = await api(`/api/sync?mode=${mode}`, { method: "POST" });
    if (syncStarting && (result.started || result.state?.running)) showSyncState(result.state?.running ? result.state : { running: true });
  } catch (error) {
    toast(error.message, "error");
  } finally {
    syncStarting = false;
    updateSyncButtons();
  }
}

function disableSmartSearch() {
  jobs.smart = false;
  jobs.plan = null;
  $("btn-ai-search").setAttribute("aria-pressed", "false");
  $("smart-plan").classList.add("hidden");
}

function selectMode(mode) {
  jobs.mode = mode;
  $("mode-segmented").querySelectorAll("[data-mode]").forEach((button) => {
    const selected = button.dataset.mode === mode;
    button.classList.toggle("active", selected);
    button.setAttribute("aria-pressed", selected);
  });
}

function clearFilters() {
  clearTimeout(jobs.timer);
  $("filter-q").value = "";
  $("filter-platform").value = "";
  $("filter-hr").checked = false;
  $("filter-sort").value = "newest";
  selectMode("");
  disableSmartSearch();
  loadJobs();
  $("filter-q").focus();
}

const monogramColors = [
  ["#e6ece1", "#32523e"], ["#efe5d6", "#754d2e"], ["#e4eae8", "#375954"],
  ["#eee5e3", "#734a47"], ["#e8e7ef", "#4c4a70"], ["#ecead8", "#59552c"],
];

function companyMonogram(company) {
  const words = (company || "").match(/[\p{L}\p{N}]+/gu) || [];
  const letters = words.length > 1 ? words.slice(0, 2).map((word) => [...word][0]).join("") : [...(words[0] || "?")].slice(0, 2).join("");
  const shade = [...letters].reduce((sum, letter) => sum + letter.codePointAt(0), 0) % monogramColors.length;
  const [background, ink] = monogramColors[shade];
  return `<span class="monogram" style="--monogram-bg:${background};--monogram-ink:${ink}" aria-hidden="true">${esc(letters.toUpperCase())}</span>`;
}

function renderJobRow(job) {
  const location = job.location?.trim() || "";
  const mode = job.work_mode && job.work_mode.toLowerCase() !== location.toLowerCase() && !/^(unknown|unspecified)$/i.test(job.work_mode) ? job.work_mode : "";
  const date = formatDate(job.posted_at);
  const saved = Boolean(job.is_saved);
  const match = typeof job.match?.match_percent === "number" ? job.match.match_percent : null;
  return `<article class="job-row">
    <div class="job-role">${companyMonogram(job.company)}<div class="job-role-info">
      <button type="button" class="job-title" data-open-job="${esc(job.id)}">${esc(job.title || "Untitled role")}</button>
      <div class="job-subrow"><span class="job-company">${esc(job.company || "Company unspecified")}</span>
        ${match === null ? "" : `<span aria-hidden="true">·</span><span class="match-text">${match}% match</span>`}
        ${job.hr_emails?.length ? `<span title="Contact email available" aria-label="Contact email available">${svgIcon("mail")}</span>` : ""}
        ${job.is_active === 0 || job.is_active === false ? '<span class="pill">Closed</span>' : ""}
      </div>
    </div></div>
    <div class="job-location"><span>${esc(location || mode || "Location unspecified")}</span>${mode && location ? `<small>${esc(mode)}</small>` : ""}</div>
    <div class="job-date">${date ? `<time datetime="${esc(job.posted_at)}">${esc(date)}</time>` : "Unlisted"}</div>
    <button type="button" class="save-job" data-save-job="${esc(job.id)}" aria-pressed="${saved}" aria-label="Save job" title="${saved ? "Remove from saved jobs" : "Save job"}" ${pendingSaves.has(job.id) ? "disabled" : ""}>${svgIcon("bookmark")}</button>
  </article>`;
}

function emptyState(title, description = "", action = "") {
  return `<div class="empty-state"><strong>${esc(title)}</strong>${description ? `<p>${esc(description)}</p>` : ""}${action}</div>`;
}

function updatePagination(section, buttonId, shown, total, append, hasItems) {
  const more = shown < total && hasItems;
  $(`${section}-pagination`).classList.toggle("hidden", !more && !append);
  $(buttonId).classList.toggle("hidden", !more);
  $(`${section}-shown`).textContent = `${numbers.format(shown)} of ${numbers.format(total)} shown`;
}

async function loadJobs({ append = false } = {}) {
  if (tab !== "jobs" && tab !== "saved") return;
  if (tab === "saved" && !account.user) {
    clearTimeout(jobs.timer);
    jobs.request?.abort();
    $("jobs-meta").textContent = "Saved jobs";
    $("jobs-pagination").classList.add("hidden");
    $("smart-plan").classList.add("hidden");
    $("btn-reset-filters").classList.add("hidden");
    $("jobs-grid").innerHTML = signInPrompt("Sign in to view saved jobs", "Sign in to save jobs and review them here.");
    return;
  }
  clearTimeout(jobs.timer);
  jobs.request?.abort();
  const request = new AbortController();
  jobs.request = request;
  const filters = {
    q: $("filter-q").value.trim(), platform: $("filter-platform").value, work_mode: jobs.mode,
    has_hr: $("filter-hr").checked, sort: $("filter-sort").value, saved_only: tab === "saved",
  };
  const filtered = Boolean(filters.q || filters.platform || filters.work_mode || filters.has_hr || filters.sort !== "newest");
  const smart = jobs.smart && filters.q && !filters.saved_only;
  const grid = $("jobs-grid");
  const limit = 30;
  const offset = append ? jobs.count : 0;
  grid.setAttribute("aria-busy", "true");
  $("btn-load-more").disabled = true;
  $("btn-reset-filters").classList.toggle("hidden", !filtered);
  if (!append) {
    $("jobs-meta").textContent = "Loading roles…";
    $("jobs-pagination").classList.add("hidden");
    $("smart-plan").classList.add("hidden");
    grid.innerHTML = emptyState("Finding roles…");
  }
  let timed = null;
  try {
    // Hard timeout: smart search may legitimately take ~15s (LLM plan),
    // plain listing should answer in <2s - cap both instead of hanging.
    timed = withTimeout(request, smart ? 45000 : 20000);
    let result;
    if (smart) {
      const { q, ...options } = filters;
      const body = { ...options, limit, offset, query: q, provider: "auto" };
      if (jobs.plan) body.plan = jobs.plan;
      result = await api("/api/jobs/smart-search", jsonRequest("POST", body, timed.signal));
    } else {
      const params = new URLSearchParams({ ...filters, limit, offset });
      result = await api(`/api/jobs?${params}`, { signal: timed.signal });
    }
    if (request.signal.aborted) return;
    const sort = $("filter-sort");
    sort.options[1].disabled = !result.has_resume;
    sort.options[1].textContent = result.has_resume ? "Resume match" : "Resume match (add resume)";
    if (!result.has_resume && sort.value === "match") sort.value = "newest";
    jobs.plan = smart ? result.plan : null;
    jobs.count = offset + result.items.length;
    $("jobs-meta").textContent = formatCount(result.total, filters.saved_only ? "saved job" : "role");
    if (jobs.plan) {
      const description = [jobs.plan.keywords?.join(", "), !filters.work_mode && jobs.plan.work_mode].filter(Boolean).join(" · ");
      $("smart-plan").textContent = description ? `Smart search terms: ${description}` : "Smart search is on.";
      $("smart-plan").classList.remove("hidden");
    }
    if (jobs.count) {
      const markup = result.items.map(renderJobRow).join("");
      if (append) grid.insertAdjacentHTML("beforeend", markup);
      else grid.innerHTML = markup;
    } else if (filtered) {
      grid.innerHTML = emptyState("No matching roles", "Try a different search or clear the filters.", '<button type="button" class="text-btn" data-clear-jobs>Clear filters</button>');
    } else if (filters.saved_only) {
      grid.innerHTML = emptyState("No saved jobs yet", "Use the bookmark next to a role to save it here.", '<a class="btn btn-sm" href="#jobs">Browse roles</a>');
    } else {
      grid.innerHTML = emptyState("No roles in your feed yet", "Refresh the feed or add a job posting.");
    }
    updatePagination("jobs", "btn-load-more", jobs.count, result.total, append, result.items.length);
    if (append && result.items.length) grid.children[offset]?.querySelector("[data-open-job]")?.focus();
  } catch (error) {
    if (request.signal.aborted) return;
    const message = error?.name === "AbortError"
      ? "The server took too long to respond (it may be syncing or waking up). Try again."
      : error.message;
    if (append) toast(message, "error");
    else {
      jobs.count = 0;
      $("jobs-meta").textContent = "Roles unavailable";
      grid.innerHTML = emptyState("Couldn’t load roles", message, '<button type="button" class="btn btn-sm" data-retry-jobs>Try again</button>');
    }
  } finally {
    timed?.cancel();
    if (jobs.request === request) {
      grid.setAttribute("aria-busy", "false");
      $("btn-load-more").disabled = false;
    }
  }
}

function applySaveState(button, saved) {
  button.setAttribute("aria-pressed", saved);
  button.title = saved ? "Remove from saved jobs" : "Save job";
}

function setJobSaveButton(job) {
  const button = $("jm-save-job");
  button.classList.toggle("hidden", !job);
  if (!job) {
    delete button.dataset.saveJob;
    $("jm-save-status").textContent = "";
    return;
  }
  button.dataset.saveJob = job.id;
  button.innerHTML = svgIcon("bookmark");
  applySaveState(button, Boolean(job.is_saved));
  button.disabled = pendingSaves.has(job.id);
}

function saveButtonsFor(jobId) {
  return [...document.querySelectorAll("[data-save-job]")].filter((button) => button.dataset.saveJob === jobId);
}

function saveMessage(message, isError = false) {
  const feedback = $("jm-save-status");
  if ($("job-modal").open) {
    feedback.textContent = message;
    feedback.classList.toggle("is-error-text", isError);
  } else toast(message, isError ? "error" : "");
}

async function toggleSaved(button) {
  if (!account.user) {
    toast("Sign in to save jobs.");
    openAuth("login");
    return;
  }
  const id = button.dataset.saveJob;
  if (!id || pendingSaves.has(id)) return;
  const saved = button.getAttribute("aria-pressed") !== "true";
  pendingSaves.add(id);
  saveButtonsFor(id).forEach((control) => { control.disabled = true; });
  try {
    await api(`/api/jobs/${encodeURIComponent(id)}/saved`, jsonRequest("PUT", { saved }));
    saveButtonsFor(id).forEach((control) => applySaveState(control, saved));
    saveMessage(saved ? "Job saved." : "Job removed from saved jobs.");
    loadStats();
    if (tab === "saved" && !saved) {
      const index = [...$("jobs-grid").children].indexOf(button.closest(".job-row"));
      await loadJobs();
      if (index >= 0 && document.activeElement === document.body) {
        const controls = $("jobs-grid").querySelectorAll("[data-save-job]");
        (controls[Math.min(index, controls.length - 1)] || $("filter-q")).focus();
      }
    }
  } catch (error) {
    saveMessage(error.message, true);
  } finally {
    pendingSaves.delete(id);
    saveButtonsFor(id).forEach((control) => { control.disabled = false; });
  }
}

function renderSource(source) {
  const url = source.platform === "manual" ? "" : safeUrl(source.board_url);
  const title = `<span>${esc(source.name || source.slug)}</span>`;
  const labels = { ok: ["Synced", "good"], ok_304: ["Synced", "good"], not_modified: ["Synced", "good"], error: ["Error", "error"], gone: ["Unavailable", "error"], disabled: ["Disabled", ""] };
  const [status, tone] = labels[source.last_status] || [source.last_fetched_at ? "Checked" : "Pending", ""];
  const note = source.last_error || (source.last_fetched_at ? `Checked ${formatDate(source.last_fetched_at)}` : status);
  const syncing = pendingSites.has(String(source.id));
  return `<tr>
    <td>${url ? `<a class="source-name" href="${esc(url)}" target="_blank" rel="noopener noreferrer">${title}${svgIcon("external")}</a>` : `<span class="source-name">${title}</span>`}</td>
    <td>${esc(platformName(source.platform))}</td>
    <td><span class="source-status" title="${esc(note)}"><span class="status-dot${tone ? ` is-${tone}` : ""}" aria-hidden="true"></span>${status}</span></td>
    <td class="source-count">${numbers.format(source.job_count || 0)}</td>
    <td>${source.platform === "manual" ? "" : `<button class="btn btn-sm" type="button" data-sync-source="${source.id}" aria-label="Sync ${esc(source.name || source.slug)}" ${syncing ? "disabled" : ""}>${syncing ? "Syncing…" : "Sync"}</button>`}</td>
  </tr>`;
}

async function loadSources({ append = false } = {}) {
  if (tab !== "sources") return;
  clearTimeout(sources.timer);
  sources.request?.abort();
  const request = new AbortController();
  sources.request = request;
  const table = $("sources-table-wrap");
  const body = $("sources-tbody");
  const empty = $("sources-empty");
  const offset = append ? sources.count : 0;
  const platform = $("source-platform");
  const params = new URLSearchParams({ q: $("source-q").value.trim(), platform: platform.value, only_synced: $("source-only-synced").checked, limit: 40, offset });
  table.setAttribute("aria-busy", "true");
  $("btn-more-sources").disabled = true;
  if (!append) {
    $("sources-meta").textContent = "Loading sites…";
    $("sources-pagination").classList.add("hidden");
    empty.innerHTML = "";
  }
  try {
    const result = await api(`/api/sources?${params}`, { signal: request.signal });
    if (request.signal.aborted) return;
    const selected = platform.value;
    platform.replaceChildren(new Option("All platforms", ""), ...result.platform_counts.map((item) => new Option(platformName(item.platform), item.platform)));
    platform.value = selected;
    sources.count = offset + result.items.length;
    $("sources-meta").textContent = formatCount(result.total, "career site");
    table.classList.toggle("hidden", !sources.count);
    empty.innerHTML = sources.count ? "" : emptyState("No career sites found", "Change the search or filters, or add a career site.");
    const markup = result.items.map(renderSource).join("");
    if (append) body.insertAdjacentHTML("beforeend", markup);
    else body.innerHTML = markup;
    updatePagination("sources", "btn-more-sources", sources.count, result.total, append, result.items.length);
    if (append && result.items.length) body.rows[offset]?.querySelector("a, button")?.focus();
  } catch (error) {
    if (request.signal.aborted) return;
    if (append) toast(error.message, "error");
    else {
      sources.count = 0;
      table.classList.add("hidden");
      $("sources-meta").textContent = "Career sites unavailable";
      empty.innerHTML = emptyState("Couldn’t load career sites", error.message, '<button type="button" class="btn btn-sm" data-retry-sources>Try again</button>');
    }
  } finally {
    if (sources.request === request) {
      table.setAttribute("aria-busy", "false");
      $("btn-more-sources").disabled = false;
    }
  }
}

function sourceSyncNotice(result) {
  if (result.status === "ok") return `${formatCount(result.jobs_found || 0, "role")} found on the career site.`;
  if (result.status === "not_modified") return "Career site is up to date.";
  return result.error || "The career site could not be synced.";
}

async function syncSource(button) {
  const id = button.dataset.syncSource;
  if (pendingSites.has(id)) return;
  pendingSites.add(id);
  button.disabled = true;
  button.textContent = "Syncing…";
  try {
    const result = await api(`/api/sources/${id}/sync`, { method: "POST" });
    toast(sourceSyncNotice(result), ["error", "gone"].includes(result.status) ? "error" : "");
    loadStats();
    await loadSources();
  } catch (error) {
    toast(error.message, "error");
  } finally {
    pendingSites.delete(id);
    const current = $("sources-tbody").querySelector(`[data-sync-source="${id}"]`);
    if (current) {
      current.disabled = false;
      current.textContent = "Sync";
      if (current !== button && tab === "sources" && document.activeElement === document.body) current.focus();
    }
  }
}

function chooseAddType(type, focus = false) {
  $("manual-form").classList.toggle("hidden", type !== "job");
  $("site-form").classList.toggle("hidden", type !== "site");
  $("add-types").querySelectorAll("button").forEach((button) => {
    const selected = button.dataset.addType === type;
    button.classList.toggle("active", selected);
    button.setAttribute("aria-pressed", selected);
  });
  if (focus) $(type === "job" ? "mj-title" : "add-source-url").focus();
}

function formFeedback(id, message, isError = false) {
  $(id).textContent = message;
  $(id).classList.toggle("is-error", isError);
}

async function addJob(event) {
  event.preventDefault();
  if (!account.user) {
    openAuth("login");
    return;
  }
  const submit = $("btn-submit-manual");
  if (submit.disabled) return;
  const title = $("mj-title").value.trim();
  const description = $("mj-desc").value.trim();
  if (!title || !description) {
    formFeedback("mj-msg", "Enter a title and description.", true);
    $(title ? "mj-desc" : "mj-title").focus();
    return;
  }
  submit.disabled = true;
  formFeedback("mj-msg", "Adding job…");
  try {
    const result = await api("/api/jobs/manual", jsonRequest("POST", {
      title, description, company: $("mj-company").value.trim(), location: $("mj-location").value.trim(),
      apply_url: $("mj-apply").value.trim(), hr_email: $("mj-hr").value.trim(),
    }));
    $("manual-form").reset();
    formFeedback("mj-msg", "");
    const wasOpen = $("add-modal").open;
    if (wasOpen) $("add-modal").close();
    loadStats();
    refreshResults();
    if (wasOpen) openJob(result.id);
    else toast("Job posting added.");
  } catch (error) {
    formFeedback("mj-msg", error.message, true);
  } finally {
    submit.disabled = false;
  }
}

async function addSource(event) {
  event.preventDefault();
  if (!account.user) {
    openAuth("login");
    return;
  }
  const submit = $("btn-submit-source");
  if (submit.disabled) return;
  submit.disabled = true;
  formFeedback("add-source-msg", "Adding and checking the career site…");
  try {
    const { sync } = await api("/api/sources", jsonRequest("POST", { url: $("add-source-url").value.trim() }));
    $("site-form").reset();
    if (sync && ["ok", "not_modified"].includes(sync.status)) {
      formFeedback("add-source-msg", "");
      $("add-modal").close();
      toast(sourceSyncNotice(sync));
    } else formFeedback("add-source-msg", `Career site added. ${sourceSyncNotice(sync || {})}`, true);
    loadStats();
    refreshResults();
  } catch (error) {
    formFeedback("add-source-msg", error.message, true);
  } finally {
    submit.disabled = false;
  }
}

function signInPrompt(title, description) {
  return emptyState(title, description, '<button type="button" class="btn btn-sm" data-open-auth>Sign in</button>');
}

function setAuthMode(mode) {
  account.authMode = mode === "signup" ? "signup" : "login";
  const signup = account.authMode === "signup";
  $("auth-name-field").classList.toggle("hidden", !signup);
  $("auth-email-label").textContent = signup ? "Email" : "Email or username";
  $("auth-email").type = signup ? "email" : "text";
  $("auth-email").autocomplete = signup ? "email" : "username";
  $("auth-submit").textContent = signup ? "Create account" : "Sign in";
  $("auth-password").autocomplete = signup ? "new-password" : "current-password";
  $("auth-types").querySelectorAll("[data-auth-mode]").forEach((button) => {
    const selected = button.dataset.authMode === account.authMode;
    button.classList.toggle("active", selected);
    button.setAttribute("aria-pressed", selected);
  });
  const message = $("auth-msg");
  message.textContent = "";
  message.classList.remove("is-error-text");
}

function updateAccountUI() {
  const user = account.user;
  const isAdmin = Boolean(user?.is_admin);
  $("account-label").textContent = user ? (user.name || user.email) : "Sign in";
  $("btn-account").title = user ? `Signed in as ${user.email}` : "Sign in or create an account";
  $("auth-signed-out").classList.toggle("hidden", Boolean(user));
  $("auth-signed-in").classList.toggle("hidden", !user);
  $("auth-who").textContent = user
    ? `Signed in as ${user.name ? `${user.name} · ` : ""}${user.email}`
    : "";
  $("resume-signin-prompt")?.classList.toggle("hidden", Boolean(user));
  $("resume-upload-panel")?.classList.toggle("hidden", !user);
  $("admin-providers-panel")?.classList.toggle("hidden", !isAdmin);
  $("btn-fast-sync")?.classList.toggle("hidden", !isAdmin || (tab !== "jobs" && tab !== "sources"));
  $("btn-deep-sync")?.classList.toggle("hidden", !isAdmin);
  $("btn-add-modal")?.classList.toggle("hidden", ["resume", "applications", "alerts"].includes(tab) || (tab === "sources" && !isAdmin));
  if (typeof updateApplicationButton === "function" && $("job-modal").open) updateApplicationButton();
}

function openAuth(mode = "login") {
  setAuthMode(mode);
  updateAccountUI();
  const dialog = $("auth-modal");
  if (!dialog.open) dialog.showModal();
  if (!account.user) $("auth-email").focus();
}

async function loadAccount() {
  try {
    const data = await api("/api/auth/me");
    account.user = data.user;
  } catch {
    account.user = null;
  }
  updateAccountUI();
  if (account.user) initSyncStream();
  if (tab === "applications" || tab === "alerts") refreshResults();
}

async function submitAuth(event) {
  event.preventDefault();
  const signup = account.authMode === "signup";
  const payload = {
    email: $("auth-email").value.trim(),
    password: $("auth-password").value,
    name: signup ? $("auth-name").value.trim() : "",
  };
  const submit = $("auth-submit");
  const message = $("auth-msg");
  submit.disabled = true;
  message.textContent = "";
  message.classList.remove("is-error-text");
  try {
    const data = await api(signup ? "/api/auth/signup" : "/api/auth/login", jsonRequest("POST", payload));
    account.user = data.user;
    updateAccountUI();
    initSyncStream();
    $("auth-modal").close();
    $("auth-password").value = "";
    toast(signup ? "Account created." : `Welcome back, ${data.user.name || data.user.email}.`);
    await loadStats();
    if (tab === "resume") loadResume();
    refreshResults();
  } catch (error) {
    message.textContent = error.message;
    message.classList.add("is-error-text");
  } finally {
    submit.disabled = false;
  }
}

async function signOut() {
  try {
    await api("/api/auth/logout", { method: "POST" });
  } catch (error) {
    toast(error.message, "error");
    return;
  }
  account.user = null;
  if (typeof resumeState !== "undefined") {
    resumeState.base = null;
    resumeState.editingBase = false;
    resumeState.tailored = null;
    if (typeof renderBaseResume === "function") renderBaseResume();
  }
  if ($("providers-list")) $("providers-list").innerHTML = "";
  updateAccountUI();
  syncEventSource?.close();
  syncEventSource = null;
  syncStreamStarted = false;
  clearTimeout(pollTimer);
  $("auth-modal").close();
  toast("Signed out.");
  loadStats();
  refreshResults();
}

function searchFilterSummary(item) {
  return [item.query && `“${item.query}”`, item.platform && platformName(item.platform), item.work_mode]
    .filter(Boolean).join(" · ") || "All new roles";
}

function renderSavedSearches() {
  const container = $("saved-searches-list");
  if (!account.user) {
    container.innerHTML = signInPrompt("Sign in to save searches", "Saved searches power your alerts.");
    return;
  }
  if (!alerts.searches.length) {
    container.innerHTML = emptyState("No saved searches yet", "Add keywords below and JobHunter will watch for new matches.");
    return;
  }
  container.innerHTML = alerts.searches.map((item) => `
    <div class="saved-search-row">
      <div>
        <strong>${esc(item.name || item.query || "Saved search")}</strong>
        <div class="muted">${esc(searchFilterSummary(item))}</div>
      </div>
      <div class="inline-actions">
        <button type="button" class="btn btn-sm" data-view-search="${esc(item.query)}" data-view-platform="${esc(item.platform)}" data-view-mode="${esc(item.work_mode)}" data-view-hr="${item.has_hr ? "1" : ""}">View jobs</button>
        <button type="button" class="text-btn" data-delete-search="${item.id}" aria-label="Delete saved search">Remove</button>
      </div>
    </div>
  `).join("");
}

function formatDateTime(value) {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  return date.toLocaleString(undefined, { day: "numeric", month: "short", hour: "numeric", minute: "2-digit" });
}

function renderNotifications() {
  const container = $("notifications-list");
  if (!account.user) {
    container.innerHTML = signInPrompt("Sign in to see alerts", "Notifications are generated from your saved searches.");
    return;
  }
  if (!alerts.notifications.length) {
    container.innerHTML = emptyState("No notifications yet", "New matches for your saved searches will appear here.");
    return;
  }
  container.innerHTML = alerts.notifications.map((item) => `
    <button type="button" class="notification-row${item.read_at ? "" : " is-unread"}" data-notification-id="${item.id}" data-notification-search="${item.search_id || ""}">
      <span class="notification-dot" aria-hidden="true"></span>
      <span class="notification-copy">
        <strong>${esc(item.title)}</strong>
        <small>${esc(formatDateTime(item.created_at))}</small>
      </span>
    </button>
  `).join("");
}

async function loadAlerts() {
  if (tab !== "alerts") return;
  alerts.request?.abort();
  const request = new AbortController();
  alerts.request = request;
  if (!account.user) {
    alerts.searches = [];
    alerts.notifications = [];
    renderSavedSearches();
    renderNotifications();
    return;
  }
  try {
    const [searches, notifications] = await Promise.all([
      api("/api/saved-searches", { signal: request.signal }),
      api("/api/notifications", { signal: request.signal }),
    ]);
    if (request.signal.aborted) return;
    alerts.searches = searches.items || [];
    alerts.notifications = notifications.items || [];
    renderSavedSearches();
    renderNotifications();
    $("nav-alert-count").textContent = numbers.format(notifications.unread || 0);
    $("nav-alert-count").classList.toggle("hidden", !notifications.unread);
  } catch (error) {
    if (request.signal.aborted) return;
    $("saved-searches-list").innerHTML = emptyState("Couldn’t load saved searches", error.message);
    $("notifications-list").innerHTML = "";
  }
}

async function addSavedSearch(event) {
  event.preventDefault();
  if (!account.user) {
    openAuth("login");
    return;
  }
  const submit = $("saved-search-form").querySelector('button[type="submit"]');
  if (submit.disabled) return;
  submit.disabled = true;
  const message = $("ss-msg");
  message.textContent = "";
  message.classList.remove("is-error-text");
  try {
    await api("/api/saved-searches", jsonRequest("POST", {
      name: $("ss-name").value.trim(),
      query: $("ss-query").value.trim(),
      platform: $("ss-platform").value,
      work_mode: $("ss-work-mode").value,
      has_hr: $("ss-has-hr").checked,
    }));
    $("saved-search-form").reset();
    toast("Saved search created.");
    await loadAlerts();
    loadStats();
  } catch (error) {
    message.textContent = error.message;
    message.classList.add("is-error-text");
  } finally {
    submit.disabled = false;
  }
}

async function deleteSavedSearch(id, button) {
  const key = `delete-saved-search:${id}`;
  if (pendingActions.has(key)) return;
  pendingActions.add(key);
  if (button) button.disabled = true;
  try {
    await api(`/api/saved-searches/${encodeURIComponent(id)}`, { method: "DELETE" });
    toast("Saved search removed.");
    await loadAlerts();
    loadStats();
  } catch (error) {
    toast(error.message, "error");
  } finally {
    pendingActions.delete(key);
    if (button) button.disabled = false;
  }
}

function viewSavedSearch(query, platform, mode, hasHr) {
  $("filter-q").value = query || "";
  $("filter-platform").value = platform || "";
  $("filter-hr").checked = Boolean(hasHr);
  selectMode(mode || "");
  disableSmartSearch();
  const alreadyOnJobs = tab === "jobs";
  switchTab("jobs");
  if (alreadyOnJobs) loadJobs();
}

async function openNotification(item) {
  if (!item) return;
  if (!item.read_at) {
    try {
      await api("/api/notifications/read", jsonRequest("POST", { ids: [item.id] }));
      item.read_at = new Date().toISOString();
      renderNotifications();
      loadStats();
    } catch {
      // The saved search is still useful even if marking read fails.
    }
  }
  const search = alerts.searches.find((entry) => String(entry.id) === String(item.search_id));
  viewSavedSearch(search?.query || "", search?.platform || "", search?.work_mode || "", search?.has_hr);
}

async function markAllNotificationsRead() {
  try {
    await api("/api/notifications/read", jsonRequest("POST", {}));
    alerts.notifications.forEach((item) => { item.read_at ||= new Date().toISOString(); });
    renderNotifications();
    loadStats();
    toast("Notifications marked read.");
  } catch (error) {
    toast(error.message, "error");
  }
}

const applicationStatuses = {
  prepared: "Prepared", applied: "Applied", interview: "Interview",
  offer: "Offer", rejected: "Rejected", withdrawn: "Withdrawn",
};

function renderApplications() {
  const container = $("applications-list");
  if (!account.user) {
    container.innerHTML = signInPrompt("Sign in to track applications", "Your application pipeline is stored per account.");
    return;
  }
  const status = $("application-status-filter").value;
  const items = status ? applicationsState.items.filter((item) => item.status === status) : applicationsState.items;
  $("applications-meta").textContent = items.length
    ? `${formatCount(items.length, "application")} tracked`
    : "Your applications";
  if (!items.length) {
    container.innerHTML = applicationsState.items.length
      ? emptyState("No applications with this status", "Choose another status to see more.")
      : emptyState("No applications yet", "Open a role and choose “Mark applied” to start tracking it.", '<a class="btn btn-sm" href="#jobs">Browse roles</a>');
    return;
  }
  container.innerHTML = items.map((item) => {
    const openable = item.title && item.job_id;
    return `<article class="application-row">
      <div class="application-main">
        ${openable
          ? `<button type="button" class="job-title" data-open-job="${esc(item.job_id)}">${esc(item.title)}</button>`
          : `<strong>${esc(item.job_id)}</strong>`}
        <div class="job-subrow">
          <span>${esc(item.company || "Company unavailable")}</span>
          ${item.location ? `<span aria-hidden="true">·</span><span>${esc(item.location)}</span>` : ""}
          ${item.platform ? `<span aria-hidden="true">·</span><span>${esc(platformName(item.platform))}</span>` : ""}
        </div>
      </div>
      <div class="application-date muted">${item.applied_at ? `Applied ${formatDate(item.applied_at)}` : `Updated ${formatDate(item.updated_at)}`}</div>
      <label class="visually-hidden" for="app-status-${item.id}">Application status</label>
      <select id="app-status-${item.id}" class="select application-status" data-application-status="${esc(item.job_id)}">
        ${Object.entries(applicationStatuses).map(([value, label]) => `<option value="${value}"${value === item.status ? " selected" : ""}>${label}</option>`).join("")}
      </select>
      <button type="button" class="text-btn" data-delete-application="${item.id}">Remove</button>
    </article>`;
  }).join("");
}

async function loadApplications() {
  if (tab !== "applications") return;
  applicationsState.request?.abort();
  const request = new AbortController();
  applicationsState.request = request;
  if (!account.user) {
    applicationsState.items = [];
    renderApplications();
    return;
  }
  try {
    const data = await api("/api/applications", { signal: request.signal });
    if (request.signal.aborted) return;
    applicationsState.items = data.items || [];
    renderApplications();
  } catch (error) {
    if (request.signal.aborted) return;
    $("applications-list").innerHTML = emptyState("Couldn’t load applications", error.message);
  }
}

async function updateApplicationStatus(select) {
  const jobId = select.dataset.applicationStatus;
  const key = `update-application:${jobId}`;
  if (pendingActions.has(key)) return;
  pendingActions.add(key);
  select.disabled = true;
  try {
    await api("/api/applications", jsonRequest("POST", {
      job_id: jobId,
      status: select.value,
    }));
    toast("Application updated.");
    await loadApplications();
    loadStats();
  } catch (error) {
    toast(error.message, "error");
    await loadApplications();
  } finally {
    pendingActions.delete(key);
    select.disabled = false;
  }
}

async function deleteApplication(id, button) {
  const key = `delete-application:${id}`;
  if (pendingActions.has(key)) return;
  pendingActions.add(key);
  if (button) button.disabled = true;
  try {
    await api(`/api/applications/${encodeURIComponent(id)}`, { method: "DELETE" });
    toast("Application removed.");
    await loadApplications();
    loadStats();
  } catch (error) {
    toast(error.message, "error");
  } finally {
    pendingActions.delete(key);
    if (button) button.disabled = false;
  }
}

function initApp() {
  document.querySelectorAll("[data-icon]").forEach((element) => { element.innerHTML = svgIcon(element.dataset.icon); });
  Object.entries(platforms).sort((a, b) => a[1].localeCompare(b[1])).forEach(([key, title]) => {
    $("filter-platform").add(new Option(title, key));
    $("ss-platform").add(new Option(title, key));
  });
  initResume();
  document.querySelectorAll(".main-nav a, .brand").forEach((link) => {
    link.addEventListener("click", (event) => {
      if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
      event.preventDefault();
      switchTab(link.dataset.tab || "jobs");
    });
  });
  window.addEventListener("hashchange", () => showTab(readTab(), true));
  window.addEventListener("popstate", () => showTab(readTab(), true));
  $("filter-q").addEventListener("input", () => {
    clearTimeout(jobs.timer);
    jobs.request?.abort();
    $("btn-load-more").classList.add("hidden");
    disableSmartSearch();
    jobs.timer = setTimeout(loadJobs, 240);
  });
  $("job-search").addEventListener("submit", (event) => {
    event.preventDefault();
    loadJobs();
  });
  $("btn-ai-search").addEventListener("click", () => {
    if (!$("filter-q").value.trim()) {
      $("filter-q").focus();
      toast("Enter what you’re looking for first.");
      return;
    }
    jobs.smart = !jobs.smart;
    jobs.plan = null;
    $("btn-ai-search").setAttribute("aria-pressed", jobs.smart);
    if (jobs.smart && !$("filter-sort").options[1].disabled) $("filter-sort").value = "match";
    loadJobs();
  });
  $("mode-segmented").addEventListener("click", (event) => {
    const button = event.target.closest("[data-mode]");
    if (!button || button.dataset.mode === jobs.mode) return;
    selectMode(button.dataset.mode);
    loadJobs();
  });
  for (const id of ["filter-hr", "filter-platform", "filter-sort"]) $(id).addEventListener("change", () => loadJobs());
  $("btn-reset-filters").addEventListener("click", clearFilters);
  $("btn-load-more").addEventListener("click", () => loadJobs({ append: true }));
  $("btn-more-sources").addEventListener("click", () => loadSources({ append: true }));
  $("source-search").addEventListener("submit", (event) => { event.preventDefault(); loadSources(); });
  $("source-q").addEventListener("input", () => {
    clearTimeout(sources.timer);
    sources.request?.abort();
    $("btn-more-sources").classList.add("hidden");
    sources.timer = setTimeout(loadSources, 240);
  });
  for (const id of ["source-platform", "source-only-synced"]) $(id).addEventListener("change", () => loadSources());
  $("btn-fast-sync").addEventListener("click", () => startSync("fast"));
  $("btn-deep-sync").addEventListener("click", () => startSync("deep"));
  $("btn-add-modal").addEventListener("click", () => {
    const type = tab === "sources" ? "site" : "job";
    chooseAddType(type);
    $("add-modal").showModal();
    chooseAddType(type, true);
  });
  $("am-close").addEventListener("click", () => $("add-modal").close());
  $("add-types").addEventListener("click", (event) => {
    const button = event.target.closest("[data-add-type]");
    if (button) chooseAddType(button.dataset.addType, true);
  });
  $("manual-form").addEventListener("submit", addJob);
  $("site-form").addEventListener("submit", addSource);
  $("btn-account").addEventListener("click", () => openAuth("login"));
  $("auth-close").addEventListener("click", () => $("auth-modal").close());
  $("auth-types").addEventListener("click", (event) => {
    const button = event.target.closest("[data-auth-mode]");
    if (button) setAuthMode(button.dataset.authMode);
  });
  $("auth-form").addEventListener("submit", submitAuth);
  $("btn-sign-out").addEventListener("click", signOut);
  $("btn-mark-all-read").addEventListener("click", markAllNotificationsRead);
  $("saved-search-form").addEventListener("submit", addSavedSearch);
  $("application-status-filter").addEventListener("change", renderApplications);
  document.addEventListener("change", (event) => {
    const select = event.target.closest("[data-application-status]");
    if (select) updateApplicationStatus(select);
  });
  document.addEventListener("click", (event) => {
    const button = event.target.closest("[data-save-job], [data-open-job], [data-clear-jobs], [data-retry-jobs], [data-sync-source], [data-retry-sources], [data-delete-search], [data-delete-application], [data-notification-id], [data-open-auth], [data-view-search]");
    if (!button || button.disabled) return;
    if (button.hasAttribute("data-save-job")) toggleSaved(button);
    else if (button.hasAttribute("data-open-job")) openJob(button.dataset.openJob);
    else if (button.hasAttribute("data-clear-jobs")) clearFilters();
    else if (button.hasAttribute("data-retry-jobs")) loadJobs();
    else if (button.hasAttribute("data-sync-source")) syncSource(button);
    else if (button.hasAttribute("data-delete-search")) deleteSavedSearch(button.dataset.deleteSearch, button);
    else if (button.hasAttribute("data-delete-application")) deleteApplication(button.dataset.deleteApplication, button);
    else if (button.hasAttribute("data-open-auth")) openAuth("login");
    else if (button.hasAttribute("data-view-search")) viewSavedSearch(button.dataset.viewSearch, button.dataset.viewPlatform, button.dataset.viewMode, button.dataset.viewHr);
    else if (button.hasAttribute("data-notification-id")) {
      openNotification(alerts.notifications.find((item) => String(item.id) === button.dataset.notificationId));
    } else loadSources();
  });
  showTab(readTab());
  loadStats();
  loadAccount();
  initSyncStream();
}

initApp();
