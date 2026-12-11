"""FastAPI server for the JobHunter job board and resume workspace."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from collections.abc import Callable
from contextlib import asynccontextmanager, suppress
from typing import Any

from datetime import datetime, timedelta, timezone
import httpx
from fastapi import FastAPI, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.exceptions import HTTPException as StarletteHTTPException

import accounts
import auth_jwt
import db as _db
import time
from connectors import detect_source_from_url, enrich_job_detail, is_web_url
from db import BASE_DIR, bulk_upsert_jobs, get_conn, init_db, utc_iso
from extractors import (
    compute_content_hash,
    extract_experience,
    extract_hr_emails,
    extract_salary,
    extract_skills,
    infer_work_mode,
    parse_experience_years,
)
from llm_tailor import (
    _normalize_resume,
    build_local_matcher,
    expand_search_query,
    extract_text_from_upload,
    get_configured_providers,
    parse_resume_to_json,
    tailor_resume_for_job,
)
from sync_engine import (
    daily_scheduler_loop,
    get_sync_interval_seconds,
    get_sync_state,
    start_sync,
    stop_sync,
    subscribe_sync_events,
    sync_single_source,
)

STATIC_DIR = BASE_DIR / "static"
_MATCH_SORT_CANDIDATES = 1000
logger = logging.getLogger(__name__)
MAX_RESUME_BYTES = 10 * 1024 * 1024
MAX_RESUME_TEXT_CHARS = 1_000_000


def _parse_env_value(raw_value: str) -> str:
    """Parse the right-hand side of a .env assignment.

    Matching single/double quotes are stripped (only when paired); an inline
    comment is removed for unquoted values only, and only when the ``#`` is
    preceded by whitespace — a ``#`` inside quotes is kept verbatim.
    """
    v = raw_value.strip()
    if len(v) >= 2 and v[0] in ("'", '"'):
        closing = v.find(v[0], 1)
        if closing != -1:
            rest = v[closing + 1 :].strip()
            if not rest or rest.startswith("#"):
                return v[1:closing]
            # Trailing non-comment text after the closing quote: fall through
            # and treat the whole value as unquoted.
        else:
            # Unpaired quote: not a quoted value, treat as unquoted below.
            pass
    # Unquoted value: strip an inline comment introduced by whitespace + '#'.
    for idx, char in enumerate(v):
        if char == "#" and idx > 0 and v[idx - 1] in (" ", "\t"):
            v = v[:idx].rstrip()
            break
    return v.strip()


def _load_env_sources() -> None:
    """Load keys from job-hunter/.env and Windows User registry if unset."""
    env_file = BASE_DIR / ".env"
    if env_file.exists():
        for raw_line in env_file.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            if line.startswith("export ") or line.startswith("export\t"):
                line = line[len("export") :].lstrip()
            k, _, v = line.partition("=")
            k = k.strip()
            if k.startswith("export "):
                k = k[len("export") :].strip()
            v = _parse_env_value(v)
            if k and v and not os.environ.get(k):
                os.environ[k] = v

    if os.name != "nt":
        return
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Environment") as key:
            for name in ("GROQ_API_KEY", "OPENROUTER_API_KEY", "OPENROUTER_API_KEYS", "GEMINI_API_KEY", "OPENAI_API_KEY", "OPENROUTER_MODEL", "OPENAI_MODEL", "JWT_SECRET_KEY"):
                if os.environ.get(name):
                    continue
                try:
                    val, _ = winreg.QueryValueEx(key, name)
                    if val:
                        os.environ[name] = str(val)
                except FileNotFoundError:
                    pass
    except Exception:
        pass


@asynccontextmanager
async def lifespan(_app: FastAPI):
    _load_env_sources()
    init_db()
    admin_user = os.environ.get("JH_ADMIN_USERNAME", "").strip()
    admin_pass = os.environ.get("JH_ADMIN_PASSWORD", "")
    if admin_user and admin_pass:
        conn = get_conn()
        try:
            accounts.ensure_admin_account(conn, admin_user, admin_pass, os.environ.get("JH_ADMIN_NAME", "Admin"))
        finally:
            conn.close()
    scheduler = asyncio.create_task(daily_scheduler_loop())
    try:
        yield
    finally:
        scheduler.cancel()
        with suppress(asyncio.CancelledError):
            await scheduler
        await stop_sync()


app = FastAPI(title="JobHunter", lifespan=lifespan)


def _cors_origins() -> list[str]:
    """Cross-origin allowlist from CORS_ORIGINS (comma-separated).

    Empty (default) = no CORS: the Vercel frontend proxies /api/* to
    this backend via Next rewrites, so browsers stay same-origin.
    Set it only for direct cross-origin calls (then also set
    JWT_COOKIE_SAMESITE=none so cookies are sent cross-site).
    """
    raw = os.environ.get("CORS_ORIGINS", "")
    return [origin.strip() for origin in raw.split(",") if origin.strip()]


_cors_allowed = _cors_origins()
app.add_middleware(GZipMiddleware, minimum_size=1024)
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_allowed,
    allow_credentials=bool(_cors_allowed),
    allow_methods=["*"],
    allow_headers=["*"],
)

STATIC_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.middleware("http")
async def _security_headers_middleware(request: Request, call_next):
    # Production hardening: hide the interactive API docs/schema when
    # JH_DISABLE_DOCS=true (preset in render.yaml). Read per-request so
    # the .env loaded at startup is honored, not just process env.
    if os.environ.get("JH_DISABLE_DOCS", "").lower() in ("1", "true", "yes", "on") and (
        request.url.path in ("/docs", "/redoc", "/openapi.json")
    ):
        return JSONResponse(status_code=404, content={"detail": "Not Found"})
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "same-origin"
    if request.url.path.startswith("/static/"):
        # Repeat visits shouldn't re-download CSS/JS; ETags still
        # revalidate promptly after the short max-age.
        response.headers["Cache-Control"] = "public, max-age=300"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; script-src 'self'; "
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
        "font-src 'self' https://fonts.gstatic.com; "
        "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'"
    )
    return response


@app.exception_handler(StarletteHTTPException)
async def _http_exception_handler(request: Request, exc: StarletteHTTPException):
    """API clients always get JSON errors (never Starlette's HTML pages)."""
    if request.url.path.startswith("/api/"):
        return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})


@app.exception_handler(Exception)
async def _unhandled_exception_handler(request: Request, exc: Exception):
    logger.exception("Unhandled error on %s %s", request.method, request.url.path)
    return JSONResponse(status_code=500, content={"detail": "Internal server error"})


class AddSourceBody(BaseModel):
    url: str = Field(max_length=2048)
    name: str | None = Field(default=None, max_length=200)


class ManualJobBody(BaseModel):
    title: str = Field(max_length=300)
    company: str = Field(default="", max_length=200)
    apply_url: str = Field(default="", max_length=2048)
    location: str = Field(default="", max_length=300)
    salary: str = Field(default="", max_length=120)
    hr_email: str = Field(default="", max_length=254)
    description: str = Field(max_length=200_000)


class TailorBody(BaseModel):
    provider: str = "auto"
    fresh: bool = False
    resume_id: int | None = None


class SaveCvBody(BaseModel):
    tailored_cv: dict[str, Any]
    resume_id: int | None = None
    cover_letter: str | None = None
    hr_email_subject: str | None = None
    hr_email_body: str | None = None


class SaveKeysBody(BaseModel):
    groq_api_key: str | None = None
    openrouter_api_keys: str | None = None
    gemini_api_key: str | None = None
    openai_api_key: str | None = None


class AuthBody(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=1024)
    name: str = Field(default="", max_length=120)


class SavedSearchBody(BaseModel):
    name: str = ""
    query: str = ""
    platform: str = ""
    work_mode: str = ""
    has_hr: bool = False


class ApplicationBody(BaseModel):
    job_id: str
    status: str = "prepared"
    notes: str | None = None
    resume_id: int | None = None


class ApplyBody(BaseModel):
    status: str = "applied"
    notes: str | None = None
    resume_id: int | None = None


class NotificationsReadBody(BaseModel):
    ids: list[int] | None = Field(default=None, max_length=500)


class SmartSearchPlan(BaseModel):
    query: str
    keywords: list[str] = Field(max_length=6)
    work_mode: str = ""
    intent_summary: str = ""
    provider_used: str = ""


class SmartSearchBody(BaseModel):
    query: str
    provider: str = "auto"
    has_hr: bool = False
    platform: str = ""
    work_mode: str = ""
    role: str = ""
    location: str = ""
    experience: str = ""
    sort: str = "match"
    saved_only: bool = False
    limit: int = Field(48, ge=1, le=200)
    offset: int = Field(0, ge=0)
    plan: SmartSearchPlan | None = None
    max_age_days: int = Field(30, ge=1, le=365)


class SaveJobBody(BaseModel):
    saved: bool


def _get_latest_resume(
    conn, user_id: int | None = None, *, include_raw: bool = False
) -> dict[str, Any] | None:
    if user_id is None:
        return None
    # Most callers only need id + parsed_json. Selecting * also drags the
    # (potentially 100KB) raw_text column into every job-list request.
    cols = "*" if include_raw else "id, filename, parsed_json, updated_at, user_id"
    row = conn.execute(
        f"SELECT {cols} FROM resumes WHERE user_id = ? ORDER BY id DESC LIMIT 1",
        (user_id,),
    ).fetchone()
    if not row:
        return None
    d = dict(row)
    d["parsed"] = json.loads(d["parsed_json"])
    return d


def _mask_provider_used(provider_used: str | None, *, is_admin: bool = False) -> str:
    value = str(provider_used or "")
    if not value or is_admin or value.startswith("local"):
        return value
    return "ai"


def _load_resume_parsed(user_id: int | None) -> dict[str, Any] | None:
    conn = get_conn()
    try:
        resume = _get_latest_resume(conn, user_id)
        return resume["parsed"] if resume else None
    finally:
        conn.close()


def _jwt_token(request: Request) -> str:
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[len("bearer "):].strip()
    return request.cookies.get(auth_jwt._ACCESS_TOKEN_COOKIE, "")


# Sentinel distinguishing "not yet resolved this request" from a cached
# anonymous result (None), so _require_user + _user_id in one request
# share a single resolution (and a single DB connection).
_CURRENT_USER_UNSET = object()


def _current_user(request: Request) -> dict[str, Any] | None:
    state = getattr(request, "state", None)
    if state is not None:
        cached = getattr(state, "_current_user_cache", _CURRENT_USER_UNSET)
        if cached is not _CURRENT_USER_UNSET:
            return cached
    user: dict[str, Any] | None = None
    # JWT only (access_token cookie / Bearer header); the legacy
    # cookie-session fallback has been removed.
    jwt_tok = _jwt_token(request)
    if jwt_tok:
        payload = auth_jwt.decode_token(jwt_tok)
        if payload and payload.get("type") == "access":
            try:
                user_id = int(payload["sub"])
            except (KeyError, TypeError, ValueError):
                user_id = None
            if user_id is not None:
                conn = get_conn()
                try:
                    row = conn.execute(
                        "SELECT id, email, name, created_at, is_admin FROM users WHERE id = ?", (user_id,)
                    ).fetchone()
                finally:
                    conn.close()
                if row:
                    user = accounts.public_user(row)
    if state is not None:
        with suppress(Exception):
            state._current_user_cache = user
    return user


def _user_id(request: Request) -> int | None:
    user = _current_user(request)
    return user["id"] if user else None


def _require_user(request: Request) -> dict[str, Any]:
    user = _current_user(request)
    if not user:
        raise HTTPException(status_code=401, detail="Sign in to continue")
    return user


def _require_admin(request: Request) -> dict[str, Any]:
    """Gate global/credential endpoints: LLM keys and stale-job cleanup
    affect every tenant, so any signed-in user must not reach them. The
    first account on an install is admin (see accounts.ensure_schema)."""
    user = _require_user(request)
    if not user.get("is_admin"):
        raise HTTPException(status_code=403, detail="Admin access required")
    return user


def _loads_str_list(value: Any) -> list[Any]:
    """Parse a JSON list column, tolerating legacy/corrupt values."""
    if isinstance(value, list):
        return value
    if not value:
        return []
    try:
        parsed = json.loads(value)
    except (TypeError, ValueError):
        return []
    return parsed if isinstance(parsed, list) else []


def _serialize_job_row(
    row: Any,
    matcher: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    include_desc: bool = False,
) -> dict[str, Any]:
    d = dict(row)
    # Internal bookkeeping columns must not leak to API clients (fetched_at
    # is kept: the frontend may display it).
    for _internal in ("content_hash", "source_id", "is_active"):
        d.pop(_internal, None)
    d["is_saved"] = bool(d.get("is_saved"))
    d.pop("match_score", None)
    if d["platform"] == "manual" and d["apply_url"] == "https://localhost/manual":
        d["apply_url"] = d["source_url"] = ""
    # Parse JSON fields once for efficiency
    hr_emails = _loads_str_list(d.pop("hr_emails", "[]"))
    skills = _loads_str_list(d.pop("skills_json", "[]"))
    desc = d.pop("description", "") or ""
    # Build the item dict with precomputed values
    item: dict[str, Any] = {
        **d,
        "hr_emails": hr_emails,
        "skills": skills,
        "excerpt": desc[:260] + ("..." if len(desc) > 260 else ""),
    }
    if include_desc:
        item["description"] = desc
    if matcher:
        # Reuse the already-parsed skill list instead of re-serializing JSON.
        item["match"] = matcher({"title": d["title"], "skills": skills, "description": desc})
    return item


def _fts_expression(terms: list[str], operator: str, limit: int) -> str:
    quoted = []
    for term in terms:
        if any(char.isalnum() for char in term):
            escaped = term.replace('"', '""')
            # Avoid 1-2 char prefix wildcards (e.g. "ai"* matching air/aim/etc.)
            # which force huge FTS5 posting-list scans on small VMs.
            suffix = "*" if len(escaped) >= 3 else ""
            quoted.append(f'"{escaped}"{suffix}')
            if len(quoted) == limit:
                break
    return f" {operator} ".join(quoted)


def _escape_like(value: str) -> str:
    """Escape SQL LIKE wildcards using the '!' escape character."""
    return value.replace("!", "!!").replace("%", "!%").replace("_", "!_")


_REMOTE_MODE_MAP = {
    "remote": "Remote",
    "hybrid": "Hybrid",
    "on-site": "On-site",
    "onsite": "On-site",
    "on site": "On-site",
}


def _normalize_remote_mode(value: str) -> str:
    return _REMOTE_MODE_MAP.get(value.strip().casefold(), "")


_ROLE_PATTERNS: dict[str, re.Pattern[str]] = {
    "ai_ml": re.compile(r"\b(?:ai|ml|machine\s+learning|deep\s+learning|llm|genai|nlp|computer\s+vision|artificial\s+intelligence|data\s+scient\w*)\b", re.I),
    "backend": re.compile(r"\b(?:back[- ]?end|server[- ]?side|api\s+engineer|distributed\s+systems|microservices|golang|python\s+(?:engineer|developer)|java\s+(?:engineer|developer)|rust\s+(?:engineer|developer)|node\.?js)\b", re.I),
    "frontend": re.compile(r"\b(?:front[- ]?end|ui\s+engineer|react|angular|vue|next\.?js|web\s+ui)\b", re.I),
    "fullstack": re.compile(r"\b(?:full[- ]?stack|software\s+engineer|software\s+developer|sde)\b", re.I),
    "mobile": re.compile(r"\b(?:android|ios|mobile|kotlin|swift|flutter|react\s+native)\b", re.I),
    "devops": re.compile(r"\b(?:devops|sre|site\s+reliability|platform\s+engineer|cloud\s+engineer|infrastructure|kubernetes|devsecops)\b", re.I),
    "data": re.compile(r"\b(?:data\s+engineer|data\s+analyst|analytics\s+engineer|bi\s+engineer|etl|spark|snowflake|data\s+platform)\b", re.I),
    "security": re.compile(r"\b(?:security|appsec|infosec|cyber|soc\s+analyst|penetration|threat)\b", re.I),
    "product": re.compile(r"\b(?:product\s+manager|product\s+owner|product\s+lead|program\s+manager|technical\s+product)\b", re.I),
    "design": re.compile(r"\b(?:designer|ux|ui/ux|product\s+design|graphic\s+design)\b", re.I),
    "qa": re.compile(r"\b(?:qa|quality\s+assurance|sdet|test\s+engineer|automation\s+engineer)\b", re.I),
}

_LOCATION_ALIASES: dict[str, re.Pattern[str]] = {
    "us": re.compile(r"(?:\b(?:us|usa|united\s+states|u\.s\.a?)\b|(?:^|,\s*)US(?:,|$)|\b(?:san\s+francisco|new\s+york|austin|seattle|boston|chicago|los\s+angeles|denver|atlanta|san\s+jose|santa\s+clara|sunnyvale|herndon|dallas|houston|phoenix|portland|miami)\b)", re.I),
    "usa": re.compile(r"(?:\b(?:us|usa|united\s+states|u\.s\.a?)\b|(?:^|,\s*)US(?:,|$)|\b(?:san\s+francisco|new\s+york|austin|seattle|boston|chicago|los\s+angeles|denver|atlanta|san\s+jose|santa\s+clara|sunnyvale|herndon|dallas|houston|phoenix|portland|miami)\b)", re.I),
    "united states": re.compile(r"(?:\b(?:us|usa|united\s+states|u\.s\.a?)\b|(?:^|,\s*)US(?:,|$)|\b(?:san\s+francisco|new\s+york|austin|seattle|boston|chicago|los\s+angeles|denver|atlanta|san\s+jose|santa\s+clara|sunnyvale|herndon|dallas|houston|phoenix|portland|miami)\b)", re.I),
    "uk": re.compile(r"\b(?:uk|united\s+kingdom|great\s+britain|england|scotland|london|manchester|edinburgh|bristol|cambridge|oxford|birmingham)\b", re.I),
    "united kingdom": re.compile(r"\b(?:uk|united\s+kingdom|great\s+britain|england|scotland|london|manchester|edinburgh|bristol|cambridge|oxford|birmingham)\b", re.I),
    "india": re.compile(r"(?:\b(?:india|bangalore|bengaluru|hyderabad|mumbai|pune|delhi|new\s+delhi|noida|gurugram|gurgaon|chennai|kolkata)\b|(?:^|,\s*)IN(?:,|$))", re.I),
    "germany": re.compile(r"(?:\b(?:germany|deutschland|berlin|munich|münchen|hamburg|frankfurt|stuttgart|cologne|köln)\b|(?:^|,\s*)DE(?:,|$))", re.I),
    "canada": re.compile(r"(?:\b(?:canada|toronto|vancouver|montreal|ottawa|calgary|waterloo)\b|(?:^|,\s*)CA,\s*Canada)", re.I),
    "europe": re.compile(r"\b(?:europe|emea|eu|germany|uk|united\s+kingdom|france|netherlands|spain|italy|poland|sweden|switzerland|ireland|portugal|austria|belgium|denmark|finland|norway|berlin|london|paris|amsterdam|dublin|madrid|stockholm|zurich)\b", re.I),
}

_EXP_INTERN_RE = re.compile(r"\b(?:intern|internship|co-?op|apprentice|trainee)\b", re.I)
_EXP_JUNIOR_RE = re.compile(r"\b(?:junior|jr\.?|entry[- ]?level|new\s+grad|graduate|associate)\b", re.I)
_EXP_MID_RE = re.compile(r"\b(?:mid[- ]?level|intermediate|(?:engineer|developer)\s+(?:ii|2))\b", re.I)
_EXP_SENIOR_RE = re.compile(r"\b(?:senior|sr\.?|staff|principal|lead|architect|distinguished)\b", re.I)
_EXP_LEAD_RE = re.compile(r"\b(?:staff|principal|lead|architect|manager|director|vp|vice\s+president|head\s+of|chief)\b", re.I)


def _matches_role(title: str, department: str, role_filter: str) -> int:
    rf = role_filter.strip()
    if not rf:
        return 1
    key = rf.casefold()
    # department is passed in by SQL and must participate: a job titled
    # "Engineer" in the Backend department is a backend role.
    haystack = f"{title or ''} {department or ''}"
    if key in _ROLE_PATTERNS:
        return 1 if _ROLE_PATTERNS[key].search(haystack) else 0
    tokens = [re.escape(t) for t in re.findall(r"[A-Za-z0-9.+#/-]+", rf) if t]
    if not tokens:
        return 1
    return 1 if all(re.search(rf"(?<!\w){tok}(?!\w)", haystack, re.I) for tok in tokens) else 0


def _matches_location(location: str, work_mode: str, place_filter: str) -> int:
    pf = place_filter.strip()
    if not pf:
        return 1
    key = pf.casefold()
    loc = location or ""
    if key == "remote":
        return 1 if (work_mode == "Remote" or re.search(r"\bremote\b", loc, re.I)) else 0
    if key in _LOCATION_ALIASES:
        return 1 if _LOCATION_ALIASES[key].search(loc) else 0
    tokens = [re.escape(t) for t in re.split(r"[\s,]+", pf) if t]
    if not tokens:
        return 1
    return 1 if all(re.search(rf"(?<!\w){tok}(?!\w)", loc, re.I) for tok in tokens) else 0


def _experience_tier_match(
    parsed: tuple[int, int] | None,
    title: str,
    exp_filter: str,
    exp_text: str | None = None,
) -> int:
    """Shared tier/numeric logic for experience filtering.

    ``parsed`` is the job's (min_years, max_years) range or None when it
    could not be determined. ``exp_text`` is only supplied by the legacy
    fallback path (see ``_matches_experience_legacy``); when it is None a
    numeric target against an unparseable job returns 0, since the old
    substring fallback on the free-text column is no longer available.
    """
    ef = exp_filter.strip().casefold()
    if not ef:
        return 1
    t = title or ""
    is_intern = bool(_EXP_INTERN_RE.search(t))
    is_junior = bool(_EXP_JUNIOR_RE.search(t))
    is_mid = bool(_EXP_MID_RE.search(t))
    is_senior = bool(_EXP_SENIOR_RE.search(t))
    is_lead = bool(_EXP_LEAD_RE.search(t))

    if ef == "internship":
        return 1 if is_intern else 0
    if ef == "entry":
        if is_intern or is_senior or is_lead:
            return 0
        if parsed is not None:
            return 1 if parsed[0] <= 2 else 0
        return 1 if is_junior else 0
    if ef == "mid":
        if is_intern or is_junior or is_lead:
            return 0
        if parsed is not None:
            lo, hi = parsed
            return 1 if (lo <= 5 and (hi >= 3 or lo >= 2) and not (is_senior and lo >= 6)) else 0
        return 1 if (is_mid and not is_senior) else 0
    if ef == "senior":
        if is_intern or is_junior:
            return 0
        if parsed is not None:
            lo, hi = parsed
            return 1 if (lo >= 5 or (is_senior and hi >= 4)) else 0
        return 1 if is_senior else 0
    if ef == "lead":
        if is_intern or is_junior:
            return 0
        if parsed is not None:
            return 1 if (parsed[0] >= 8 or is_lead) else 0
        return 1 if is_lead else 0

    target = parse_experience_years(exp_filter)
    if target is not None and parsed is not None:
        return 1 if (parsed[0] <= target[1] and parsed[1] >= target[0]) else 0
    if exp_text is not None:
        return 1 if ef in exp_text.casefold() else 0
    # No parsed range (unparseable -1/-1 or unprocessed NULL legacy row):
    # tiers above already fell back to the title; a numeric/free-text
    # target cannot match without a range, so return 0. (The previous
    # substring fallback on unparseable strings such as "senior" against a
    # numeric filter was effectively always 0 except in pathological
    # cases.)
    return 0


def _matches_experience(exp_min_years, exp_max_years, title: str, exp_filter: str) -> int:
    """Match using the precomputed exp_min_years/exp_max_years columns.

    Column contract (see db.py): -1 = processed-but-unparseable,
    NULL = unprocessed legacy row, >=0 = parsed years. Both non-negative
    values are required for a parsed range; NULL/-1 rows are treated as
    unparsed (tiers then rely on the title only).
    """
    parsed: tuple[int, int] | None = None
    if exp_min_years is not None:
        try:
            lo = int(exp_min_years)
        except (TypeError, ValueError):
            lo = -1
        if lo >= 0:
            try:
                hi = int(exp_max_years) if exp_max_years is not None else lo
            except (TypeError, ValueError):
                hi = lo
            if hi < 0:
                hi = lo
            parsed = (lo, hi)
    return _experience_tier_match(parsed, title, exp_filter)


def _matches_experience_legacy(exp_col: str, title: str, description: str, exp_filter: str) -> int:
    """Pre-migration fallback used only when the exp_* columns are absent
    from the jobs table (unmigrated database): parse the free-text
    experience column (then the description) exactly as before."""
    parsed = parse_experience_years(exp_col)
    if parsed is None and description:
        parsed = parse_experience_years(extract_experience(description))
    return _experience_tier_match(parsed, title, exp_filter, exp_text=exp_col or "")


def _make_title_tier(terms: list[str]) -> Callable[[str | None], int]:
    """Rank search hits by how many query terms appear in the job title."""
    pats = [
        re.compile(rf"\b{re.escape(t)}" + (r"\w*" if len(t) >= 3 else r"\b"), re.I)
        for t in terms
        if any(ch.isalnum() for ch in t)
    ]
    total = len(pats)
    if not total:
        return lambda _title: 0

    def _tier(title: str | None) -> int:
        text = title or ""
        hits = sum(1 for p in pats if p.search(text))
        if hits == total:
            return 0
        if hits > 0:
            return 1
        return 2

    return _tier


def _read_jobs(
    fts_expr: str,
    platform: str,
    work_mode: str,
    has_hr: bool,
    experience: str,
    salary: str,
    remote_mode: str,
    sort: str,
    limit: int,
    offset: int,
    saved_only: bool,
    empty_query: bool = False,
    user_id: int | None = None,
    max_age_days: int = 30,
    location: str = "",
    role: str = "",
    search_terms: list[str] | None = None,
) -> dict[str, Any]:
    conn = get_conn()
    try:
        conn.execute("BEGIN")
        resume = _get_latest_resume(conn, user_id)
        resume_parsed = resume["parsed"] if resume else None
        if empty_query:
            return {"total": 0, "items": [], "has_resume": bool(resume)}
        matcher = build_local_matcher(resume_parsed) if resume_parsed else None
        if user_id is None:
            saved_join = "LEFT JOIN saved_jobs s ON s.job_id = j.id"
            join_params: list[Any] = []
        else:
            saved_join = "LEFT JOIN user_saved_jobs s ON s.job_id = j.id AND s.user_id = ?"
            join_params = [user_id]
        where = ["s.job_id IS NOT NULL" if saved_only else "j.is_active = 1"]
        params: list[Any] = []
        # Only show jobs posted within the last max_age_days (default 30 days).
        # Jobs with no posted_at are excluded (cannot verify freshness).
        # Saved jobs are exempt: a job the user saved must not silently
        # vanish from their saved list just because it aged past the window.
        if not saved_only:
            cutoff_date = (datetime.now(timezone.utc) - timedelta(days=max_age_days)).strftime(
                "%Y-%m-%d"
            )
            # posted_at values are ISO timestamps starting YYYY-MM-DD, so a
            # plain string comparison matches date(...)>=cutoff semantics
            # AND can use idx_jobs_active_posted (the date(substr(...))
            # expression forced a full scan + sort over every active job).
            where.append("j.posted_at >= ?")
            params.append(cutoff_date)
        fts_cte = ""
        fts_join = ""
        fts_cte_params: list[Any] = []
        if fts_expr:
            fts_cte = (
                "WITH fts_hits AS MATERIALIZED ("
                "SELECT job_id, bm25(jobs_meta_fts, 20.0, 1.0, 0.5, 2.0, 1.5) AS fts_rank "
                "FROM jobs_meta_fts WHERE jobs_meta_fts MATCH ?) "
            )
            fts_join = "JOIN fts_hits fh ON fh.job_id = j.id"
            fts_cte_params = [fts_expr]
        if platform:
            where.append("j.platform = ?")
            params.append(platform)
        selected_mode = work_mode or _normalize_remote_mode(remote_mode)
        if selected_mode:
            where.append("j.work_mode = ?")
            params.append(selected_mode)
        if has_hr:
            where.append("j.has_hr_email = 1")
        if role and role.strip():
            conn.create_function("matches_role", 3, _matches_role, deterministic=True)
            where.append("matches_role(j.title, j.department, ?) = 1")
            params.append(role.strip())
        if location and location.strip():
            conn.create_function("matches_location", 3, _matches_location, deterministic=True)
            where.append("matches_location(j.location, j.work_mode, ?) = 1")
            params.append(location.strip())
        if experience and experience.strip():
            # Prefer the precomputed exp_min_years/exp_max_years columns.
            # Only an unmigrated jobs table (columns absent entirely) falls
            # back to parsing the free-text experience/description columns;
            # NULL column values (unprocessed legacy rows) use the new
            # path, where tiers rely on the title only.
            job_columns = {row[1] for row in conn.execute("PRAGMA table_info(jobs)")}
            if {"exp_min_years", "exp_max_years"} <= job_columns:
                conn.create_function("matches_experience", 4, _matches_experience, deterministic=True)
                where.append("matches_experience(j.exp_min_years, j.exp_max_years, j.title, ?) = 1")
            else:
                conn.create_function("matches_experience", 4, _matches_experience_legacy, deterministic=True)
                where.append("matches_experience(j.experience, j.title, j.description, ?) = 1")
            params.append(experience.strip())
        if salary:
            where.append("j.salary LIKE ? ESCAPE '!'")
            params.append(f"%{_escape_like(salary)}%")
        where_sql = " AND ".join(where)
        total = conn.execute(
            f"{fts_cte}SELECT COUNT(*) FROM jobs j {fts_join} {saved_join} WHERE {where_sql}",
            (*fts_cte_params, *join_params, *params),
        ).fetchone()[0]

        date_order = "ASC" if sort == "oldest" else "DESC"
        if fts_expr and sort == "newest":
            clean_terms = [t for t in (search_terms or []) if any(ch.isalnum() for ch in t)]
            if clean_terms:
                conn.create_function("title_tier", 1, _make_title_tier(clean_terms), deterministic=True)
                order_by = "title_tier(j.title) ASC, j.posted_at DESC, j.fetched_at DESC, fh.fts_rank ASC, j.id ASC"
            else:
                order_by = "fh.fts_rank ASC, j.posted_at DESC, j.fetched_at DESC, j.id ASC"
        else:
            order_by = f"j.posted_at {date_order}, j.fetched_at {date_order}, j.id ASC"

        if sort == "match" and matcher:
            # Score only the newest _MATCH_SORT_CANDIDATES candidates in
            # Python. The previous SQL UDF scored EVERY matching row
            # (tens of thousands of matcher calls inside SQLite) before
            # LIMIT applied - tens of seconds on a small VM.
            candidate_rows = conn.execute(
                f"""
                {fts_cte}SELECT j.*, s.job_id IS NOT NULL AS is_saved
                FROM jobs j {fts_join} {saved_join}
                WHERE {where_sql}
                ORDER BY {order_by}
                LIMIT ?
                """,
                (*fts_cte_params, *join_params, *params, _MATCH_SORT_CANDIDATES),
            ).fetchall()

            def _match_score(row: Any) -> int:
                return matcher(
                    {"title": row["title"], "skills_json": row["skills_json"], "description": row["description"]}
                )["match_percent"]

            scored = sorted(
                candidate_rows,
                key=lambda r: (-_match_score(r), -(r["posted_at"] or ""), -(r["fetched_at"] or ""), r["id"]),
            )
            rows = scored[offset : offset + limit]
        else:
            # List responses only need a 260-char excerpt unless matcher needs
            # the full description, avoiding large disk reads on small VMs.
            cols = (
                "j.*"
                if matcher
                else (
                    "j.id, j.platform, j.company, j.title, j.location, j.work_mode, "
                    "j.job_type, j.department, j.salary, j.experience, "
                    "j.exp_min_years, j.exp_max_years, j.apply_url, j.source_url, "
                    "j.hr_emails, j.has_hr_email, j.skills_json, "
                    "substr(j.description, 1, 261) AS description, "
                    "j.posted_at, j.fetched_at"
                )
            )
            rows = conn.execute(
                f"""
                {fts_cte}SELECT {cols}, s.job_id IS NOT NULL AS is_saved
                FROM jobs j {fts_join} {saved_join}
                WHERE {where_sql}
                ORDER BY {order_by}
                LIMIT ? OFFSET ?
                """,
                (*fts_cte_params, *join_params, *params, limit, offset),
            ).fetchall()
        return {
            "total": total,
            "items": [_serialize_job_row(row, matcher=matcher) for row in rows],
            "has_resume": bool(resume),
        }
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


@app.get("/")
async def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/health")
def api_health() -> dict[str, str]:
    return {"status": "ok"}


_STATS_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}


def _stats_globals(conn) -> dict[str, Any]:
    """Global /api/stats aggregates, cached briefly.

    These COUNT/GROUP BY queries scan tens of thousands of entries;
    on a small/throttled VM disk a cold compute measured ~10s, and
    /api/stats fires on every page load. Counts change slowly (sync
    batches), so cache them for a few minutes
    (JH_STATS_CACHE_SECONDS, default 300s, 0 disables) - sync_state,
    last_sync and per-user counts are still computed fresh per call.
    Keyed by the live db.DB_PATH so isolated test databases never
    share entries.
    """
    try:
        ttl = max(0, int(os.environ.get("JH_STATS_CACHE_SECONDS", "300")))
    except ValueError:
        ttl = 300
    key = str(_db.DB_PATH)
    now = time.monotonic()
    if ttl:
        hit = _STATS_CACHE.get(key)
        if hit and hit[0] > now:
            cached = hit[1]
            return {**cached, "platforms": [dict(r) for r in cached["platforms"]]}
    total_sources, enabled_sources = conn.execute(
        """
        SELECT COUNT(*), COUNT(CASE WHEN enabled = 1 THEN 1 END)
        FROM sources WHERE platform != 'manual'
        """
    ).fetchone()
    # Separate query so the planner can count the partial
    # idx_sources_fetched index (few thousand entries) instead of
    # scanning the whole sources table for COUNT(last_fetched_at).
    synced_sources = conn.execute(
        "SELECT COUNT(*) FROM sources WHERE last_fetched_at IS NOT NULL"
    ).fetchone()[0]
    total_jobs, hr_jobs = conn.execute(
        """
        SELECT COUNT(*), COALESCE(SUM(CASE WHEN has_hr_email = 1 THEN 1 ELSE 0 END), 0)
        FROM jobs WHERE is_active = 1
        """
    ).fetchone()
    platforms = [
        dict(r)
        for r in conn.execute(
            """
            SELECT platform, COUNT(*) AS jobs
            FROM jobs WHERE is_active = 1
            GROUP BY platform ORDER BY jobs DESC
            """
        ).fetchall()
    ]
    payload: dict[str, Any] = {
        "total_sources": total_sources,
        "enabled_sources": enabled_sources,
        "synced_sources": synced_sources,
        "total_jobs": total_jobs,
        "jobs_with_hr_email": hr_jobs,
        "platforms": platforms,
    }
    if ttl:
        _STATS_CACHE[key] = (now + ttl, {**payload, "platforms": [dict(r) for r in platforms]})
    return payload


@app.get("/api/stats")
def api_stats(request: Request) -> dict[str, Any]:
    user = _current_user(request)
    user_id = user["id"] if user else None
    is_admin = bool(user and user.get("is_admin"))
    conn = get_conn()
    try:
        globals_ = _stats_globals(conn)
        if user_id is None:
            saved_jobs = 0
            application_count = unread_notifications = 0
        else:
            saved_jobs = conn.execute(
                "SELECT COUNT(*) FROM user_saved_jobs WHERE user_id = ?", (user_id,)
            ).fetchone()[0]
            application_count = conn.execute(
                "SELECT COUNT(*) FROM applications WHERE user_id = ?", (user_id,)
            ).fetchone()[0]
            unread_notifications = conn.execute(
                "SELECT COUNT(*) FROM notifications WHERE user_id = ? AND read_at IS NULL",
                (user_id,),
            ).fetchone()[0]
        last_sync = conn.execute("SELECT * FROM sync_runs ORDER BY id DESC LIMIT 1").fetchone()
        return {
            **globals_,
            "saved_jobs": saved_jobs,
            "applications": application_count,
            "unread_notifications": unread_notifications,
            "last_sync": dict(last_sync) if last_sync else None,
            "sync_state": get_sync_state(),
            "sync_interval_seconds": get_sync_interval_seconds(),
            "providers": get_configured_providers() if is_admin else [],
        }
    finally:
        conn.close()


def cleanup_stale_jobs(max_age_days: int = 30) -> dict[str, int]:
    """Deactivate and remove jobs older than max_age_days. Returns counts."""
    cutoff_date = (datetime.now(timezone.utc) - timedelta(days=max_age_days)).strftime(
        "%Y-%m-%d"
    )
    conn = get_conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        # Find stale jobs (posted_at older than cutoff, or no posted_at at all)
        stale = conn.execute(
            """
            SELECT id, source_id FROM jobs
            WHERE (posted_at = '' OR date(substr(posted_at, 1, 10)) < date(?))
              AND is_active = 1
            """,
            (cutoff_date,),
        ).fetchall()
        stale_ids = [row["id"] for row in stale]
        # Chunked IN clauses: a single placeholder list for a mature DB can
        # exceed SQLite's parameter limit (32766) and abort the cleanup.
        for start in range(0, len(stale_ids), 400):
            chunk = stale_ids[start : start + 400]
            placeholders = ",".join("?" for _ in chunk)
            conn.execute(
                f"UPDATE jobs SET is_active = 0 WHERE id IN ({placeholders})", chunk
            )
            conn.execute(
                f"DELETE FROM jobs_fts WHERE job_id IN ({placeholders})", chunk
            )
            conn.execute(
                f"DELETE FROM jobs_meta_fts WHERE job_id IN ({placeholders})", chunk
            )
        # Deactivate sources that no longer have any active fresh jobs. Only
        # sources that have actually had jobs (EXISTS below) qualify: a
        # pending, never-synced source has no fresh jobs either, but it has
        # not "gone stale" - disabling it would stop the scheduler from ever
        # fetching it.
        disabled_sources = 0
        rows = conn.execute(
            """
            SELECT s.id FROM sources s
            WHERE s.enabled = 1 AND s.platform != 'manual'
              AND EXISTS (
                SELECT 1 FROM jobs je WHERE je.source_id = s.id
              )
              AND NOT EXISTS (
                SELECT 1 FROM jobs j
                WHERE j.source_id = s.id AND j.is_active = 1
                  AND j.posted_at != '' AND date(substr(j.posted_at, 1, 10)) >= date(?)
              )
            """,
            (cutoff_date,),
        ).fetchall()
        if rows:
            source_ids = [r["id"] for r in rows]
            for start in range(0, len(source_ids), 400):
                chunk = source_ids[start : start + 400]
                conn.execute(
                    f"UPDATE sources SET enabled = 0 WHERE id IN ({','.join('?' for _ in chunk)})",
                    chunk,
                )
            disabled_sources = len(rows)
        conn.commit()
        return {
            "deactivated_jobs": len(stale_ids),
            "disabled_sources": disabled_sources,
        }
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@app.post("/api/admin/cleanup-stale-jobs")
def api_cleanup_stale_jobs(request: Request, max_age_days: int = Query(30, ge=1, le=365)) -> dict[str, Any]:
    """Admin endpoint: remove jobs older than the freshness window (default 30 days)."""
    _require_admin(request)
    return cleanup_stale_jobs(max_age_days=max_age_days)


@app.get("/api/jobs")
def api_jobs(
    request: Request,
    q: str = "",
    platform: str = "",
    work_mode: str = "",
    has_hr: bool = False,
    experience: str = "",
    location: str = "",
    role: str = "",
    salary: str = "",
    remote_mode: str = "",  # "remote", "hybrid", "on-site"
    sort: str = "newest",
    saved_only: bool = False,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    max_age_days: int = Query(30, ge=1, le=365),
) -> dict[str, Any]:
    terms = [t for t in q.replace("-", " ").split() if any(ch.isalnum() for ch in t)][:8]
    fts_expr = _fts_expression(terms, "AND", 8)
    return _read_jobs(
        fts_expr, platform, work_mode, has_hr, experience, salary, remote_mode,
        sort, limit, offset, saved_only,
        empty_query=bool(q.strip() and not fts_expr),
        user_id=_user_id(request),
        max_age_days=max_age_days,
        location=location,
        role=role,
        search_terms=terms,
    )


@app.post("/api/jobs/smart-search")
async def api_smart_search(body: SmartSearchBody, request: Request) -> dict[str, Any]:
    q = body.query.strip()
    if not q:
        raise HTTPException(status_code=400, detail="Search query is required")
    user = _current_user(request)
    user_id = user["id"] if user else None
    is_admin = bool(user and user.get("is_admin"))

    if body.plan is not None and body.plan.query == q:
        plan = body.plan.model_dump()
    else:
        resume_parsed = await asyncio.to_thread(_load_resume_parsed, user_id)
        plan = await expand_search_query(q, resume_json=resume_parsed, preferred_provider=body.provider)
    work_mode = body.work_mode or plan.get("work_mode") or ""
    keywords = [word for keyword in plan["keywords"][:6] if (word := keyword.strip()[:80])]
    plan = {
        "query": q,
        "work_mode": work_mode,
        "keywords": keywords,
        "intent_summary": str(plan.get("intent_summary") or "")[:240],
        "provider_used": _mask_provider_used(str(plan.get("provider_used") or "")[:40], is_admin=is_admin),
    }
    fts_expr = _fts_expression(keywords, "OR", 6)
    if not fts_expr and not work_mode:
        fts_expr = _fts_expression(q.replace("-", " ").split(), "AND", 8)
    results = await asyncio.to_thread(
        _read_jobs,
        fts_expr=fts_expr,
        platform=body.platform,
        work_mode=work_mode,
        has_hr=body.has_hr,
        experience=body.experience,
        salary="",
        remote_mode="",
        sort=body.sort,
        limit=body.limit,
        offset=body.offset,
        saved_only=body.saved_only,
        empty_query=not (fts_expr or work_mode),
        user_id=user_id,
        max_age_days=body.max_age_days,
        location=body.location,
        role=body.role,
        search_terms=[t for t in q.replace("-", " ").split() if any(ch.isalnum() for ch in t)][:8],
    )
    return {**results, "plan": plan}


async def _maybe_enrich_job(job_id: str, row_dict: dict[str, Any]) -> dict[str, Any]:
    """Fetch full description/metadata on demand when a job lacks a description."""
    if (row_dict.get("description") or "").strip():
        return row_dict
    apply_url = (row_dict.get("apply_url") or "").strip()
    if not is_web_url(apply_url):
        return row_dict
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(6.0, connect=3.0)) as client:
            enriched = await enrich_job_detail(client, row_dict)
    except Exception:
        return row_dict
    if not enriched:
        return row_dict

    conn = None
    try:
        conn = get_conn()
        hr_json = json.dumps(enriched["hr_emails"])
        skills_json = json.dumps(enriched["skills"])
        has_hr = 1 if enriched["hr_emails"] else 0
        # Keep the precomputed experience columns in sync with the enriched
        # text: parse the experience snippet first, then the description;
        # -1/-1 marks processed-but-unparseable (see db.py contract).
        exp_parsed = parse_experience_years(enriched.get("experience"))
        if exp_parsed is None:
            exp_parsed = parse_experience_years(extract_experience(enriched.get("description") or ""))
        exp_min_years, exp_max_years = exp_parsed if exp_parsed is not None else (-1, -1)
        conn.execute(
            """
            UPDATE jobs
            SET title = ?, company = ?, location = ?, work_mode = ?, job_type = ?,
                department = ?, salary = ?, experience = ?, hr_emails = ?,
                has_hr_email = ?, skills_json = ?, description = ?, content_hash = ?,
                exp_min_years = ?, exp_max_years = ?
            WHERE id = ?
            """,
            (
                enriched["title"],
                enriched["company"],
                enriched["location"],
                enriched["work_mode"],
                enriched["job_type"],
                enriched["department"],
                enriched["salary"],
                enriched["experience"],
                hr_json,
                has_hr,
                skills_json,
                enriched["description"],
                enriched["content_hash"],
                exp_min_years,
                exp_max_years,
                job_id,
            ),
        )
        conn.execute("DELETE FROM jobs_fts WHERE job_id = ?", (job_id,))
        conn.execute("DELETE FROM jobs_meta_fts WHERE job_id = ?", (job_id,))
        conn.execute(
            """
            INSERT INTO jobs_fts (job_id, title, company, location, department, skills_text, description)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                job_id,
                enriched["title"],
                enriched["company"],
                enriched["location"],
                enriched["department"],
                " ".join(enriched["skills"]),
                enriched["description"],
            ),
        )
        conn.execute(
            """
            INSERT INTO jobs_meta_fts (job_id, title, company, location, department, skills_text)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                job_id,
                enriched["title"],
                enriched["company"],
                enriched["location"],
                enriched["department"],
                " ".join(enriched["skills"]),
            ),
        )
        conn.commit()
        updated = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        if updated:
            merged = dict(updated)
            merged["is_saved"] = row_dict.get("is_saved", 0)
            return merged
    except Exception:
        # Persisting the enrichment is best-effort (e.g. DB locked by a sync
        # write batch): the user still gets the enriched job they clicked.
        logger.exception("Failed to persist enriched job %s; serving fetched copy", job_id)
        merged = dict(row_dict)
        merged.update(
            {
                "title": enriched["title"],
                "company": enriched["company"],
                "location": enriched["location"],
                "work_mode": enriched["work_mode"],
                "job_type": enriched["job_type"],
                "department": enriched["department"],
                "salary": enriched["salary"],
                "experience": enriched["experience"],
                "hr_emails": enriched["hr_emails"],
                "has_hr_email": 1 if enriched["hr_emails"] else 0,
                "skills_json": json.dumps(enriched["skills"]),
                "description": enriched["description"],
                "content_hash": enriched["content_hash"],
            }
        )
        return merged
    finally:
        if conn is not None:
            conn.close()
    return row_dict


def _load_job_row(job_id: str, user_id: int | None) -> dict[str, Any]:
    conn = get_conn()
    try:
        if user_id is None:
            saved_join = "LEFT JOIN saved_jobs s ON s.job_id = j.id"
            join_params: list[Any] = []
        else:
            saved_join = "LEFT JOIN user_saved_jobs s ON s.job_id = j.id AND s.user_id = ?"
            join_params = [user_id]
        row = conn.execute(
            f"""
            SELECT j.*, s.job_id IS NOT NULL AS is_saved
            FROM jobs j {saved_join} WHERE j.id = ?
            """,
            (*join_params, job_id),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Job not found")
        return dict(row)
    finally:
        conn.close()


def _load_job_detail(
    job_id: str, user_id: int | None, row_dict: dict[str, Any], *, is_admin: bool = False
) -> dict[str, Any]:
    conn = get_conn()
    try:
        resume = _get_latest_resume(conn, user_id)
        resume_parsed = resume["parsed"] if resume else None
        matcher = build_local_matcher(resume_parsed) if resume_parsed else None
        job = _serialize_job_row(row_dict, matcher=matcher, include_desc=True)

        tailored = None
        if resume:
            t_row = conn.execute(
                "SELECT * FROM tailored_cvs WHERE resume_id = ? AND job_id = ?",
                (resume["id"], job_id),
            ).fetchone()
            if t_row:
                t_dict = dict(t_row)
                tailored = {
                    "tailored_cv": json.loads(t_dict["tailored_json"]),
                    "changes": json.loads(t_dict["changes_json"]),
                    "covered_keywords": json.loads(t_dict["covered_keywords_json"]),
                    "missing_keywords": json.loads(t_dict["missing_keywords_json"]),
                    "cover_letter": t_dict["cover_letter"],
                    "hr_email_subject": t_dict["hr_email_subject"],
                    "hr_email_body": t_dict["hr_email_body"],
                    "provider_used": _mask_provider_used(t_dict["provider_used"], is_admin=is_admin),
                    "created_at": t_dict["created_at"],
                }
        application = None
        if user_id is not None:
            a_row = conn.execute(
                "SELECT * FROM applications WHERE user_id = ? AND job_id = ?",
                (user_id, job_id),
            ).fetchone()
            application = dict(a_row) if a_row else None
        return {
            "job": job,
            "tailored": tailored,
            "application": application,
            "has_resume": bool(resume),
            "resume_id": resume["id"] if resume else None,
        }
    finally:
        conn.close()


@app.get("/api/jobs/{job_id:path}")
async def api_job_detail(job_id: str, request: Request) -> dict[str, Any]:
    # All DB/matcher work is synchronous; keep it off the event loop.
    user = await asyncio.to_thread(_current_user, request)
    user_id = user["id"] if user else None
    is_admin = bool(user and user.get("is_admin"))
    row_dict = await asyncio.to_thread(_load_job_row, job_id, user_id)
    if not (row_dict.get("description") or "").strip():
        row_dict = await _maybe_enrich_job(job_id, row_dict)
    return await asyncio.to_thread(_load_job_detail, job_id, user_id, row_dict, is_admin=is_admin)


@app.put("/api/jobs/{job_id:path}/saved")
def api_save_job(job_id: str, body: SaveJobBody, request: Request) -> dict[str, Any]:
    user = _require_user(request)
    user_id = user["id"]
    conn = get_conn()
    try:
        if not conn.execute("SELECT 1 FROM jobs WHERE id = ?", (job_id,)).fetchone():
            raise HTTPException(status_code=404, detail="Job not found")
        if body.saved:
            conn.execute(
                "INSERT OR IGNORE INTO user_saved_jobs (user_id, job_id, created_at) VALUES (?, ?, ?)",
                (user_id, job_id, utc_iso()),
            )
        else:
            conn.execute(
                "DELETE FROM user_saved_jobs WHERE user_id = ? AND job_id = ?",
                (user_id, job_id),
            )
        conn.commit()
        return {"id": job_id, "is_saved": body.saved}
    finally:
        conn.close()


@app.post("/api/jobs/manual")
def api_add_manual_job(body: ManualJobBody, request: Request) -> dict[str, Any]:
    _require_user(request)
    title = body.title.strip()
    if not title or not body.description.strip():
        raise HTTPException(status_code=400, detail="Title and job description are required")

    company = body.company.strip() or "Custom Posting"
    apply_url = body.apply_url.strip()
    if apply_url:
        if apply_url.startswith("//"):
            apply_url = f"https:{apply_url}"
        elif "://" not in apply_url:
            apply_url = f"https://{apply_url}"
        if not is_web_url(apply_url):
            raise HTTPException(status_code=400, detail="Enter a valid HTTP or HTTPS application URL")
    desc = body.description.strip()
    hr_email = body.hr_email.strip().lower()
    if hr_email and not re.fullmatch(r"[^\s@,;<>]+@[^\s@,;<>]+\.[^\s@,;<>]+", hr_email):
        raise HTTPException(status_code=400, detail="Enter a valid contact email")
    hr_emails = extract_hr_emails(desc)
    if hr_email:
        hr_emails = [hr_email, *(email for email in hr_emails if email != hr_email)][:6]
    skills = extract_skills(desc)
    location = body.location.strip()
    chash = compute_content_hash(title, company, location, apply_url, desc, skills=skills)
    job_id = f"manual:{chash}"

    conn = get_conn()
    try:
        conn.execute(
            """
            INSERT INTO sources (platform, slug, name, board_url, enabled, last_status)
            VALUES ('manual', 'manual', 'Manually Added Jobs', '', 0, 'ok')
            ON CONFLICT(platform, slug) DO NOTHING
            """
        )
        source_id = conn.execute(
            "SELECT id FROM sources WHERE platform = 'manual' AND slug = 'manual'"
        ).fetchone()["id"]
        existing = conn.execute(
            """
            SELECT id FROM jobs
            WHERE source_id = ? AND title = ? AND company = ? AND location = ?
              AND apply_url IN (?, ?) AND description = ?
            LIMIT 1
            """,
            (source_id, title, company, location, apply_url, apply_url or "https://localhost/manual", desc),
        ).fetchone()
        if existing:
            job_id = existing["id"]

        bulk_upsert_jobs(
            conn,
            source_id,
            [
                {
                    "id": job_id,
                    "platform": "manual",
                    "company": company,
                    "title": title,
                    "location": location,
                    "work_mode": infer_work_mode(location, title, desc),
                    "job_type": "",
                    "department": "",
                    "salary": body.salary.strip() or extract_salary(desc),
                    "experience": extract_experience(desc),
                    "apply_url": apply_url,
                    "source_url": apply_url,
                    "hr_emails": hr_emails,
                    "skills": skills,
                    "description": desc,
                    "content_hash": chash,
                }
            ],
        )
        conn.commit()
    finally:
        conn.close()
    return {"id": job_id, "hr_emails": hr_emails, "skills": skills}


@app.post("/api/sync")
async def api_sync(request: Request, mode: str = "fast", limit: int | None = Query(None, ge=1)) -> dict[str, Any]:
    _require_admin(request)
    if mode not in ("fast", "deep"):
        mode = "fast"
    if not start_sync(mode=mode, limit=limit):
        return {"started": False, "state": get_sync_state()}
    return {"started": True, "mode": mode}


@app.get("/api/sync/stream")
async def api_sync_stream(request: Request) -> StreamingResponse:
    _require_user(request)
    return StreamingResponse(
        subscribe_sync_events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.get("/api/sources")
def api_sources(
    q: str = "",
    platform: str = "",
    only_synced: bool = False,
    limit: int = Query(60, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> dict[str, Any]:
    conn = get_conn()
    try:
        where = ["platform != 'manual'"]
        params: list[Any] = []
        if q.strip():
            where.append("(name LIKE ? ESCAPE '!' OR slug LIKE ? ESCAPE '!' OR board_url LIKE ? ESCAPE '!')")
            literal = q.strip().replace("!", "!!").replace("%", "!%").replace("_", "!_")
            pat = f"%{literal}%"
            params.extend([pat, pat, pat])
        if platform:
            where.append("platform = ?")
            params.append(platform)
        if only_synced:
            where.append("last_fetched_at IS NOT NULL")

        where_sql = " AND ".join(where)
        total = conn.execute(f"SELECT COUNT(*) FROM sources WHERE {where_sql}", params).fetchone()[0]
        rows = conn.execute(
            f"""
            SELECT id, platform, slug, name, board_url, priority, enabled,
                   last_status, last_error, last_fetched_at, job_count
            FROM sources
            WHERE {where_sql}
            ORDER BY priority DESC, job_count DESC, name ASC, id ASC
            LIMIT ? OFFSET ?
            """,
            (*params, limit, offset),
        ).fetchall()
        platform_counts = [
            dict(r)
            for r in conn.execute(
                """
                SELECT platform, COUNT(*) AS boards, SUM(job_count) AS jobs
                FROM sources WHERE platform != 'manual' GROUP BY platform ORDER BY boards DESC
                """
            ).fetchall()
        ]
        return {"total": total, "items": [dict(r) for r in rows], "platform_counts": platform_counts}
    finally:
        conn.close()


@app.post("/api/sources")
async def api_add_source(body: AddSourceBody, request: Request) -> dict[str, Any]:
    _require_admin(request)
    try:
        platform, slug, default_name, board_url = detect_source_from_url(body.url)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    name = (body.name or "").strip() or default_name
    conn = get_conn()
    try:
        conn.execute(
            """
            INSERT INTO sources (platform, slug, name, board_url, priority, enabled, last_status)
            VALUES (?, ?, ?, ?, 90, 1, 'pending')
            ON CONFLICT(platform, slug) DO UPDATE SET
                enabled = 1,
                priority = MAX(sources.priority, 90),
                etag = CASE WHEN sources.board_url = excluded.board_url THEN sources.etag END,
                last_modified = CASE WHEN sources.board_url = excluded.board_url THEN sources.last_modified END,
                board_url = excluded.board_url,
                name = excluded.name
            """,
            (platform, slug, name, board_url),
        )
        conn.commit()
        row = conn.execute("SELECT id FROM sources WHERE platform = ? AND slug = ?", (platform, slug)).fetchone()
        source_id = row["id"]
    finally:
        conn.close()

    sync_res = await sync_single_source(source_id)
    return {"source_id": source_id, "platform": platform, "slug": slug, "name": name, "sync": sync_res}


@app.post("/api/sources/{source_id}/sync")
async def api_sync_one_source(source_id: int, request: Request) -> dict[str, Any]:
    _require_admin(request)
    result = await sync_single_source(source_id)
    if result["status"] == "not_found":
        raise HTTPException(status_code=404, detail=result["error"])
    return result


@app.get("/api/resume")
def api_get_resume(request: Request) -> dict[str, Any]:
    conn = get_conn()
    try:
        # No raw text / parsed JSON blob in the API response: clients get
        # the already-parsed structure plus id/filename/timestamps.
        resume = _get_latest_resume(conn, _user_id(request))
        if resume is not None:
            resume.pop("raw_text", None)
            resume.pop("parsed_json", None)
        return {"resume": resume}
    finally:
        conn.close()


@app.post("/api/resume")
async def api_upload_resume(
    request: Request,
    file: UploadFile | None = File(default=None),
    text: str | None = Form(default=None),
    provider: str = Form(default="auto"),
) -> dict[str, Any]:
    user = _require_user(request)
    user_id = user["id"]
    is_admin = bool(user.get("is_admin"))
    if file is not None:
        # Read at most the cap + 1 byte so an oversized upload cannot be
        # loaded unbounded into memory.
        raw_bytes = await file.read(MAX_RESUME_BYTES + 1)
        if len(raw_bytes) > MAX_RESUME_BYTES:
            raise HTTPException(status_code=413, detail="Resume file is too large (max 10 MB)")
        if not raw_bytes:
            raise HTTPException(status_code=400, detail="Uploaded file is empty")
        filename = file.filename or "resume.pdf"
        try:
            raw_text = await asyncio.to_thread(extract_text_from_upload, filename, raw_bytes)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    elif text and text.strip():
        if len(text) > MAX_RESUME_TEXT_CHARS:
            raise HTTPException(status_code=413, detail="Pasted resume text is too large")
        filename = "pasted-resume.txt"
        raw_text = text.strip()
    else:
        raise HTTPException(status_code=400, detail="Provide a PDF, DOCX, or text file, or paste your resume")

    if len(raw_text) < 30:
        raise HTTPException(status_code=400, detail="Could not read enough text from that resume")

    parsed, used = await parse_resume_to_json(raw_text, preferred_provider=provider)
    conn = get_conn()
    try:
        cur = conn.execute(
            "INSERT INTO resumes (filename, raw_text, parsed_json, updated_at, user_id) VALUES (?, ?, ?, ?, ?)",
            (filename, raw_text, json.dumps(parsed, ensure_ascii=False), utc_iso(), user_id),
        )
        conn.commit()
        rid = cur.lastrowid
    finally:
        conn.close()

    return {
        "id": rid,
        "filename": filename,
        "parsed": parsed,
        "provider_used": _mask_provider_used(used, is_admin=is_admin),
    }


@app.put("/api/resume")
def api_save_resume(body: dict[str, Any], request: Request, resume_id: int | None = None) -> dict[str, Any]:
    normalized = _normalize_resume(body)
    user_id = _require_user(request)["id"]
    conn = get_conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        resume = _get_latest_resume(conn, user_id)
        if not resume:
            raise HTTPException(status_code=404, detail="No resume uploaded yet")
        if resume_id is not None and resume_id != resume["id"]:
            raise HTTPException(status_code=409, detail="Your base resume changed. Reopen it to continue.")
        conn.execute(
            "UPDATE resumes SET parsed_json = ?, updated_at = ? WHERE id = ?",
            (json.dumps(normalized, ensure_ascii=False), utc_iso(), resume["id"]),
        )
        # Any tailored CV cached against the previous base resume is now stale.
        conn.execute("DELETE FROM tailored_cvs WHERE resume_id = ?", (resume["id"],))
        conn.commit()
        return {"ok": True, "parsed": normalized}
    finally:
        conn.close()


def _load_tailor_context(job_id: str, resume_id: int | None, user_id: int | None = None) -> dict[str, Any]:
    conn = get_conn()
    try:
        job_row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        if not job_row:
            raise HTTPException(status_code=404, detail="Job not found")
        resume = _get_latest_resume(conn, user_id)
        if not resume:
            raise HTTPException(status_code=400, detail="Upload your resume first before tailoring")
        if resume_id is not None and resume_id != resume["id"]:
            raise HTTPException(status_code=409, detail="Your base resume changed. Reopen the job to continue.")
        return {"job": dict(job_row), "resume": resume}
    finally:
        conn.close()


def _load_cached_tailoring(job_id: str, resume_id: int) -> dict[str, Any] | None:
    conn = get_conn()
    try:
        existing = conn.execute(
            "SELECT * FROM tailored_cvs WHERE resume_id = ? AND job_id = ?",
            (resume_id, job_id),
        ).fetchone()
        if not existing:
            return None
        d = dict(existing)
        return {
            "tailored_cv": json.loads(d["tailored_json"]),
            "changes": json.loads(d["changes_json"]),
            "covered_keywords": json.loads(d["covered_keywords_json"]),
            "missing_keywords": json.loads(d["missing_keywords_json"]),
            "cover_letter": d["cover_letter"],
            "hr_email_subject": d["hr_email_subject"],
            "hr_email_body": d["hr_email_body"],
            "provider_used": d["provider_used"],
        }
    finally:
        conn.close()


def _store_tailoring(job_id: str, resume_id: int, result: dict[str, Any], user_id: int | None = None) -> None:
    conn = get_conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        if user_id is None:
            latest_resume = conn.execute(
                "SELECT id FROM resumes WHERE user_id IS NULL ORDER BY id DESC LIMIT 1"
            ).fetchone()
        else:
            latest_resume = conn.execute(
                "SELECT id FROM resumes WHERE user_id = ? ORDER BY id DESC LIMIT 1",
                (user_id,),
            ).fetchone()
        if not latest_resume or latest_resume["id"] != resume_id:
            raise HTTPException(status_code=409, detail="Your base resume changed. Reopen the job to continue.")
        conn.execute(
            """
            INSERT INTO tailored_cvs (
                resume_id, job_id, tailored_json, changes_json,
                covered_keywords_json, missing_keywords_json,
                cover_letter, hr_email_subject, hr_email_body,
                provider_used, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(resume_id, job_id) DO UPDATE SET
                tailored_json = excluded.tailored_json,
                changes_json = excluded.changes_json,
                covered_keywords_json = excluded.covered_keywords_json,
                missing_keywords_json = excluded.missing_keywords_json,
                cover_letter = excluded.cover_letter,
                hr_email_subject = excluded.hr_email_subject,
                hr_email_body = excluded.hr_email_body,
                provider_used = excluded.provider_used,
                created_at = excluded.created_at
            """,
            (
                resume_id,
                job_id,
                json.dumps(result["tailored_cv"], ensure_ascii=False),
                json.dumps(result["changes"], ensure_ascii=False),
                json.dumps(result["covered_keywords"], ensure_ascii=False),
                json.dumps(result["missing_keywords"], ensure_ascii=False),
                result["cover_letter"],
                result["hr_email_subject"],
                result["hr_email_body"],
                result["provider_used"],
                utc_iso(),
            ),
        )
        conn.commit()
    finally:
        conn.close()


@app.post("/api/jobs/{job_id:path}/tailor")
async def api_tailor_job(job_id: str, body: TailorBody, request: Request) -> dict[str, Any]:
    user = _require_user(request)
    user_id = user["id"]
    is_admin = bool(user.get("is_admin"))
    context = await asyncio.to_thread(_load_tailor_context, job_id, body.resume_id, user_id)
    resume = context["resume"]
    job_dict = context["job"]

    if not body.fresh:
        cached = await asyncio.to_thread(_load_cached_tailoring, job_id, resume["id"])
        if cached:
            return {
                **cached,
                "provider_used": _mask_provider_used(cached.get("provider_used"), is_admin=is_admin),
                "cached": True,
                "resume_id": resume["id"],
            }

    result = await tailor_resume_for_job(resume["parsed"], job_dict, preferred_provider=body.provider)
    await asyncio.to_thread(_store_tailoring, job_id, resume["id"], result, user_id)
    return {
        **result,
        "provider_used": _mask_provider_used(result.get("provider_used"), is_admin=is_admin),
        "cached": False,
        "resume_id": resume["id"],
    }


@app.put("/api/jobs/{job_id:path}/tailor")
def api_save_tailored_cv(job_id: str, body: SaveCvBody, request: Request) -> dict[str, Any]:
    normalized_cv = _normalize_resume(body.tailored_cv)
    user_id = _require_user(request)["id"]
    conn = get_conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        resume = _get_latest_resume(conn, user_id)
        if not resume:
            raise HTTPException(status_code=400, detail="No resume uploaded")
        if body.resume_id is not None and body.resume_id != resume["id"]:
            raise HTTPException(status_code=409, detail="Your base resume changed. Reopen the job to continue.")
        saved = conn.execute(
            """
            UPDATE tailored_cvs
            SET tailored_json = ?,
                cover_letter = COALESCE(?, cover_letter),
                hr_email_subject = COALESCE(?, hr_email_subject),
                hr_email_body = COALESCE(?, hr_email_body)
            WHERE resume_id = ? AND job_id = ?
            """,
            (
                json.dumps(normalized_cv, ensure_ascii=False),
                body.cover_letter,
                body.hr_email_subject,
                body.hr_email_body,
                resume["id"],
                job_id,
            ),
        )
        if not saved.rowcount:
            raise HTTPException(status_code=404, detail="Generate a tailored resume before saving edits")
        conn.commit()
        return {"ok": True}
    finally:
        conn.close()


@app.post("/api/settings/keys")
async def api_save_keys(body: SaveKeysBody, request: Request) -> dict[str, Any]:
    """Update runtime LLM keys in memory. Admin-only: these keys are global
    to the install, so any tenant overwriting them would break (or burn
    quota on) the owner's providers."""
    _require_admin(request)
    if body.groq_api_key is not None:
        os.environ["GROQ_API_KEY"] = body.groq_api_key.strip()
    if body.openrouter_api_keys is not None:
        os.environ["OPENROUTER_API_KEYS"] = body.openrouter_api_keys.strip()
    if body.gemini_api_key is not None:
        os.environ["GEMINI_API_KEY"] = body.gemini_api_key.strip()
    if body.openai_api_key is not None:
        os.environ["OPENAI_API_KEY"] = body.openai_api_key.strip()
    return {"providers": get_configured_providers()}


# ── Accounts: JWT signup, login, logout, current user ────────────────────────


@app.post("/api/auth/signup")
def api_signup(body: AuthBody, response: Response, request: Request) -> dict[str, Any]:
    auth_jwt.require_rate_limit(request, auth_jwt.AUTH_RATE_LIMITER)
    conn = get_conn()
    try:
        try:
            user = accounts.create_user(conn, body.email, body.password, body.name)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        access_token = auth_jwt.create_access_token(user["id"], user["email"])
        refresh_token = auth_jwt.create_refresh_token(user["id"])
    finally:
        conn.close()
    auth_jwt.set_auth_cookies(response, access_token, refresh_token)
    return {"user": user}


@app.post("/api/auth/login")
def api_login(body: AuthBody, response: Response, request: Request) -> dict[str, Any]:
    auth_jwt.require_rate_limit(request, auth_jwt.AUTH_RATE_LIMITER)
    conn = get_conn()
    try:
        user = accounts.authenticate(conn, body.email, body.password)
        if not user:
            raise HTTPException(status_code=401, detail="Invalid email or password")
        access_token = auth_jwt.create_access_token(user["id"], user["email"])
        refresh_token = auth_jwt.create_refresh_token(user["id"])
    finally:
        conn.close()
    auth_jwt.set_auth_cookies(response, access_token, refresh_token)
    return {"user": user}


@app.post("/api/auth/refresh")
def api_auth_refresh(request: Request, response: Response) -> dict[str, Any]:
    """Rotate the access token using the HttpOnly refresh cookie."""
    auth_jwt.require_rate_limit(request, auth_jwt.AUTH_RATE_LIMITER)
    refresh_token = auth_jwt.get_refresh_token_from_request(request)
    if not refresh_token:
        raise HTTPException(status_code=401, detail="No refresh token")
    payload = auth_jwt.decode_token(refresh_token)
    if not payload or payload.get("type") != "refresh":
        raise HTTPException(status_code=401, detail="Invalid refresh token")
    try:
        user_id = int(payload["sub"])
    except (KeyError, TypeError, ValueError):
        raise HTTPException(status_code=401, detail="Invalid refresh token")
    # Look up user to confirm they still exist.
    conn = get_conn()
    try:
        row = conn.execute(
            "SELECT id, email, name, created_at, is_admin FROM users WHERE id = ?", (user_id,)
        ).fetchone()
    finally:
        conn.close()
    if not row:
        raise HTTPException(status_code=401, detail="User not found")
    user = accounts.public_user(row)
    access_token = auth_jwt.create_access_token(user_id, user["email"])
    new_refresh = auth_jwt.create_refresh_token(user_id)
    # Revoke old refresh token and issue a new one (token rotation).
    auth_jwt.revoke_token(payload.get("jti", ""), int(payload.get("exp") or 0))
    auth_jwt.set_auth_cookies(response, access_token, new_refresh)
    return {"user": user}


@app.post("/api/auth/logout")
def api_logout(request: Request, response: Response) -> dict[str, Any]:
    # Revoke the access token too; otherwise it stays valid until expiry
    # (up to 15 min) after the user explicitly signed out.
    access_token = _jwt_token(request)
    if access_token:
        payload = auth_jwt.decode_token(access_token)
        if payload and payload.get("jti"):
            auth_jwt.revoke_token(payload["jti"], int(payload.get("exp") or 0))
    # Also revoke the JWT refresh token if present.
    refresh_token = auth_jwt.get_refresh_token_from_request(request)
    if refresh_token:
        payload = auth_jwt.decode_token(refresh_token)
        if payload and payload.get("jti"):
            auth_jwt.revoke_token(payload["jti"], int(payload.get("exp") or 0))
    auth_jwt.clear_auth_cookies(response)
    return {"ok": True}


@app.get("/api/auth/me")
def api_me(request: Request) -> dict[str, Any]:
    return {"user": _current_user(request)}


# ── Saved searches ───────────────────────────────────────────────────────────


@app.get("/api/saved-searches")
def api_saved_searches(request: Request) -> dict[str, Any]:
    user = _require_user(request)
    conn = get_conn()
    try:
        return {"items": accounts.list_saved_searches(conn, user["id"])}
    finally:
        conn.close()


@app.post("/api/saved-searches")
def api_add_saved_search(body: SavedSearchBody, request: Request) -> dict[str, Any]:
    user = _require_user(request)
    if not (body.query.strip() or body.platform.strip() or body.work_mode.strip()):
        raise HTTPException(status_code=400, detail="Add a keyword, platform, or work mode to save a search")
    conn = get_conn()
    try:
        item = accounts.add_saved_search(
            conn,
            user["id"],
            name=body.name,
            query=body.query,
            platform=body.platform,
            work_mode=body.work_mode,
            has_hr=body.has_hr,
        )
    finally:
        conn.close()
    return {"item": item}


@app.delete("/api/saved-searches/{search_id}")
def api_delete_saved_search(search_id: int, request: Request) -> dict[str, Any]:
    user = _require_user(request)
    conn = get_conn()
    try:
        deleted = accounts.delete_saved_search(conn, user["id"], search_id)
    finally:
        conn.close()
    if not deleted:
        raise HTTPException(status_code=404, detail="Saved search not found")
    return {"ok": True}


# ── Notifications ────────────────────────────────────────────────────────────


@app.get("/api/notifications")
def api_notifications(request: Request) -> dict[str, Any]:
    user = _require_user(request)
    conn = get_conn()
    try:
        return accounts.list_notifications(conn, user["id"])
    finally:
        conn.close()


@app.post("/api/notifications/read")
def api_read_notifications(body: NotificationsReadBody, request: Request) -> dict[str, Any]:
    user = _require_user(request)
    conn = get_conn()
    try:
        marked = accounts.mark_notifications_read(conn, user["id"], body.ids)
    finally:
        conn.close()
    return {"marked": marked}


# ── Applications ─────────────────────────────────────────────────────────────


@app.get("/api/applications")
def api_applications(request: Request) -> dict[str, Any]:
    user = _require_user(request)
    conn = get_conn()
    try:
        return {"items": accounts.list_applications(conn, user["id"])}
    finally:
        conn.close()


@app.post("/api/applications")
def api_create_application(body: ApplicationBody, request: Request) -> dict[str, Any]:
    user = _require_user(request)
    conn = get_conn()
    try:
        if not conn.execute("SELECT 1 FROM jobs WHERE id = ?", (body.job_id,)).fetchone():
            raise HTTPException(status_code=404, detail="Job not found")
        item = accounts.upsert_application(
            conn,
            user["id"],
            body.job_id,
            status=body.status,
            notes=body.notes,
            resume_id=body.resume_id,
        )
    finally:
        conn.close()
    return {"item": item}


@app.delete("/api/applications/{application_id}")
def api_delete_application(application_id: int, request: Request) -> dict[str, Any]:
    user = _require_user(request)
    conn = get_conn()
    try:
        deleted = accounts.delete_application(conn, user["id"], application_id)
    finally:
        conn.close()
    if not deleted:
        raise HTTPException(status_code=404, detail="Application not found")
    return {"ok": True}


@app.post("/api/jobs/{job_id:path}/apply")
def api_apply_job(job_id: str, body: ApplyBody, request: Request) -> dict[str, Any]:
    user = _require_user(request)
    conn = get_conn()
    try:
        row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Job not found")
        resume = _get_latest_resume(conn, user["id"])
        resume_id = resume["id"] if resume else None
        if body.resume_id is not None and body.resume_id != resume_id:
            raise HTTPException(status_code=409, detail="Resume does not belong to you")
        application = accounts.upsert_application(
            conn,
            user["id"],
            job_id,
            status=body.status,
            notes=body.notes,
            resume_id=resume_id,
        )
        # Only return the tailored cover letter/email drafted from the current
        # user's own resume for this job (never another user's).
        tailored = conn.execute(
            """
            SELECT cover_letter, hr_email_subject, hr_email_body FROM tailored_cvs
            WHERE resume_id = ? AND job_id = ? ORDER BY id DESC LIMIT 1
            """,
            (resume_id, job_id),
        ).fetchone() if resume_id else None
        job = dict(row)
    finally:
        conn.close()
    return {
        "application": application,
        "job": {key: job.get(key) for key in ("id", "title", "company", "apply_url")},
        "apply_url": job.get("apply_url") or "",
        "cover_letter": tailored["cover_letter"] if tailored else "",
        "hr_email_subject": tailored["hr_email_subject"] if tailored else "",
        "hr_email_body": tailored["hr_email_body"] if tailored else "",
    }


if __name__ == "__main__":
    import uvicorn

    # HOST/PORT env: local default 127.0.0.1:8000; hosts like Render,
    # Railway, or a VM set HOST=0.0.0.0 and PORT to their assigned port.
    uvicorn.run(
        "server:app",
        host=os.environ.get("HOST", "127.0.0.1"),
        port=int(os.environ.get("PORT", "8000")),
        workers=1,
        reload=False,
    )
