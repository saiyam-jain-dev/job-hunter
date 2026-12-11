"""Async job connectors for bulk job portals, 12+ ATS APIs, and generic JSON-LD career pages."""

from __future__ import annotations

import asyncio
import html
import hashlib
import ipaddress
import json
import re
import socket
from datetime import datetime, timezone
from typing import Any, Callable, Coroutine
from urllib.parse import parse_qs, quote, urljoin, urlparse, urlunparse

try:
    import defusedxml.ElementTree as ET
except ImportError:  # defusedxml is optional at runtime; requirements pins it.
    import xml.etree.ElementTree as ET

import httpx
from bs4 import BeautifulSoup

from extractors import (
    compute_content_hash,
    extract_experience,
    extract_hr_emails,
    extract_salary,
    extract_skills,
    infer_work_mode,
    strip_html,
)

USER_AGENT = "Mozilla/5.0 (compatible; JobHunterBot/1.0; +https://localhost)"

_TEAMTAILOR_LINK_RE = re.compile(r'href="([^"]*/jobs/(\d+)-[a-z0-9-]*)"[^>]*>([\s\S]{0,400}?)</a>', re.I)
_LISTING_PATH_RE = re.compile(r"/(?:jobs?|careers?|positions?|openings?|roles?)/([^/].*)$", re.I)
_WORKDAY_LOCALE_RE = re.compile(r"[a-z]{2}(?:-[a-z]{2})?", re.I)


_BLOCKED_HOST_SUFFIXES = (".localhost", ".local", ".internal", ".intranet")
_NUMERIC_HOST_RE = re.compile(r"^[0-9a-fx.]+$", re.I)


def _ip_is_public(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """True only for globally routable addresses (not private/loopback/etc.)."""
    mapped = getattr(ip, "ipv4_mapped", None)
    if mapped is not None:
        ip = mapped
    return ip.is_global


def _hostname_looks_public(hostname: str) -> bool:
    """Lexical SSRF guard: reject loopback/private/link-local targets.

    Covers IP literals (including inet_aton shorthand like ``127.1`` or
    ``2130706433``), ``localhost``/internal suffixes, and single-label
    intranet hostnames. DNS names that *resolve* to private addresses are
    handled separately by :func:`_hostname_resolves_private`, because that
    needs a lookup. Residual risk: DNS rebinding between check and fetch.
    """
    host = hostname.rstrip(".").lower()
    if not host or host == "localhost" or host.endswith(_BLOCKED_HOST_SUFFIXES):
        return False
    try:
        return _ip_is_public(ipaddress.ip_address(host))
    except ValueError:
        pass
    if _NUMERIC_HOST_RE.fullmatch(host) and any(c.isdigit() for c in host):
        # Shorthand numeric IPs that ipaddress rejects but resolvers accept.
        try:
            return _ip_is_public(ipaddress.ip_address(socket.inet_aton(host)))
        except (OSError, ValueError):
            return False
    return "." in host


def _hostname_resolves_private(hostname: str) -> bool:
    """True if DNS resolves the host to any non-public address.

    Resolution failure returns False (not proven private); the subsequent
    fetch will fail on its own. Only a *successful* resolution containing a
    private/loopback/link-local address is treated as an SSRF attempt.
    """
    try:
        infos = socket.getaddrinfo(hostname, 443, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError):
        return False
    for info in infos:
        sockaddr = info[4]
        if sockaddr:
            try:
                if not _ip_is_public(ipaddress.ip_address(sockaddr[0])):
                    return True
            except ValueError:
                continue
    return False


def is_web_url(url: str) -> bool:
    if not url or re.search(r"[\s\\]", url):
        return False
    try:
        parsed = urlparse(url)
        if parsed.port == 0:
            return False
        return (
            parsed.scheme in ("http", "https")
            and bool(parsed.hostname)
            and parsed.username is None
            and _hostname_looks_public(parsed.hostname)
        )
    except ValueError:
        return False


def _listing_rows(payload: Any, key: str | None = None) -> list[dict[str, Any]]:
    rows = payload if key is None else (payload.get(key) if isinstance(payload, dict) else None)
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise ValueError("The job board returned an unexpected listings response")
    return rows


def _check_snapshot(jobs: list[dict[str, Any]]) -> None:
    """Reject only duplicate IDs; a few invalid rows should not drop a whole board."""
    ids = [job["id"] for job in jobs]
    if len(ids) != len(set(ids)):
        raise ValueError("The job board returned duplicate listings")


def _clean_slug_name(slug: str) -> str:
    base = slug.split(".")[0].replace("-", " ").replace("_", " ").strip()
    return base.title() if base else slug


def _to_iso_ts(value: Any) -> str:
    if value is None or value == "":
        return ""
    if isinstance(value, (int, float)):
        sec = value / 1000.0 if value >= 1e12 else float(value)
        try:
            return datetime.fromtimestamp(sec, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        except (OSError, OverflowError, ValueError):
            return ""
    s = str(value).strip()
    if len(s) == 10 and s[4] == "-" and s[7] == "-":
        return f"{s}T00:00:00Z"
    # Some boards send epoch seconds/milliseconds as strings; passing them
    # through verbatim makes date(posted_at) NULL and the job invisible to
    # every freshness-filtered query.
    if re.fullmatch(r"\d{9,}(?:\.\d+)?", s):
        sec = float(s) / 1000.0 if len(s.split(".")[0]) >= 12 else float(s)
        try:
            return datetime.fromtimestamp(sec, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        except (OSError, OverflowError, ValueError):
            return ""
    return s


def _normalize_job(
    *,
    platform: str,
    slug: str,
    ext_id: str,
    company: str,
    title: str,
    apply_url: str,
    source_url: str = "",
    location: str = "",
    department: str = "",
    job_type: str = "",
    salary: str = "",
    experience: str = "",
    raw_description: str = "",
    extra_tags: tuple[str, ...] | list[str] = (),
    extra_email_texts: tuple[str | None, ...] = (),
    is_remote: bool | None = None,
    workplace_type: str = "",
    posted_at: Any = "",
) -> dict[str, Any] | None:
    clean_title = _clean_job_title(title)
    apply_url = apply_url.strip() if isinstance(apply_url, str) else ""
    if not clean_title or not is_web_url(apply_url):
        return None
    source_url = source_url.strip() if isinstance(source_url, str) else ""
    desc = strip_html(raw_description)
    clean_loc = strip_html(location)
    clean_company = strip_html(company) or _clean_slug_name(slug)
    hr_emails = extract_hr_emails(raw_description, desc, *extra_email_texts)

    # Work mode: explicit workplace_type takes priority, then is_remote, then inference
    work_mode: str | None = None
    if workplace_type:
        work_mode = {"remote": "Remote", "hybrid": "Hybrid", "onsite": "On-site", "on-site": "On-site"}.get(workplace_type.casefold())
    if not work_mode and is_remote is True:
        work_mode = "Remote"
    if not work_mode:
        work_mode = infer_work_mode(clean_loc, clean_title, desc, is_remote=is_remote)

    final_salary = salary.strip() if salary else extract_salary(desc)
    final_exp = experience.strip() if experience else extract_experience(desc)
    skills = extract_skills(f"{clean_title}\n{desc}", extra_tags=extra_tags)
    clean_department = strip_html(department)
    description = desc[:25000]
    chash = compute_content_hash(
        clean_title, clean_company, clean_loc, apply_url, description,
        department=clean_department, skills=skills,
    )
    safe_slug = re.sub(r"[^A-Za-z0-9._-]+", "-", slug).strip("-") or "board"
    if ext_id in ("", "None"):
        ext_id = apply_url
    if any(ch in ext_id for ch in ("/", "?", "#", "&", " ")):
        safe_ext = hashlib.blake2b(ext_id.encode("utf-8", errors="ignore"), digest_size=10).hexdigest()
    else:
        safe_ext = re.sub(r"[^A-Za-z0-9._:-]+", "-", ext_id).strip("-") or chash
    return {
        "id": f"{platform}:{safe_slug}:{safe_ext}",
        "platform": platform,
        "company": clean_company,
        "title": clean_title,
        "location": clean_loc,
        "work_mode": work_mode or "Unspecified",
        "job_type": job_type.strip(),
        "department": clean_department,
        "salary": final_salary,
        "experience": final_exp,
        "apply_url": apply_url,
        "source_url": source_url if is_web_url(source_url) else apply_url,
        "hr_emails": hr_emails,
        "skills": skills,
        "description": description,
        "content_hash": chash,
        "posted_at": _to_iso_ts(posted_at),
    }


def _cond_headers(source: dict[str, Any], accept: str = "application/json") -> dict[str, str]:
    # Pin accepted encodings so a stray Brotli-encoded response cannot break decoding.
    headers = {"User-Agent": USER_AGENT, "Accept": accept, "Accept-Encoding": "gzip, deflate"}
    if source.get("etag"):
        headers["If-None-Match"] = source["etag"]
    if source.get("last_modified"):
        headers["If-Modified-Since"] = source["last_modified"]
    return headers


def _res_meta(res: httpx.Response) -> dict[str, str | None]:
    return {
        "etag": res.headers.get("etag"),
        "last_modified": res.headers.get("last-modified"),
    }


async def _get_with_cache(
    client: httpx.AsyncClient,
    url: str,
    source: dict[str, Any],
    accept: str = "application/json",
    follow_redirects: bool = True,
) -> tuple[str, httpx.Response | None]:
    res = await client.get(url, headers=_cond_headers(source, accept), follow_redirects=follow_redirects)
    if res.status_code == 304:
        return "not_modified", res
    if res.status_code in (404, 410):
        return "gone", res
    if not follow_redirects and 300 <= res.status_code < 400:
        # A redirect is not proof the board is gone; reporting "gone" would
        # permanently disable the source. Treat it as a retryable error.
        return "error", res
    res.raise_for_status()
    return "ok", res


def _today_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_indian_date_hint(text: str) -> str:
    s = (text or "").strip()
    if not s:
        return _today_iso()
    low = s.casefold()
    if "today" in low or "just now" in low or "hour" in low or "few hours" in low:
        return _today_iso()
    m_days = re.search(r"(\d+)\s+day", low)
    if m_days:
        from datetime import timedelta
        dt = datetime.now(timezone.utc) - timedelta(days=min(30, int(m_days.group(1))))
        return dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    m_dmy = re.search(r"(\d{1,2}\s+[A-Za-z]{3,9}\s+\d{4})", s)
    if m_dmy:
        for fmt in ("%d %B %Y", "%d %b %Y"):
            try:
                return datetime.strptime(m_dmy.group(1), fmt).replace(tzinfo=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            except ValueError:
                pass
    return _today_iso()


async def fetch_instahyre(client: httpx.AsyncClient, source: dict[str, Any]) -> dict[str, Any]:
    """Fetch structured Indian tech & product roles from Instahyre public API."""
    jobs: list[dict[str, Any]] = []
    seen: set[str] = set()
    meta: dict[str, Any] = {}
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Accept": "application/json",
        "Accept-Language": "en-IN,en;q=0.9",
    }
    offsets = (0, 50)
    urls = [f"https://www.instahyre.com/api/v1/job_search?offset={offset}&limit=50" for offset in offsets]
    # Fetch pages concurrently; return_exceptions keeps one page's transport
    # failure from cancelling its siblings. Concurrency is bounded by the
    # caller's sync-engine semaphore.
    results = await asyncio.gather(
        *(client.get(url, headers=headers, follow_redirects=True) for url in urls),
        return_exceptions=True,
    )
    for idx, (offset, res) in enumerate(zip(offsets, results)):
        if isinstance(res, BaseException):
            if idx == 0:
                raise res
            continue
        if res.status_code in (404, 410):
            if idx == 0:
                return {"status": "gone"}
            continue
        if res.status_code >= 400:
            if idx == 0:
                res.raise_for_status()
            continue
        if offset == 0:
            meta = _res_meta(res)
        data = res.json()
        items = data.get("objects") if isinstance(data, dict) else None
        if not isinstance(items, list) or not items:
            break
        for it in items:
            if not isinstance(it, dict):
                continue
            jid = it.get("id")
            if jid is None or str(jid) in seen:
                continue
            emp = it.get("employer") if isinstance(it.get("employer"), dict) else {}
            company = emp.get("company_name") or "Instahyre Employer"
            pub_url = it.get("public_url") or ""
            apply_url = urljoin("https://www.instahyre.com", pub_url) if pub_url else f"https://www.instahyre.com/job-{jid}/"
            loc = it.get("locations") or "India"
            if isinstance(loc, list):
                loc = ", ".join(str(x) for x in loc if x)
            if loc and "india" not in loc.casefold() and "remote" not in loc.casefold():
                loc = f"{loc}, India"
            exp_min, exp_max = it.get("workexp_min"), it.get("workexp_max")
            exp = ""
            if exp_min is not None and exp_max is not None:
                exp = f"{exp_min}-{exp_max} years"
            elif exp_min is not None:
                exp = f"{exp_min}+ years"
            kw = it.get("keywords") or []
            if isinstance(kw, str):
                kw = [x.strip() for x in kw.split(",") if x.strip()]
            desc_parts = [emp.get("instahyre_note") or emp.get("instahyre_note_short") or ""]
            if kw:
                desc_parts.append(f"Skills: {', '.join(str(x) for x in kw)}")
            job = _normalize_job(
                platform="instahyre",
                slug=source["slug"],
                ext_id=str(jid),
                company=str(company),
                title=it.get("title") or it.get("candidate_title") or "",
                apply_url=apply_url,
                source_url="https://www.instahyre.com/search-jobs/",
                location=str(loc),
                job_type=str(it.get("job_type") or "Full-time"),
                experience=exp,
                raw_description="\n\n".join(p for p in desc_parts if p),
                extra_tags=[str(x) for x in kw[:12]] if isinstance(kw, list) else (),
                posted_at=it.get("reviewed_at") or _today_iso(),
            )
            if job:
                seen.add(str(jid))
                jobs.append(job)
    _check_snapshot(jobs)
    return {"status": "ok", "jobs": jobs, **meta}


async def fetch_cutshort(client: httpx.AsyncClient, source: dict[str, Any]) -> dict[str, Any]:
    """Fetch structured Indian startup & engineering roles from Cutshort SSR __NEXT_DATA__."""
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Accept": "text/html,application/xhtml+xml",
        "Accept-Language": "en-IN,en;q=0.9",
    }
    urls = (
        "https://cutshort.io/jobs",
        "https://cutshort.io/jobs/software-engineering-jobs",
        "https://cutshort.io/jobs/data-science-jobs",
    )
    jobs: list[dict[str, Any]] = []
    seen: set[str] = set()
    meta: dict[str, Any] = {}

    # Fetch pages concurrently; return_exceptions keeps one page's transport
    # failure from cancelling its siblings. Concurrency is bounded by the
    # caller's sync-engine semaphore.
    results = await asyncio.gather(
        *(client.get(page_url, headers=headers, follow_redirects=True) for page_url in urls),
        return_exceptions=True,
    )
    for idx, (page_url, res) in enumerate(zip(urls, results)):
        if isinstance(res, BaseException):
            if idx == 0:
                raise res
            continue
        if res.status_code >= 400:
            if idx == 0:
                return {"status": "gone" if res.status_code in (404, 410) else "error", "error": f"cutshort HTTP {res.status_code}"}
            continue
        if idx == 0:
            meta = _res_meta(res)
        soup = BeautifulSoup(res.text, "html.parser")
        nd = soup.find("script", id="__NEXT_DATA__")
        if not nd or not nd.string:
            continue
        try:
            payload = json.loads(nd.string)
        except json.JSONDecodeError:
            continue
        queries = (((payload.get("props") or {}).get("pageProps") or {}).get("dehydratedState") or {}).get("queries") or []
        raw_jobs: list[dict[str, Any]] = []
        for q in queries:
            if not isinstance(q, dict):
                continue
            state_obj = q.get("state") or {}
            outer_data = state_obj.get("data") or {}
            inner_data = (outer_data.get("data") or {}) if isinstance(outer_data, dict) else {}
            page_data = inner_data.get("pageData") if isinstance(inner_data, dict) else None
            if isinstance(page_data, dict):
                for key in ("jobs", "topJobsList"):
                    lst = page_data.get(key)
                    if isinstance(lst, list):
                        for item in lst:
                            if isinstance(item, dict):
                                inner = item.get("dataJSON") if isinstance(item.get("dataJSON"), dict) else item
                                if isinstance(inner, dict):
                                    raw_jobs.append(inner)
        for it in raw_jobs:
            jid = it.get("_id") or it.get("slug") or it.get("publicUrl")
            if not jid or str(jid) in seen:
                continue
            comp_obj = it.get("companyDetails") if isinstance(it.get("companyDetails"), dict) else {}
            company = it.get("companyName") or comp_obj.get("name") or "Cutshort Employer"
            locs = [str(x) for x in (it.get("locations") or []) if x]
            loc_str = ", ".join(locs)
            if loc_str and "india" not in loc_str.casefold() and "remote" not in loc_str.casefold():
                loc_str = f"{loc_str}, India"
            exp_obj = it.get("expRange") if isinstance(it.get("expRange"), dict) else {}
            exp = ""
            if exp_obj.get("min") is not None and exp_obj.get("max") is not None:
                exp = f"{exp_obj['min']}-{exp_obj['max']} years"
            elif exp_obj.get("min") is not None:
                exp = f"{exp_obj['min']}+ years"
            sal_obj = it.get("salaryRange") if isinstance(it.get("salaryRange"), dict) else {}
            sal = ""
            if sal_obj.get("min") or sal_obj.get("max"):
                cur = sal_obj.get("currency") or "INR"
                smin, smax = sal_obj.get("min") or 0, sal_obj.get("max") or 0
                if cur == "INR" and smin >= 100000:
                    sal = f"₹{smin / 100000:.1f}-{smax / 100000:.1f} LPA"
                else:
                    sal = f"{cur} {smin:,}-{smax:,}"
            apply_url = it.get("publicUrl") or (f"https://cutshort.io/job/{it['slug']}" if it.get("slug") else "")
            skills = [str(s) for s in (it.get("allSkills") or []) if s]
            desc = it.get("sanitizedComment") or comp_obj.get("sanitizedDescription") or ""
            job = _normalize_job(
                platform="cutshort",
                slug=source["slug"],
                ext_id=str(jid),
                company=str(company).title() if str(company).islower() else str(company),
                title=str(it.get("headline") or it.get("title") or ""),
                apply_url=str(apply_url),
                source_url=page_url,
                location=loc_str or "India",
                salary=sal,
                experience=exp,
                raw_description=str(desc),
                extra_tags=skills[:15],
                posted_at=it.get("createdAt") or it.get("updatedAt") or _today_iso(),
            )
            if job:
                seen.add(str(jid))
                jobs.append(job)
    _check_snapshot(jobs)
    return {"status": "ok", "jobs": jobs, **meta}


async def fetch_internshala(client: httpx.AsyncClient, source: dict[str, Any]) -> dict[str, Any]:
    """Fetch Indian full-time jobs and internships from Internshala server-rendered listings."""
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Accept": "text/html,application/xhtml+xml",
        "Accept-Language": "en-IN,en;q=0.9",
    }
    jobs: list[dict[str, Any]] = []
    seen: set[str] = set()
    meta: dict[str, Any] = {}

    pages = (
        ("https://internshala.com/jobs/", "Full-time"),
        ("https://internshala.com/internships/", "Internship"),
    )
    # Fetch pages concurrently; return_exceptions keeps one page's transport
    # failure from cancelling its siblings. Concurrency is bounded by the
    # caller's sync-engine semaphore.
    results = await asyncio.gather(
        *(client.get(page_url, headers=headers, follow_redirects=True) for page_url, _ in pages),
        return_exceptions=True,
    )
    for idx, ((page_url, default_type), res) in enumerate(zip(pages, results)):
        if isinstance(res, BaseException):
            if idx == 0:
                raise res
            continue
        if res.status_code >= 400:
            if idx == 0:
                return {"status": "gone" if res.status_code in (404, 410) else "error", "error": f"internshala HTTP {res.status_code}"}
            continue
        if idx == 0:
            meta = _res_meta(res)
        soup = BeautifulSoup(res.text, "html.parser")
        for card in soup.select(".individual_internship"):
            jid = card.get("internshipid") or card.get("data-href")
            link_el = card.select_one("a.job-title-href") or card.select_one("a[href*='/detail/']")
            href = (link_el.get("href") if link_el else None) or card.get("data-href") or ""
            if not jid or not href:
                continue
            ext_key = f"{default_type.lower()}:{jid}"
            if ext_key in seen:
                continue
            title_el = card.select_one(".job-internship-name") or link_el
            title = title_el.get_text(" ", strip=True) if title_el else ""
            if default_type == "Internship" and title and "intern" not in title.casefold():
                title = f"{title} (Internship)"
            comp_el = card.select_one(".company-name")
            company = comp_el.get_text(" ", strip=True) if comp_el else "Internshala Employer"
            loc_el = card.select_one(".locations")
            loc = " ".join(loc_el.get_text(" ", strip=True).split()).replace(" , ", ", ") if loc_el else "India"
            if "work from home" in loc.casefold():
                loc = "Remote, India"
            elif loc and "india" not in loc.casefold() and "remote" not in loc.casefold():
                loc = f"{loc}, India"
            sal_el = card.select_one(".desktop-text, .stipend")
            salary = sal_el.get_text(" ", strip=True) if sal_el else ""
            about_el = card.select_one(".about_job")
            desc = about_el.get_text("\n", strip=True) if about_el else ""
            status_el = card.select_one(".status-success, .status-info, .status-inactive")
            posted = _parse_indian_date_hint(status_el.get_text(" ", strip=True) if status_el else "")
            exp_text = "0 years" if default_type == "Internship" else ""
            card_text = card.get_text(" ", strip=True)
            m_exp = re.search(r"(\d+(?:\s*[-–]\s*\d+)?)\s*year\(s\)", card_text, re.I)
            if m_exp:
                exp_text = f"{m_exp.group(1).strip()} years"
            job = _normalize_job(
                platform="internshala",
                slug=source["slug"],
                ext_id=ext_key,
                company=company,
                title=title,
                apply_url=urljoin("https://internshala.com", href),
                source_url=page_url,
                location=loc,
                job_type=default_type,
                salary=salary[:60],
                experience=exp_text,
                raw_description=desc or f"{title} at {company} ({loc}).",
                is_remote=("work from home" in loc.casefold() or "remote" in loc.casefold()) or None,
                posted_at=posted,
            )
            if job:
                seen.add(ext_key)
                jobs.append(job)
    _check_snapshot(jobs)
    return {"status": "ok", "jobs": jobs, **meta}


async def fetch_hasjob(client: httpx.AsyncClient, source: dict[str, Any]) -> dict[str, Any]:
    """Fetch Indian tech & startup postings from Hasjob's JSON API."""
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Accept": "application/json",
    }
    res = await client.get("https://hasjob.co/", headers=headers, follow_redirects=True)
    if res.status_code in (404, 410):
        return {"status": "gone"}
    res.raise_for_status()
    data = res.json()
    posts = [
        p
        for g in (data.get("grouped") or []) if isinstance(g, dict)
        for p in (g.get("posts") or []) if isinstance(p, dict)
    ]
    jobs: list[dict[str, Any]] = []
    seen: set[str] = set()
    for p in posts:
        rel_url = p.get("url") or ""
        jid = str(p.get("id") or rel_url)
        if not jid or jid in seen or not rel_url:
            continue
        loc = str(p.get("location") or "India")
        job = _normalize_job(
            platform="hasjob",
            slug=source["slug"],
            ext_id=jid,
            company=str(p.get("company_name") or "Hasjob Employer"),
            title=str(p.get("headline") or ""),
            apply_url=urljoin("https://hasjob.co", rel_url),
            source_url="https://hasjob.co/",
            location=loc,
            job_type=str(p.get("type") or ""),
            posted_at=p.get("datetime") or p.get("date") or _today_iso(),
        )
        if job:
            seen.add(jid)
            jobs.append(job)
    _check_snapshot(jobs)
    return {"status": "ok", "jobs": jobs, **_res_meta(res)}


async def fetch_freshersworld(client: httpx.AsyncClient, source: dict[str, Any]) -> dict[str, Any]:
    """Fetch Indian fresher and software developer listings from Freshersworld."""
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Accept": "text/html,application/xhtml+xml",
        "Accept-Language": "en-IN,en;q=0.9",
    }
    jobs: list[dict[str, Any]] = []
    seen: set[str] = set()
    meta: dict[str, Any] = {}

    urls = (
        "https://www.freshersworld.com/jobs/jobsearch/software-developer-jobs",
        "https://www.freshersworld.com/jobs/jobsearch/fresher-jobs",
    )
    # Fetch pages concurrently; return_exceptions keeps one page's transport
    # failure from cancelling its siblings. Concurrency is bounded by the
    # caller's sync-engine semaphore.
    results = await asyncio.gather(
        *(client.get(page_url, headers=headers, follow_redirects=True) for page_url in urls),
        return_exceptions=True,
    )
    for idx, (page_url, res) in enumerate(zip(urls, results)):
        if isinstance(res, BaseException):
            if idx == 0:
                raise res
            continue
        if res.status_code >= 400:
            if idx == 0:
                return {"status": "gone" if res.status_code in (404, 410) else "error", "error": f"freshersworld HTTP {res.status_code}"}
            continue
        if idx == 0:
            meta = _res_meta(res)
        soup = BeautifulSoup(res.text, "html.parser")
        for card in soup.select(".job-container"):
            jid = card.get("job_id")
            apply_url = card.get("job_display_url") or ""
            if not jid or not apply_url or str(jid) in seen:
                continue
            title_el = card.select_one(".wrap-title")
            if title_el:
                for extra in title_el.select("span"):
                    extra.decompose()
                title = title_el.get_text(" ", strip=True)
            else:
                title = ""
            comp_el = card.select_one(".company-name, h3.latest-jobs-title")
            company = comp_el.get_text(" ", strip=True) if comp_el else "Freshersworld Employer"
            loc_el = card.select_one(".job-location-name, a[href*='/jobs-in-']")
            loc = loc_el.get_text(" ", strip=True) if loc_el else "India"
            if loc and "india" not in loc.casefold() and "remote" not in loc.casefold():
                loc = f"{loc}, India"
            exp_el = card.select_one(".experience")
            exp = exp_el.get_text(" ", strip=True) if exp_el else ""
            sal_el = card.select_one(".qualifications")
            sal = sal_el.get_text(" ", strip=True) if sal_el else ""
            desc_el = card.select_one(".desc")
            desc = desc_el.get_text(" ", strip=True) if desc_el else ""
            posted = _parse_indian_date_hint(desc)
            job = _normalize_job(
                platform="freshersworld",
                slug=source["slug"],
                ext_id=str(jid),
                company=company,
                title=title,
                apply_url=apply_url,
                source_url=page_url,
                location=loc,
                salary=sal[:60],
                experience=exp[:40],
                raw_description=desc or f"{title} at {company} ({loc}).",
                posted_at=posted,
            )
            if job:
                seen.add(str(jid))
                jobs.append(job)
    _check_snapshot(jobs)
    return {"status": "ok", "jobs": jobs, **meta}


async def fetch_workingnomads(client: httpx.AsyncClient, source: dict[str, Any]) -> dict[str, Any]:
    """Fetch remote jobs from Working Nomads public JSON API."""
    url = "https://www.workingnomads.com/api/exposed_jobs/"
    state, res = await _get_with_cache(client, url, source)
    if state != "ok" or res is None:
        return {"status": state}
    items = _listing_rows(res.json())
    jobs = []
    for it in items:
        job_url = (it.get("url") or "").strip()
        if not job_url:
            continue
        tags = [t.strip() for t in str(it.get("tags") or "").split(",") if t.strip()]
        job = _normalize_job(
            platform="workingnomads",
            slug=source["slug"],
            ext_id=job_url.rstrip("/").rsplit("/", 1)[-1] or job_url,
            company=it.get("company_name") or "Working Nomads Employer",
            title=it.get("title") or "",
            apply_url=job_url,
            source_url="https://www.workingnomads.com/jobs",
            location=it.get("location") or "Remote",
            department=it.get("category_name") or "",
            raw_description=it.get("description") or "",
            extra_tags=tags[:12],
            is_remote=True,
            posted_at=it.get("pub_date") or _today_iso(),
        )
        if job:
            jobs.append(job)
    _check_snapshot(jobs)
    return {"status": "ok", "jobs": jobs, **_res_meta(res)}


async def fetch_hnjobs(client: httpx.AsyncClient, source: dict[str, Any]) -> dict[str, Any]:
    """Fetch Y Combinator startup job postings from Hacker News Firebase API."""
    state, res = await _get_with_cache(client, "https://hacker-news.firebaseio.com/v0/jobstories.json", source)
    if state != "ok" or res is None:
        return {"status": state}
    story_ids = [int(i) for i in (res.json() or [])[:35] if isinstance(i, int)]
    if not story_ids:
        return {"status": "ok", "jobs": [], **_res_meta(res)}

    async def _get_item(sid: int) -> dict[str, Any] | None:
        try:
            r = await client.get(f"https://hacker-news.firebaseio.com/v0/item/{sid}.json")
            if r.status_code == 200:
                d = r.json()
                return d if isinstance(d, dict) else None
        except Exception:
            pass
        return None

    items = await asyncio.gather(*[_get_item(sid) for sid in story_ids])
    jobs: list[dict[str, Any]] = []
    for it in items:
        if not it or it.get("deleted") or it.get("dead"):
            continue
        raw_title = str(it.get("title") or "").strip()
        if not raw_title:
            continue
        # Parse "Company (YC S24) Is Hiring a Role in Location"
        m = re.match(r"^(.+?)\s+(?:is\s+hiring|are\s+hiring)\s+(?:an?\s+)?(.+)$", raw_title, re.I)
        company = m.group(1).strip() if m else (it.get("by") or "YC Startup")
        title = m.group(2).strip() if m else raw_title
        loc = ""
        m_loc = re.search(r"\bin\s+([A-Z][A-Za-z0-9, /&-]{2,40})$", title)
        if m_loc:
            loc = m_loc.group(1).strip()
        elif "remote" in raw_title.casefold():
            loc = "Remote"
        apply_url = (it.get("url") or "").strip() or f"https://news.ycombinator.com/item?id={it['id']}"
        job = _normalize_job(
            platform="hnjobs",
            slug=source["slug"],
            ext_id=str(it["id"]),
            company=company[:80],
            title=title[:180],
            apply_url=apply_url,
            source_url=f"https://news.ycombinator.com/item?id={it['id']}",
            location=loc,
            raw_description=str(it.get("text") or raw_title),
            is_remote=("remote" in raw_title.casefold()) or None,
            posted_at=it.get("time") or _today_iso(),
        )
        if job:
            jobs.append(job)
    _check_snapshot(jobs)
    return {"status": "ok", "jobs": jobs, **_res_meta(res)}


# ── Bulk Public Job Portals ───────────────────────────────────────────────────


async def fetch_himalayas(client: httpx.AsyncClient, source: dict[str, Any]) -> dict[str, Any]:
    state, res = await _get_with_cache(client, "https://himalayas.app/jobs/api?limit=100", source)
    if state != "ok" or res is None:
        return {"status": state}
    items = res.json().get("jobs", [])
    jobs = []
    for it in items:
        # Build location: prefer locationRestrictions, fall back to "Remote"
        loc_raw = it.get("locationRestrictions") or []
        loc = ", ".join(loc_raw) if isinstance(loc_raw, list) else (loc_raw or "Remote")
        # Build salary range
        sal = ""
        if it.get("minSalary") or it.get("maxSalary"):
            cur = it.get("currency") or "USD"
            sal = f"{cur} {it.get('minSalary') or ''}–{it.get('maxSalary') or ''}".strip("– ")
        job = _normalize_job(
            platform="himalayas",
            slug="global",
            ext_id=str(it.get("guid") or it.get("applicationLink") or it.get("title")),
            company=it.get("companyName") or "",
            title=it.get("title") or "",
            apply_url=it.get("applicationLink") or it.get("guid") or "",
            source_url=it.get("guid") or it.get("applicationLink") or "",
            location=loc,
            department=", ".join(it.get("categories") or []),
            job_type=it.get("employmentType") or "",
            salary=sal,
            raw_description=it.get("description") or it.get("excerpt") or "",
            extra_tags=it.get("categories") or (),
            is_remote=True,
            posted_at=it.get("pubDate"),
        )
        if job:
            jobs.append(job)
    return {"status": "ok", "jobs": jobs, **_res_meta(res)}


async def fetch_jobicy(client: httpx.AsyncClient, source: dict[str, Any]) -> dict[str, Any]:
    state, res = await _get_with_cache(client, "https://jobicy.com/api/v2/remote-jobs?count=100", source)
    if state != "ok" or res is None:
        return {"status": state}
    items = res.json().get("jobs", [])
    jobs = []
    for it in items:
        # Build salary range
        sal = ""
        if it.get("annualSalaryMin") or it.get("annualSalaryMax"):
            cur = it.get("salaryCurrency") or "USD"
            sal = f"{cur} {it.get('annualSalaryMin') or ''}–{it.get('annualSalaryMax') or ''}".strip("– ")
        # Normalize job type and industry into department
        ind = it.get("jobIndustry")
        dept = ", ".join(ind) if isinstance(ind, list) else (ind or "")
        jt = it.get("jobType")
        job_type = ", ".join(jt) if isinstance(jt, list) else (jt or "")
        job = _normalize_job(
            platform="jobicy",
            slug="global",
            ext_id=str(it.get("id") or it.get("url")),
            company=it.get("companyName") or "",
            title=it.get("jobTitle") or "",
            apply_url=it.get("url") or "",
            location=it.get("jobGeo") or "Remote",
            department=dept,
            job_type=job_type,
            salary=sal,
            raw_description=it.get("jobDescription") or it.get("jobExcerpt") or "",
            is_remote=True,
            posted_at=it.get("pubDate"),
        )
        if job:
            jobs.append(job)
    return {"status": "ok", "jobs": jobs, **_res_meta(res)}


async def fetch_remotive(client: httpx.AsyncClient, source: dict[str, Any]) -> dict[str, Any]:
    state, res = await _get_with_cache(client, "https://remotive.com/api/remote-jobs?limit=200", source)
    if state != "ok" or res is None:
        return {"status": state}
    items = res.json().get("jobs", [])
    jobs = []
    for it in items:
        job = _normalize_job(
            platform="remotive",
            slug="global",
            ext_id=str(it.get("id")),
            company=it.get("company_name") or "",
            title=it.get("title") or "",
            apply_url=it.get("url") or "",
            location=it.get("candidate_required_location") or "Remote",
            department=it.get("category") or "",
            job_type=it.get("job_type") or "",
            salary=it.get("salary") or "",
            raw_description=it.get("description") or "",
            extra_tags=it.get("tags") or (),
            is_remote=True,
            posted_at=it.get("publication_date"),
        )
        if job:
            jobs.append(job)
    return {"status": "ok", "jobs": jobs, **_res_meta(res)}


async def fetch_arbeitnow(client: httpx.AsyncClient, source: dict[str, Any]) -> dict[str, Any]:
    state, res = await _get_with_cache(client, "https://www.arbeitnow.com/api/job-board-api", source)
    if state != "ok" or res is None:
        return {"status": state}
    items = res.json().get("data", [])
    jobs = []
    for it in items:
        job = _normalize_job(
            platform="arbeitnow",
            slug="global",
            ext_id=str(it.get("slug") or it.get("url")),
            company=it.get("company_name") or "",
            title=it.get("title") or "",
            apply_url=it.get("url") or "",
            location=it.get("location") or "",
            job_type=", ".join(it.get("job_types") or []),
            raw_description=it.get("description") or "",
            extra_tags=it.get("tags") or (),
            is_remote=bool(it.get("remote")),
            posted_at=it.get("created_at"),
        )
        if job:
            jobs.append(job)
    return {"status": "ok", "jobs": jobs, **_res_meta(res)}


async def fetch_remoteok(client: httpx.AsyncClient, source: dict[str, Any]) -> dict[str, Any]:
    state, res = await _get_with_cache(client, "https://remoteok.com/api", source)
    if state != "ok" or res is None:
        return {"status": state}
    items = res.json()
    if not isinstance(items, list):
        return {"status": "ok", "jobs": []}
    jobs = []
    for it in items:
        if not isinstance(it, dict) or not it.get("position"):
            continue
        # Build salary range more robustly
        sal_min = it.get("salary_min") or ""
        sal_max = it.get("salary_max") or ""
        sal = f"USD {sal_min}–{sal_max}".strip("– ") if (sal_min or sal_max) else ""
        job = _normalize_job(
            platform="remoteok",
            slug="global",
            ext_id=str(it.get("id") or it.get("slug")),
            company=it.get("company") or "",
            title=it.get("position") or "",
            apply_url=it.get("apply_url") or it.get("url") or "",
            source_url=it.get("url") or "",
            location=it.get("location") or "Remote",
            salary=sal,
            raw_description=it.get("description") or "",
            extra_tags=it.get("tags") or (),
            is_remote=True,
            posted_at=it.get("date") or it.get("epoch"),
        )
        if job:
            jobs.append(job)
    return {"status": "ok", "jobs": jobs, **_res_meta(res)}


# ── ATS Platform Connectors ──────────────────────────────────────────────────


async def fetch_greenhouse(client: httpx.AsyncClient, source: dict[str, Any]) -> dict[str, Any]:
    slug = source["slug"]
    url = f"https://boards-api.greenhouse.io/v1/boards/{quote(slug)}/jobs?content=true"
    state, res = await _get_with_cache(client, url, source)
    if state != "ok" or res is None:
        return {"status": state}
    listing = res.json()
    items = _listing_rows(listing, "jobs")
    jobs = []
    for it in items:
        depts = [d.get("name", "") for d in (it.get("departments") or []) if d.get("name")]
        job = _normalize_job(
            platform="greenhouse",
            slug=slug,
            ext_id=str(it.get("id")),
            company=source.get("name") or _clean_slug_name(slug),
            title=it.get("title") or "",
            apply_url=it.get("absolute_url") or "",
            location=(it.get("location") or {}).get("name") or "",
            department=", ".join(depts),
            raw_description=html.unescape(it.get("content") or ""),
            posted_at=it.get("first_published") or it.get("updated_at"),
        )
        if job:
            jobs.append(job)
    _check_snapshot(jobs)
    return {"status": "ok", "jobs": jobs, **_res_meta(res)}


async def fetch_lever(client: httpx.AsyncClient, source: dict[str, Any]) -> dict[str, Any]:
    slug = source["slug"]
    board_host = urlparse(source.get("board_url") or "").hostname or ""
    api_host = "api.eu.lever.co" if board_host == "jobs.eu.lever.co" else "api.lever.co"
    url = f"https://{api_host}/v0/postings/{quote(slug, safe='')}?mode=json"
    state, res = await _get_with_cache(client, url, source)
    if state != "ok" or res is None:
        return {"status": state}
    items = _listing_rows(res.json())
    jobs = []
    for it in items:
        cats = it.get("categories") or {}
        parts = [
            it.get("description") or it.get("opening") or "",
            it.get("descriptionBody") or "",
        ]
        for lst in it.get("lists") or []:
            parts.append(f"<h3>{lst.get('text', '')}</h3><ul>{lst.get('content', '')}</ul>")
        if it.get("additional"):
            parts.append(it["additional"])
        loc = cats.get("location") or ", ".join(cats.get("allLocations") or [])
        sal_range = it.get("salaryRange") or {}
        sal = ""
        if sal_range.get("min") or sal_range.get("max"):
            sal = f"{sal_range.get('currency', '')} {sal_range.get('min', '')}-{sal_range.get('max', '')}".strip()
        job = _normalize_job(
            platform="lever",
            slug=slug,
            ext_id=str(it.get("id")),
            company=source.get("name") or _clean_slug_name(slug),
            title=it.get("text") or "",
            apply_url=it.get("applyUrl") or it.get("hostedUrl") or "",
            source_url=it.get("hostedUrl") or "",
            location=loc,
            department=cats.get("department") or cats.get("team") or "",
            job_type=cats.get("commitment") or "",
            salary=sal,
            raw_description="\n".join(p for p in parts if p),
            workplace_type=it.get("workplaceType") or "",
            posted_at=it.get("createdAt"),
        )
        if job:
            jobs.append(job)
    _check_snapshot(jobs)
    return {"status": "ok", "jobs": jobs, **_res_meta(res)}


async def fetch_ashby(client: httpx.AsyncClient, source: dict[str, Any]) -> dict[str, Any]:
    slug = source["slug"]
    url = f"https://api.ashbyhq.com/posting-api/job-board/{quote(slug)}"
    state, res = await _get_with_cache(client, url, source)
    if state != "ok" or res is None:
        return {"status": state}
    items = [row for row in _listing_rows(res.json(), "jobs") if row.get("isListed") is not False]
    jobs = []
    for it in items:
        source_url = it.get("jobUrl") or ""
        apply_url = it.get("applyUrl") or source_url
        path = urlparse(source_url or apply_url).path.rstrip("/").removesuffix("/apply")
        ext_id = it.get("id") or path.rsplit("/", 1)[-1] or apply_url
        locs = [it.get("location")] + [s.get("location") for s in (it.get("secondaryLocations") or [])]
        loc = "; ".join(x for x in locs if x)
        dept = ", ".join(dict.fromkeys(x for x in (it.get("department"), it.get("team")) if x))
        job = _normalize_job(
            platform="ashby",
            slug=slug,
            ext_id=str(ext_id),
            company=source.get("name") or _clean_slug_name(slug),
            title=it.get("title") or "",
            apply_url=apply_url,
            source_url=source_url,
            location=loc,
            department=dept,
            job_type=it.get("employmentType") or "",
            raw_description=it.get("descriptionHtml") or it.get("descriptionPlain") or "",
            is_remote=it.get("isRemote"),
            workplace_type=it.get("workplaceType") or "",
            posted_at=it.get("publishedAt"),
        )
        if job:
            jobs.append(job)
    _check_snapshot(jobs)
    return {"status": "ok", "jobs": jobs, **_res_meta(res)}


async def fetch_workable(client: httpx.AsyncClient, source: dict[str, Any]) -> dict[str, Any]:
    slug = source["slug"]
    url = f"https://apply.workable.com/api/v1/widget/accounts/{quote(slug)}?details=true"
    state, res = await _get_with_cache(client, url, source)
    if state != "ok" or res is None:
        return {"status": state}
    items = res.json().get("jobs", [])
    jobs = []
    for it in items:
        loc_parts = [it.get("city"), it.get("state"), it.get("country")]
        loc = ", ".join(x for x in loc_parts if x)
        job = _normalize_job(
            platform="workable",
            slug=slug,
            ext_id=str(it.get("shortcode") or it.get("code") or it.get("url")),
            company=source.get("name") or _clean_slug_name(slug),
            title=it.get("title") or "",
            apply_url=it.get("application_url") or it.get("url") or "",
            source_url=it.get("url") or "",
            location=loc,
            department=it.get("department") or "",
            job_type=it.get("employment_type") or "",
            raw_description=it.get("description") or "",
            is_remote=it.get("telecommuting"),
            posted_at=it.get("published_on") or it.get("created_at"),
        )
        if job:
            jobs.append(job)
    return {"status": "ok", "jobs": jobs, **_res_meta(res)}


async def fetch_recruitee(client: httpx.AsyncClient, source: dict[str, Any]) -> dict[str, Any]:
    slug = source["slug"]
    host = slug if "." in slug else f"{slug}.recruitee.com"
    state, res = await _get_with_cache(client, f"https://{host}/api/offers/", source)
    if state != "ok" or res is None:
        return {"status": state}
    items = res.json().get("offers", [])
    jobs = []
    for it in items:
        if it.get("status") and it.get("status") != "published":
            continue
        loc = it.get("location") or ", ".join(x for x in (it.get("city"), it.get("country")) if x)
        desc = "\n".join(x for x in (it.get("description"), it.get("requirements")) if x)
        job = _normalize_job(
            platform="recruitee",
            slug=slug,
            ext_id=str(it.get("id")),
            company=source.get("name") or _clean_slug_name(slug),
            title=it.get("title") or "",
            apply_url=it.get("careers_url") or f"https://{host}/o/{it.get('slug', '')}",
            location=loc,
            department=it.get("department") or "",
            job_type=it.get("employment_type_code") or "",
            raw_description=desc,
            is_remote=it.get("remote"),
            posted_at=it.get("published_at") or it.get("created_at"),
        )
        if job:
            jobs.append(job)
    return {"status": "ok", "jobs": jobs, **_res_meta(res)}


async def fetch_pinpoint(client: httpx.AsyncClient, source: dict[str, Any]) -> dict[str, Any]:
    slug = source["slug"]
    url = f"https://{slug}.pinpointhq.com/postings.json"
    state, res = await _get_with_cache(client, url, source)
    if state != "ok" or res is None:
        return {"status": state}
    items = res.json().get("data", [])
    jobs = []
    for it in items:
        loc_obj = it.get("location") or {}
        loc = loc_obj.get("name") or ", ".join(x for x in (loc_obj.get("city"), loc_obj.get("province"), loc_obj.get("country")) if x)
        dept = ((it.get("job") or {}).get("department") or {}).get("name") or ""
        desc = "\n".join(
            x
            for x in (
                it.get("description"),
                it.get("key_responsibilities"),
                it.get("skills_knowledge_expertise"),
                it.get("benefits"),
            )
            if x
        )
        job = _normalize_job(
            platform="pinpoint",
            slug=slug,
            ext_id=str(it.get("id")),
            company=source.get("name") or _clean_slug_name(slug),
            title=it.get("title") or "",
            apply_url=it.get("url") or "",
            location=loc,
            department=dept,
            job_type=it.get("employment_type_text") or "",
            raw_description=desc,
            is_remote="remote" in (it.get("workplace_type_text") or "").lower() or None,
            posted_at=it.get("published_at") or it.get("created_at"),
        )
        if job:
            jobs.append(job)
    return {"status": "ok", "jobs": jobs, **_res_meta(res)}


async def fetch_breezy(client: httpx.AsyncClient, source: dict[str, Any]) -> dict[str, Any]:
    slug = source["slug"]
    state, res = await _get_with_cache(client, f"https://{slug}.breezy.hr/json", source)
    if state != "ok" or res is None:
        return {"status": state}
    items = res.json()
    if not isinstance(items, list):
        return {"status": "ok", "jobs": []}
    jobs = []
    for it in items:
        loc_obj = it.get("location") or {}
        loc = loc_obj.get("name") or ", ".join(l.get("name", "") for l in (it.get("locations") or []) if l.get("name"))
        job = _normalize_job(
            platform="breezy",
            slug=slug,
            ext_id=str(it.get("id")),
            company=source.get("name") or _clean_slug_name(slug),
            title=it.get("name") or "",
            apply_url=it.get("url") or "",
            location=loc,
            department=it.get("department") or "",
            job_type=(it.get("type") or {}).get("name") or "",
            salary=it.get("salary") or "",
            raw_description="",
            is_remote=bool(loc_obj.get("is_remote")),
            posted_at=it.get("published_date"),
        )
        if job:
            jobs.append(job)
    return {"status": "ok", "jobs": jobs, **_res_meta(res)}


async def fetch_personio(client: httpx.AsyncClient, source: dict[str, Any]) -> dict[str, Any]:
    slug = source["slug"]
    host = slug if "." in slug else f"{slug}.jobs.personio.de"
    state, res = await _get_with_cache(client, f"https://{host}/xml", source, accept="application/xml")
    if state != "ok" or res is None:
        return {"status": state}
    try:
        root = ET.fromstring(res.content)
    except ET.ParseError as exc:
        raise ValueError("The job board returned invalid XML") from exc
    jobs = []
    for pos in root.findall(".//position"):
        ext_id = (pos.findtext("id") or "").strip()
        title = (pos.findtext("name") or "").strip()
        if not ext_id or not title:
            continue
        descs = [el.text for el in pos.findall(".//jobDescription/value") if el.text]
        loc = (pos.findtext("office") or "").strip()
        dept = (pos.findtext("department") or "").strip()
        emp_type = (pos.findtext("employmentType") or "").strip()
        apply_url = f"https://{host}/job/{ext_id}"
        job = _normalize_job(
            platform="personio",
            slug=slug,
            ext_id=ext_id,
            company=source.get("name") or _clean_slug_name(slug),
            title=title,
            apply_url=apply_url,
            location=loc,
            department=dept,
            job_type=emp_type,
            raw_description="\n".join(descs),
            posted_at=(pos.findtext("createdAt") or "").strip(),
        )
        if job:
            jobs.append(job)
    return {"status": "ok", "jobs": jobs, **_res_meta(res)}


async def fetch_smartrecruiters(client: httpx.AsyncClient, source: dict[str, Any]) -> dict[str, Any]:
    slug = source["slug"]
    url = f"https://api.smartrecruiters.com/v1/companies/{quote(slug)}/postings?limit=100"
    state, res = await _get_with_cache(client, url, source)
    if state != "ok" or res is None:
        return {"status": state}
    items = res.json().get("content", [])
    if not items:
        check = await client.get(
            f"https://careers.smartrecruiters.com/{quote(slug)}",
            headers={"User-Agent": USER_AGENT},
            follow_redirects=False,
        )
        if check.status_code in (301, 302, 404, 410):
            return {"status": "gone"}
    jobs = []
    for it in items:
        loc_obj = it.get("location") or {}
        loc = loc_obj.get("fullLocation") or ", ".join(
            x for x in (loc_obj.get("city"), loc_obj.get("region"), loc_obj.get("country")) if x
        )
        jid = str(it.get("id"))
        apply_url = f"https://jobs.smartrecruiters.com/{slug}/{jid}"
        job = _normalize_job(
            platform="smartrecruiters",
            slug=slug,
            ext_id=jid,
            company=(it.get("company") or {}).get("name") or source.get("name") or _clean_slug_name(slug),
            title=it.get("name") or "",
            apply_url=apply_url,
            location=loc,
            department=(it.get("department") or {}).get("label") or "",
            job_type=(it.get("typeOfEmployment") or {}).get("label") or "",
            raw_description="",
            is_remote=loc_obj.get("remote"),
            posted_at=it.get("releasedDate"),
        )
        if job:
            jobs.append(job)
    return {"status": "ok", "jobs": jobs, **_res_meta(res)}


async def fetch_bamboohr(client: httpx.AsyncClient, source: dict[str, Any]) -> dict[str, Any]:
    slug = source["slug"]
    url = f"https://{slug}.bamboohr.com/careers/list"
    state, res = await _get_with_cache(client, url, source, follow_redirects=False)
    if state != "ok" or res is None:
        return {"status": state}
    data = res.json()
    items = data.get("result")
    if not isinstance(items, list):
        return {"status": "error", "error": "bamboohr returned an unexpected response"}
    jobs = []
    for it in items:
        jid = it.get("id")
        title = it.get("jobOpeningName")
        if not jid or not title:
            continue
        loc_obj = it.get("location") or it.get("atsLocation") or {}
        loc = ", ".join(x for x in (loc_obj.get("city"), loc_obj.get("state") or loc_obj.get("province"), loc_obj.get("country")) if x)
        job = _normalize_job(
            platform="bamboohr",
            slug=slug,
            ext_id=str(jid),
            company=source.get("name") or _clean_slug_name(slug),
            title=title,
            apply_url=f"https://{slug}.bamboohr.com/careers/{jid}",
            location=loc,
            department=it.get("departmentLabel") or "",
            job_type=it.get("employmentType") or "",
            is_remote=bool(it.get("isRemote") or it.get("locationType") == "remote") or None,
        )
        if job:
            jobs.append(job)
    return {"status": "ok", "jobs": jobs, **_res_meta(res)}


def _workday_board_parts(path: str) -> tuple[str, str]:
    parts = [part for part in path.split("/") if part]
    locale = parts.pop(0) if len(parts) > 1 and _WORKDAY_LOCALE_RE.fullmatch(parts[0]) else ""
    site = parts[0] if parts else ""
    if site.lower() in {"refreshfacet", "events", "job", "wday"} or not re.fullmatch(r"[\w-]+", site):
        site = ""
    return locale, site


async def fetch_workday(client: httpx.AsyncClient, source: dict[str, Any]) -> dict[str, Any]:
    host = source["slug"]
    tenant = host.split(".")[0]
    locale, named_site = _workday_board_parts(urlparse(source.get("board_url") or "").path)
    sites = [named_site] if named_site else []
    if not sites:
        try:
            robots = await client.get(f"https://{host}/robots.txt", headers={"User-Agent": USER_AGENT})
        except Exception as exc:
            return {"status": "error", "error": f"workday robots.txt fetch failed: {exc}"}
        if robots.status_code in (404, 410, 422):
            return {"status": "gone"}
        if robots.status_code != 200:
            return {"status": "error", "error": f"workday robots.txt HTTP {robots.status_code}"}
        for line in robots.text.splitlines():
            match = re.match(r"^\s*(?:Allow|Sitemap)\s*:\s*(\S+)", line, re.I)
            if not match:
                continue
            path = urlparse(match.group(1)).path
            sitemap = re.search(r"/([^/]+)/siteMap\.xml$", path, re.I)
            site = sitemap.group(1) if sitemap else _workday_board_parts(path.rstrip("/*"))[1]
            if site and site not in sites:
                sites.append(site)
    jobs = []
    for site in sites[:2]:
        api_url = f"https://{host}/wday/cxs/{tenant}/{quote(site, safe='')}/jobs"
        for page in range(10):
            offset = page * 20
            r = await client.post(
                api_url,
                json={"appliedFacets": {}, "limit": 20, "offset": offset, "searchText": ""},
                headers={"User-Agent": USER_AGENT, "Accept": "application/json", "Content-Type": "application/json"},
            )
            if r.status_code in (404, 422):
                if page == 0 and named_site:
                    return {"status": "gone"}
                break
            r.raise_for_status()
            postings = _listing_rows(r.json(), "jobPostings")
            for it in postings:
                ext_path = (it.get("externalPath") or "").strip()
                if ext_path and not ext_path.startswith("/"):
                    ext_path = f"/{ext_path}"
                apply_url = f"https://{host}/{locale or 'en-US'}/{site}{ext_path}"
                job = _normalize_job(
                    platform="workday",
                    slug=host,
                    ext_id=f"{site}:{ext_path or it.get('title') or ''}",
                    company=source.get("name") or _clean_slug_name(tenant),
                    title=it.get("title") or "",
                    apply_url=apply_url,
                    location=it.get("locationsText") or "",
                    raw_description=" | ".join(it.get("bulletFields") or []),
                )
                if job:
                    jobs.append(job)
            if len(postings) < 20:
                break
    return {"status": "ok", "jobs": jobs}


async def fetch_teamtailor(client: httpx.AsyncClient, source: dict[str, Any]) -> dict[str, Any]:
    host = source["slug"]
    state, res = await _get_with_cache(client, f"https://{host}/jobs", source, accept="text/html")
    if state != "ok" or res is None:
        return {"status": state}
    jobs = []
    seen: set[str] = set()
    for href, jid, inner in _TEAMTAILOR_LINK_RE.findall(res.text):
        if jid in seen:
            continue
        title = strip_html(inner)
        if not title or len(title) > 180:
            continue
        seen.add(jid)
        full_url = href if href.startswith("http") else urljoin(f"https://{host}", href)
        job = _normalize_job(
            platform="teamtailor",
            slug=host,
            ext_id=jid,
            company=source.get("name") or _clean_slug_name(host),
            title=title,
            apply_url=full_url,
        )
        if job:
            jobs.append(job)
    return {"status": "ok", "jobs": jobs, **_res_meta(res)}


# ── Generic JSON-LD / Career Page Extractor & Auto-Detector ──────────────────

_JOB_DETAIL_RE = re.compile(
    r"/(?:job|jobs|position|positions|opening|openings|career|careers|apply|requisition|opportunit(?:y|ies))/[^/?#]+",
    re.I,
)
_NAV_LABELS = {
    "about", "apply", "apply now", "all jobs", "benefits", "careers", "contact",
    "culture", "faq", "home", "jobs", "learn more", "login", "open positions",
    "privacy", "search", "see all jobs", "sign in", "terms", "view all jobs",
}


async def _fetch_html(
    client: httpx.AsyncClient, url: str, source: dict[str, Any]
) -> tuple[str, httpx.Response | None]:
    return await _get_with_cache(
        client, url, source, accept="text/html,application/xhtml+xml"
    )


_TITLE_PREFIX_RE = re.compile(
    r"^(?:job\s+posting\s+title|job\s+title|position\s+title)\s*:?\s+",
    re.I,
)


def _clean_job_title(raw: str) -> str:
    text = strip_html(raw)
    text = _TITLE_PREFIX_RE.sub("", text).strip()
    return text


def _link_title(anchor: Any) -> str:
    clone = BeautifulSoup(str(anchor), "html.parser")
    for hidden in clone.select(".sr-only, .visually-hidden, .iCIMS_JobHeaderTag, .field-label"):
        hidden.decompose()
    text = " ".join(clone.get_text(" ", strip=True).split())
    return _TITLE_PREFIX_RE.sub("", text).strip()


def _add_scraped_job(
    jobs: list[dict[str, Any]],
    seen: set[str],
    *,
    platform: str,
    slug: str,
    company: str,
    title: str,
    apply_url: str,
    source_url: str,
    ext_id: str | None = None,
) -> bool:
    title = strip_html(title)
    if not title or len(title) > 180 or title.casefold() in _NAV_LABELS:
        return False
    key = ext_id or apply_url
    if not key or key in seen:
        return False
    job = _normalize_job(
        platform=platform,
        slug=slug,
        ext_id=str(key),
        company=company,
        title=title,
        apply_url=apply_url,
        source_url=source_url,
    )
    if not job:
        return False
    seen.add(key)
    jobs.append(job)
    return True


def _scrape_html_jobs(
    page_html: str,
    page_url: str,
    *,
    platform: str,
    slug: str,
    company: str,
    link_re: re.Pattern[str] | None = None,
    max_jobs: int = 150,
) -> list[dict[str, Any]]:
    """Extract JobPosting JSON-LD, then fall back to job-detail links."""
    soup = BeautifulSoup(page_html, "html.parser")
    jobs: list[dict[str, Any]] = []
    seen: set[str] = set()

    for script in soup.find_all("script", type="application/ld+json"):
        raw_json = (script.string or "").strip()
        if not raw_json:
            continue
        try:
            parsed = json.loads(raw_json)
        except json.JSONDecodeError:
            try:
                parsed = json.loads(html.unescape(raw_json))
            except json.JSONDecodeError:
                continue
        for post in _iter_jsonld_postings(parsed):
            org = post.get("hiringOrganization")
            comp = org.get("name") if isinstance(org, dict) and org.get("name") else company
            job_url = post.get("url") or page_url
            identifier = post.get("identifier")
            if isinstance(identifier, dict):
                identifier = identifier.get("value") or identifier.get("@id")
            loc = _parse_jsonld_location(post.get("jobLocation"))
            is_rem = post.get("jobLocationType") == "TELECOMMUTE" or None
            employment_type = post.get("employmentType") or ""
            if isinstance(employment_type, list):
                employment_type = ", ".join(str(kind) for kind in employment_type)
            job = _normalize_job(
                platform=platform,
                slug=slug,
                ext_id=str(identifier or job_url or post.get("title") or ""),
                company=comp,
                title=post.get("title") or "",
                apply_url=urljoin(page_url, str(job_url)),
                source_url=page_url,
                location=loc or ("Remote" if is_rem else ""),
                job_type=str(employment_type),
                raw_description=str(post.get("description") or ""),
                is_remote=is_rem,
                posted_at=post.get("datePosted"),
            )
            if job and job["id"] not in seen:
                seen.add(job["id"])
                jobs.append(job)
        if len(jobs) >= max_jobs:
            return jobs

    if jobs:
        return jobs

    for anchor in soup.find_all("a", href=True):
        href = anchor["href"].strip()
        if not href or href.startswith("#"):
            continue
        abs_url = urljoin(page_url, href).split("#", 1)[0]
        if not is_web_url(abs_url) or abs_url.rstrip("/") == page_url.rstrip("/"):
            continue
        path = urlparse(abs_url).path
        matched = link_re.search(path) if link_re else _JOB_DETAIL_RE.search(path)
        if not matched:
            continue
        title = _link_title(anchor)
        if not title:
            slug_part = path.rstrip("/").rsplit("/", 1)[-1]
            title = slug_part.replace("-", " ").replace("_", " ").strip()
        if _add_scraped_job(
            jobs, seen,
            platform=platform, slug=slug, company=company,
            title=title, apply_url=abs_url, source_url=page_url,
        ) and len(jobs) >= max_jobs:
            break
    return jobs


async def _scrape_html_jobs_async(
    page_html: str,
    page_url: str,
    *,
    platform: str,
    slug: str,
    company: str,
    link_re: re.Pattern[str] | None = None,
    max_jobs: int = 150,
) -> list[dict[str, Any]]:
    """Run the CPU-bound BeautifulSoup scrape off the event loop.

    Calling _scrape_html_jobs inline from async connectors serializes all
    HTML parsing onto the event loop, stalling every other sync worker.
    """
    return await asyncio.to_thread(
        _scrape_html_jobs,
        page_html,
        page_url,
        platform=platform,
        slug=slug,
        company=company,
        link_re=link_re,
        max_jobs=max_jobs,
    )


# ── Round 2 ATS connectors (verified live) ───────────────────────────────────


async def fetch_eightfold(client: httpx.AsyncClient, source: dict[str, Any]) -> dict[str, Any]:
    slug = source["slug"]
    host = f"{slug}.eightfold.ai"
    jobs: list[dict[str, Any]] = []
    seen: set[str] = set()
    meta: dict[str, Any] = {}
    total: int | None = None
    for start in (0, 100, 200):
        if total is not None and start >= total:
            break
        url = f"https://{host}/api/apply/v2/jobs?start={start}&num=100&sort_by=relevance"
        state, res = await _get_with_cache(client, url, source if start == 0 else {})
        if state != "ok" or res is None:
            if start == 0:
                return {"status": state}
            # A partial board is not a complete snapshot: reporting "ok" here
            # would make the sync engine close missing jobs that we never saw,
            # and reporting "gone" would permanently disable the source.
            return {"status": "error", "error": f"eightfold page {start // 100} fetch failed"}
        if start == 0:
            meta = _res_meta(res)
        data = res.json()
        if not isinstance(data, dict):
            raise ValueError("The job board returned an unexpected listings response")
        total = data.get("count") or total
        items = data.get("positions") or []
        if not isinstance(items, list):
            break
        if not items:
            break
        for it in items:
            if not isinstance(it, dict):
                continue
            jid = it.get("id") or it.get("ats_job_id")
            if jid is None or str(jid) in seen:
                continue
            apply_url = it.get("canonicalPositionUrl") or ""
            if apply_url and not apply_url.startswith("http"):
                apply_url = f"https://{host}/" + apply_url.lstrip("/")
            loc = it.get("location") or ", ".join(
                x for x in (it.get("locations") or []) if x
            )
            job = _normalize_job(
                platform="eightfold",
                slug=slug,
                ext_id=str(jid),
                company=source.get("name") or _clean_slug_name(slug),
                title=it.get("name") or it.get("posting_name") or "",
                apply_url=apply_url,
                location=loc,
                department=it.get("department") or it.get("business_unit") or "",
                raw_description=it.get("job_description") or "",
                workplace_type=it.get("work_location_option") or "",
                posted_at=it.get("t_create"),
            )
            if job:
                seen.add(str(jid))
                jobs.append(job)
        if len(items) < 100:
            break
    _check_snapshot(jobs)
    return {"status": "ok", "jobs": jobs, **meta}


def _jibe_org_name(value: Any, fallback: str) -> str:
    if isinstance(value, dict):
        return value.get("name") or fallback
    return str(value) if value else fallback


async def fetch_jibe(client: httpx.AsyncClient, source: dict[str, Any]) -> dict[str, Any]:
    host = source["slug"] if "." in source["slug"] else (
        urlparse(source.get("board_url") or "").hostname or source["slug"]
    )
    base = f"https://{host}"
    jobs: list[dict[str, Any]] = []
    seen: set[str] = set()
    meta: dict[str, Any] = {}
    total = 0
    for page in range(1, 6):
        url = f"{base}/api/jobs?page={page}&limit=100"
        state, res = await _get_with_cache(client, url, source if page == 1 else {})
        if state != "ok" or res is None:
            if page == 1:
                return {"status": state}
            # "error", not the raw state: a page-2 "gone" must not disable
            # the source via update_source_after_fetch.
            return {"status": "error", "error": f"jibe page {page} fetch failed"}
        if page == 1:
            meta = _res_meta(res)
        data = res.json()
        if not isinstance(data, dict):
            raise ValueError("The job board returned an unexpected listings response")
        wrappers = data.get("jobs") or []
        if not isinstance(wrappers, list) or not wrappers:
            break
        total = int(data.get("totalCount") or data.get("count") or total or 0)
        for wrapper in wrappers:
            it = wrapper.get("data") if isinstance(wrapper, dict) and isinstance(wrapper.get("data"), dict) else wrapper
            if not isinstance(it, dict):
                continue
            jid = it.get("req_id") or it.get("slug") or it.get("id")
            if jid is None or str(jid) in seen:
                continue
            apply_url = it.get("apply_url") or f"{base}/jobs/{it.get('slug') or jid}"
            loc = it.get("location_name") or ", ".join(
                x for x in (it.get("city"), it.get("state"), it.get("country")) if x
            )
            cats = it.get("categories") or []
            dept = ", ".join(
                c.get("name", "") for c in cats if isinstance(c, dict) and c.get("name")
            ) or (it.get("department") or "")
            sal_min = it.get("salary_min_value") or 0
            sal_max = it.get("salary_max_value") or 0
            sal = f"{sal_min}-{sal_max}".strip("-") if (sal_min or sal_max) else ""
            desc = "\n".join(
                x for x in (it.get("description"), it.get("responsibilities"), it.get("qualifications")) if x
            )
            job = _normalize_job(
                platform="jibe",
                slug=host,
                ext_id=str(jid),
                company=_jibe_org_name(it.get("hiring_organization"), source.get("name") or _clean_slug_name(host)),
                title=it.get("title") or "",
                apply_url=apply_url,
                location=loc,
                department=dept,
                job_type=it.get("employment_type") or "",
                salary=sal,
                raw_description=desc,
                is_remote=(str(it.get("location_type") or "").upper() == "REMOTE") or None,
                posted_at=it.get("posted_date"),
            )
            if job:
                seen.add(str(jid))
                jobs.append(job)
        if total and page * 100 >= total:
            break
        if len(wrappers) < 100:
            break
    _check_snapshot(jobs)
    return {"status": "ok", "jobs": jobs, **meta}


async def fetch_oraclecloud(client: httpx.AsyncClient, source: dict[str, Any]) -> dict[str, Any]:
    host = source["slug"] if "." in source["slug"] else (
        urlparse(source.get("board_url") or "").hostname or source["slug"]
    )
    # Oracle Cloud boards use different site numbers (CX_1, CX, CX_1001, …). Try
    # the most common ones until one returns a listing; never hard-code one.
    candidate_sites = ["CX_1", "CX", "CX_1001"]
    last_state = "error"
    last_error = ""
    jobs: list[dict[str, Any]] = []
    meta: dict[str, Any] = {}
    for site_index, site in enumerate(candidate_sites):
        url = (
            f"https://{host}/hcmRestApi/resources/latest/recruitingCEJobRequisitions"
            "?onlyData=true&expand=requisitionList.secondaryLocations,requisitionList.workLocation"
            f"&finder=findReqs;siteNumber={site},limit=100,offset=0,sortBy=POSTING_DATES_DESC"
        )
        # Conditional headers are only valid for the URL they were fetched
        # from; sending site 1's ETag to site 2 can yield a spurious 304.
        state, res = await _get_with_cache(client, url, source if site_index == 0 else {})
        if state != "ok" or res is None:
            last_state = state
            last_error = res is None and "no response" or ""
            continue
        if not meta:
            meta = _res_meta(res)
        data = res.json()
        if not isinstance(data, dict):
            raise ValueError("The job board returned an unexpected listings response")
        items = data.get("items") or []
        requisitions = items[0].get("requisitionList") if items and isinstance(items[0], dict) else []
        site_jobs = []
        for it in requisitions or []:
            if not isinstance(it, dict):
                continue
            jid = it.get("Id")
            if jid is None:
                continue
            loc = it.get("PrimaryLocation") or it.get("PrimaryLocationCountry") or ""
            if isinstance(loc, dict):
                loc = loc.get("Name") or loc.get("Country") or ""
            job = _normalize_job(
                platform="oraclecloud",
                slug=host,
                ext_id=str(jid),
                company=source.get("name") or _clean_slug_name(host),
                title=it.get("Title") or "",
                apply_url=f"https://{host}/hcmUI/CandidateExperience/en/sites/{site}/job/{jid}",
                location=str(loc),
                department=it.get("Department") or it.get("JobFamily") or "",
                job_type=it.get("JobType") or it.get("WorkerType") or "",
                workplace_type=it.get("WorkplaceTypeCode") or "",
                raw_description=it.get("ShortDescriptionStr") or it.get("ExternalDescriptionStr") or "",
                posted_at=it.get("PostedDate"),
            )
            if job:
                site_jobs.append(job)
        if site_jobs:
            jobs = site_jobs
            last_state = "ok"
            break
        last_state = "ok"
        last_error = ""
    if last_state != "ok":
        return {"status": last_state, "error": last_error or "oraclecloud listing empty"}
    _check_snapshot(jobs)
    return {"status": "ok", "jobs": jobs, **meta}


async def fetch_softgarden(client: httpx.AsyncClient, source: dict[str, Any]) -> dict[str, Any]:
    host = source["slug"] if "." in source["slug"] else f"{source['slug']}.softgarden.io"
    base = f"https://{host}"
    state, res = await _fetch_html(client, base + "/", source)
    if state != "ok" or res is None:
        return {"status": state}
    jobs = await _scrape_html_jobs_async(
        res.text, base + "/", platform="softgarden", slug=host,
        company=source.get("name") or _clean_slug_name(host),
        link_re=re.compile(r"/job/(\d+)/([^/?#]+)"),
    )
    return {"status": "ok", "jobs": jobs, **_res_meta(res)}


async def fetch_jazzhr(client: httpx.AsyncClient, source: dict[str, Any]) -> dict[str, Any]:
    slug = source["slug"]
    base = f"https://{slug}.applytojob.com"
    url = base + "/apply/jobs"
    state, res = await _fetch_html(client, url, source)
    if state != "ok" or res is None:
        return {"status": state}
    jobs = await _scrape_html_jobs_async(
        res.text, url, platform="jazzhr", slug=slug,
        company=source.get("name") or _clean_slug_name(slug),
        link_re=re.compile(r"/apply/jobs/details/([\w]+)"),
    )
    return {"status": "ok", "jobs": jobs, **_res_meta(res)}


async def fetch_jobvite(client: httpx.AsyncClient, source: dict[str, Any]) -> dict[str, Any]:
    slug = source["slug"]
    url = f"https://jobs.jobvite.com/{slug}/jobs"
    state, res = await _fetch_html(client, url, source)
    if state != "ok" or res is None:
        return {"status": state}
    jobs = await _scrape_html_jobs_async(
        res.text, url, platform="jobvite", slug=slug,
        company=source.get("name") or _clean_slug_name(slug),
        link_re=re.compile(rf"/{re.escape(slug)}/job/([\w]+)"),
    )
    return {"status": "ok", "jobs": jobs, **_res_meta(res)}


async def fetch_jobscore(client: httpx.AsyncClient, source: dict[str, Any]) -> dict[str, Any]:
    slug = source["slug"]
    url = f"https://careers.jobscore.com/careers/{slug}"
    state, res = await _fetch_html(client, url, source)
    if state != "ok" or res is None:
        return {"status": state}
    jobs = await _scrape_html_jobs_async(
        res.text, url, platform="jobscore", slug=slug,
        company=source.get("name") or _clean_slug_name(slug),
        link_re=re.compile(rf"/careers/{re.escape(slug)}/jobs/([\w-]+)"),
    )
    return {"status": "ok", "jobs": jobs, **_res_meta(res)}


async def fetch_icims(client: httpx.AsyncClient, source: dict[str, Any]) -> dict[str, Any]:
    slug = source["slug"]
    host = slug if "." in slug else f"{slug}.icims.com"
    url = f"https://{host}/jobs/search?ss=1"
    state, res = await _fetch_html(client, url, source)
    if state != "ok" or res is None:
        return {"status": state}
    jobs = await _scrape_html_jobs_async(
        res.text, url, platform="icims", slug=slug,
        company=source.get("name") or _clean_slug_name(host),
        link_re=re.compile(r"/jobs/(\d+)/([^/?#]+)"),
    )
    return {"status": "ok", "jobs": jobs, **_res_meta(res)}


async def fetch_successfactors(client: httpx.AsyncClient, source: dict[str, Any]) -> dict[str, Any]:
    slug = source["slug"]
    host = slug if "." in slug else slug
    url = f"https://{host}/search/?q="
    state, res = await _fetch_html(client, url, source)
    if state != "ok" or res is None:
        return {"status": state}
    jobs = await _scrape_html_jobs_async(
        res.text, url, platform="successfactors", slug=slug,
        company=source.get("name") or _clean_slug_name(host),
        link_re=re.compile(r"/job/([^/]+)/(\d+)/"),
    )
    return {"status": "ok", "jobs": jobs, **_res_meta(res)}


async def fetch_generic_ats(client: httpx.AsyncClient, source: dict[str, Any]) -> dict[str, Any]:
    """Best-effort HTML/JSON-LD scrape shared by platforms without a dedicated API."""
    from db import _format_board_url

    platform = source["platform"]
    slug = source["slug"]
    url = source.get("board_url") or _format_board_url(platform, slug)
    state, res = await _fetch_html(client, url, source)
    if state != "ok" or res is None:
        return {"status": state}
    final_url = str(res.url)
    jobs = await _scrape_html_jobs_async(
        res.text, final_url, platform=platform, slug=slug,
        company=source.get("name") or _clean_slug_name(slug),
    )
    return {"status": "ok", "jobs": jobs, **_res_meta(res)}


def _iter_jsonld_postings(obj: Any) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    if isinstance(obj, list):
        for item in obj:
            found.extend(_iter_jsonld_postings(item))
    elif isinstance(obj, dict):
        t = obj.get("@type")
        types = t if isinstance(t, list) else [t]
        if any(kind in ("JobPosting", "https://schema.org/JobPosting", "http://schema.org/JobPosting") for kind in types):
            found.append(obj)
        for key in ("@graph", "itemListElement", "mainEntity", "item"):
            if key in obj:
                found.extend(_iter_jsonld_postings(obj[key]))
    return found


def _parse_jsonld_location(loc: Any) -> str:
    if isinstance(loc, list):
        return "; ".join(x for x in (_parse_jsonld_location(i) for i in loc) if x)
    if isinstance(loc, dict):
        addr = loc.get("address") if isinstance(loc.get("address"), dict) else loc
        country = addr.get("addressCountry")
        if isinstance(country, dict):
            country = country.get("name") or country.get("identifier")
        parts = [addr.get("addressLocality"), addr.get("addressRegion"), country]
        return ", ".join(str(p) for p in parts if p)
    return str(loc) if loc else ""


def _looks_like_job_link(url: str, label: str) -> bool:
    """Determine if a link likely refers to a job posting.

    Requires either a job-shaped path segment or a known job query parameter so
    that navigation/footer links (for example ``/blog/2026-launch``) are not
    scraped as postings.
    """
    parsed = urlparse(url)
    skip_labels = {
        "apply", "apply now", "view jobs", "all jobs", "learn more",
        "see openings", "open positions", "home", "dashboard", "my account",
        "post a job", "recruiter", "employer", "candidate",
    }
    if label.casefold() in skip_labels:
        return False

    if any(key in parse_qs(parsed.query) for key in ("gh_jid", "jobId", "job_id", "jvjid")):
        return True

    match = _LISTING_PATH_RE.search(parsed.path.rstrip("/"))
    if not match:
        return False

    last_part = match.group(1).rsplit("/", 1)[-1].casefold()
    return last_part not in {
        "about", "benefits", "culture", "faq", "jobs", "list", "openings",
        "open-positions", "privacy", "search", "teams", "terms",
    }



def _extract_custom_page_jobs(page_html: str, url: str, company_name: str, slug: str) -> list[dict[str, Any]]:
    """CPU-bound JSON-LD/link extraction for custom career pages (run in a thread)."""
    soup = BeautifulSoup(page_html, "html.parser")
    recruiting_contacts = " ".join(extract_hr_emails(page_html, only_recruiting=True))

    jobs: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    # 1. Try JSON-LD JobPosting schema first (most modern career pages)
    for script in soup.find_all("script", type="application/ld+json"):
        raw_json = (script.string or "").strip()
        try:
            parsed = json.loads(raw_json)
        except json.JSONDecodeError:
            try:
                parsed = json.loads(html.unescape(raw_json))
            except json.JSONDecodeError:
                continue
        for post in _iter_jsonld_postings(parsed):
            org = post.get("hiringOrganization")
            comp = org.get("name") if isinstance(org, dict) and org.get("name") else company_name
            job_url = post.get("url") or url
            identifier = post.get("identifier")
            if isinstance(identifier, dict):
                identifier = identifier.get("value") or identifier.get("@id")
            loc = _parse_jsonld_location(post.get("jobLocation"))
            is_rem = post.get("jobLocationType") == "TELECOMMUTE" or None
            employment_type = post.get("employmentType") or ""
            if isinstance(employment_type, list):
                employment_type = ", ".join(str(kind) for kind in employment_type)
            job = _normalize_job(
                platform="custom",
                slug=slug,
                ext_id=str(identifier or post.get("url") or post.get("title") or ""),
                company=comp,
                title=post.get("title") or "",
                apply_url=urljoin(url, str(job_url)),
                source_url=url,
                location=loc or ("Remote" if is_rem else ""),
                job_type=str(employment_type),
                raw_description=str(post.get("description") or ""),
                extra_email_texts=(recruiting_contacts,),
                is_remote=is_rem,
                posted_at=post.get("datePosted"),
            )
            if job and job["id"] not in seen_ids:
                seen_ids.add(job["id"])
                jobs.append(job)

    # 2. Fallback: extract from job-linking pages if JSON-LD found nothing
    if not jobs:
        seen_urls: set[str] = set()
        for a in soup.find_all("a", href=True):
            href = a["href"].strip()
            text = " ".join(a.get_text(" ", strip=True).split())
            if not 3 <= len(text) <= 140:
                continue
            if not href or href.startswith("#"):
                continue
            abs_url = urljoin(url, href).split("#", 1)[0]
            if abs_url in seen_urls or abs_url.rstrip("/") == url.rstrip("/") or not is_web_url(abs_url):
                continue
            if not _looks_like_job_link(abs_url, text):
                continue
            seen_urls.add(abs_url)
            job = _normalize_job(
                platform="custom",
                slug=slug,
                ext_id=abs_url,
                company=company_name,
                title=text,
                apply_url=abs_url,
                source_url=url,
                extra_email_texts=(recruiting_contacts,),
            )
            if job:
                jobs.append(job)
            if len(jobs) >= 80:
                break
    return jobs


async def fetch_custom_career_page(client: httpx.AsyncClient, source: dict[str, Any]) -> dict[str, Any]:
    url = source["board_url"]
    state, res = await _get_with_cache(client, url, source, accept="text/html,application/xhtml+xml")
    if state != "ok" or res is None:
        return {"status": state}
    url = str(res.url)
    page_html = res.text
    host = urlparse(url).netloc
    company_name = source.get("name") or host.replace("www.", "").split(".")[0].title()
    jobs = await asyncio.to_thread(_extract_custom_page_jobs, page_html, url, company_name, source["slug"])
    return {"status": "ok", "jobs": jobs, **_res_meta(res)}


def detect_source_from_url(raw_url: str) -> tuple[str, str, str, str]:
    """Auto-detect ATS platform and slug from any pasted career page or portal URL.

    Returns (platform, slug, company_name, normalized_board_url).
    """
    url = raw_url.strip()
    if url.startswith("//"):
        url = f"https:{url}"
    elif not re.match(r"[a-z][a-z0-9+.-]*://", url, re.I):
        url = f"https://{url}"
    if not is_web_url(url):
        raise ValueError("Enter a valid HTTP or HTTPS job board URL")
    parsed = urlparse(url)
    host = parsed.hostname or ""
    if "." not in host and ":" not in host:
        raise ValueError("Enter a job board URL with a domain name")
    if _hostname_resolves_private(host):
        raise ValueError("Enter a public job board URL")
    parts = [p for p in parsed.path.split("/") if p]
    url = urlunparse(parsed._replace(fragment=""))

    if host in ("greenhouse.io", "boards.greenhouse.io", "job-boards.greenhouse.io", "boards-api.greenhouse.io"):
        if parts[:2] == ["v1", "boards"]:
            slug = parts[2] if len(parts) >= 3 else ""
        elif parts[:1] == ["embed"]:
            slug = parse_qs(parsed.query).get("for", [""])[0]
        else:
            slug = parts[0] if parts else ""
        if re.fullmatch(r"[\w.-]+", slug):
            return "greenhouse", slug, _clean_slug_name(slug), f"https://boards.greenhouse.io/{slug}"
    if host in ("jobs.lever.co", "jobs.eu.lever.co", "api.lever.co", "api.eu.lever.co") and parts:
        api_path = parts[:2] == ["v0", "postings"]
        slug = (parts[2] if len(parts) >= 3 else "") if api_path else parts[0]
        if slug:
            region = ".eu" if ".eu." in host else ""
            return "lever", slug, _clean_slug_name(slug), f"https://jobs{region}.lever.co/{slug}"
    if host in ("ashbyhq.com", "jobs.ashbyhq.com") and parts:
        slug = parts[0]
        return "ashby", slug, _clean_slug_name(slug), f"https://jobs.ashbyhq.com/{slug}"
    if host == "apply.workable.com" and parts and parts[0] != "j":
        slug = parts[0]
        return "workable", slug, _clean_slug_name(slug), f"https://apply.workable.com/{slug}"
    if host in ("careers.smartrecruiters.com", "jobs.smartrecruiters.com") and parts:
        slug = parts[0]
        return "smartrecruiters", slug, _clean_slug_name(slug), f"https://careers.smartrecruiters.com/{slug}"
    if host.endswith(".recruitee.com"):
        slug = host.removesuffix(".recruitee.com")
        return "recruitee", slug, _clean_slug_name(slug), f"https://{host}"
    if host.endswith(".pinpointhq.com"):
        slug = host.removesuffix(".pinpointhq.com")
        return "pinpoint", slug, _clean_slug_name(slug), f"https://{host}"
    if host.endswith(".breezy.hr"):
        slug = host.removesuffix(".breezy.hr")
        return "breezy", slug, _clean_slug_name(slug), f"https://{host}"
    if host.endswith(".bamboohr.com"):
        slug = host.removesuffix(".bamboohr.com")
        return "bamboohr", slug, _clean_slug_name(slug), f"https://{host}/careers"
    if host.endswith(".myworkdayjobs.com"):
        locale, site = _workday_board_parts(parsed.path)
        path = "/".join(part for part in (locale, site) if part) if site else ""
        return "workday", host, _clean_slug_name(host), f"https://{host}/{path}".rstrip("/")
    if host.endswith(".teamtailor.com"):
        return "teamtailor", host, _clean_slug_name(host), f"https://{host}"
    if re.fullmatch(r".+\.jobs\.personio\.(?:de|com)", host):
        return "personio", host, _clean_slug_name(host), f"https://{host}"

    if host.endswith(".eightfold.ai"):
        slug = host.removesuffix(".eightfold.ai")
        return "eightfold", slug, _clean_slug_name(slug), f"https://{host}"
    if host.endswith(".applytojob.com"):
        slug = host.removesuffix(".applytojob.com")
        return "jazzhr", slug, _clean_slug_name(slug), f"https://{host}/apply/jobs"
    if host == "jobs.jobvite.com" and parts:
        slug = parts[0]
        return "jobvite", slug, _clean_slug_name(slug), f"https://jobs.jobvite.com/{slug}/jobs"
    if host == "careers.jobscore.com" and parts[:1] == ["careers"] and len(parts) >= 2:
        slug = parts[1]
        return "jobscore", slug, _clean_slug_name(slug), f"https://careers.jobscore.com/careers/{slug}"
    if host.endswith(".icims.com"):
        return "icims", host, _clean_slug_name(host), f"https://{host}/jobs/search?ss=1"
    if host.endswith(".softgarden.io"):
        return "softgarden", host, _clean_slug_name(host), f"https://{host}"
    if host.endswith(".oraclecloud.com"):
        return "oraclecloud", host, _clean_slug_name(host), f"https://{host}"
    if host == "join.com" and parts[:1] == ["companies"] and len(parts) >= 2:
        slug = parts[1]
        return "join", slug, _clean_slug_name(slug), f"https://join.com/companies/{slug}"
    if host == "www.governmentjobs.com" and parts[:1] == ["careers"] and len(parts) >= 2:
        slug = parts[1]
        return "governmentjobs", slug, _clean_slug_name(slug), f"https://www.governmentjobs.com/careers/{slug}"
    if host.endswith(".recruiterbox.com"):
        slug = host.removesuffix(".recruiterbox.com")
        return "recruiterbox", slug, _clean_slug_name(slug), f"https://{host}/jobs"
    if host.endswith(".dayforcehcm.com"):
        slug = host.removesuffix(".dayforcehcm.com")
        return "dayforce", slug, _clean_slug_name(slug), f"https://{host}/CandidatePortal"
    if host.endswith(".csod.com"):
        slug = host.removesuffix(".csod.com")
        return "cornerstone", slug, _clean_slug_name(slug), f"https://{host}/"
    if host.endswith(".crelate.com"):
        slug = host.removesuffix(".crelate.com")
        return "crelate", slug, _clean_slug_name(slug), f"https://{host}/portal/default"
    if host.endswith(".gohire.io"):
        slug = host.removesuffix(".gohire.io")
        return "gohire", slug, _clean_slug_name(slug), f"https://{host}/jobs"
    if host.endswith(".taleo.net"):
        slug = host.removesuffix(".taleo.net")
        return "taleo", slug, _clean_slug_name(slug), f"https://{host}/careersection/"
    if host.endswith(".phenompro.com"):
        return "phenom", host, _clean_slug_name(host), f"https://{host}"
    if host == "recruiting.paylocity.com" and parts[:2] == ["Recruiting", "Jobs"] and parts:
        slug = parts[-1]
        return "paylocity", slug, _clean_slug_name(slug), f"https://{host}/Recruiting/Jobs/All/{slug}"
    if host == "www.paycomonline.net":
        client_key = parse_qs(parsed.query).get("clientkey", [""])[0]
        if client_key:
            return "paycom", client_key, _clean_slug_name(client_key), f"https://{host}/v4/ats/web.php/jobs?clientkey={client_key}"
    if host == "recruiting.ultipro.com" and len(parts) >= 3 and parts[1] == "JobBoard":
        slug = f"{host}:{parts[0]}:{parts[2]}"
        return "ukg", slug, _clean_slug_name(parts[0]), f"https://{host}/{parts[0]}/JobBoard/{parts[2]}"
    if host.endswith("usajobs.gov"):
        agency = parse_qs(parsed.query).get("hiringAgency", [""])[0]
        return "usajobs", agency or "all", "USAJOBS", url

    slug = re.sub(r"[^a-z0-9._-]+", "-", f"{host}{parsed.path}".lower()).strip("-")[:120]
    name = host.replace("www.", "").split(".")[0].title()
    return "custom", slug or host, name, url


ConnectorFn = Callable[[httpx.AsyncClient, dict[str, Any]], Coroutine[Any, Any, dict[str, Any]]]

CONNECTORS: dict[str, ConnectorFn] = {
    "himalayas": fetch_himalayas,
    "jobicy": fetch_jobicy,
    "remotive": fetch_remotive,
    "arbeitnow": fetch_arbeitnow,
    "remoteok": fetch_remoteok,
    # Indian portals (verified live)
    "instahyre": fetch_instahyre,
    "cutshort": fetch_cutshort,
    "internshala": fetch_internshala,
    "hasjob": fetch_hasjob,
    "freshersworld": fetch_freshersworld,
    "workingnomads": fetch_workingnomads,
    "hnjobs": fetch_hnjobs,
    "greenhouse": fetch_greenhouse,
    "lever": fetch_lever,
    "ashby": fetch_ashby,
    "workable": fetch_workable,
    "recruitee": fetch_recruitee,
    "pinpoint": fetch_pinpoint,
    "breezy": fetch_breezy,
    "personio": fetch_personio,
    "smartrecruiters": fetch_smartrecruiters,
    "bamboohr": fetch_bamboohr,
    "workday": fetch_workday,
    "teamtailor": fetch_teamtailor,
    # Round 2 verified connectors
    "eightfold": fetch_eightfold,
    "jibe": fetch_jibe,
    "oraclecloud": fetch_oraclecloud,
    "softgarden": fetch_softgarden,
    "jazzhr": fetch_jazzhr,
    "jobvite": fetch_jobvite,
    "jobscore": fetch_jobscore,
    "icims": fetch_icims,
    "successfactors": fetch_successfactors,
    # Best-effort HTML/JSON-LD scraping for the remaining long tail
    "join": fetch_generic_ats,
    "recruiterbox": fetch_generic_ats,
    "paylocity": fetch_generic_ats,
    "paycom": fetch_generic_ats,
    "ukg": fetch_generic_ats,
    "dayforce": fetch_generic_ats,
    "governmentjobs": fetch_generic_ats,
    "phenom": fetch_generic_ats,
    "cornerstone": fetch_generic_ats,
    "crelate": fetch_generic_ats,
    "gohire": fetch_generic_ats,
    "comeet": fetch_generic_ats,
    "taleo": fetch_generic_ats,
    "usajobs": fetch_generic_ats,
    "dark": fetch_generic_ats,
    "custom": fetch_custom_career_page,
}


async def fetch_source(client: httpx.AsyncClient, source: dict[str, Any]) -> dict[str, Any]:
    """Dispatch a source row to its async connector."""
    fn = CONNECTORS.get(source["platform"])
    if not fn:
        return {"status": "error", "error": f"Unsupported platform: {source['platform']}"}
    return await fn(client, source)


_PLACEHOLDER_VALUES = {"", "unavailable", "n/a", "none", "null", "unspecified"}


def _clean_non_placeholder(value: Any) -> str:
    text = strip_html(str(value)) if value is not None else ""
    return "" if text.casefold() in _PLACEHOLDER_VALUES else text


async def _fetch_public_html(
    client: httpx.AsyncClient, url: str, headers: dict[str, str]
) -> httpx.Response | None:
    """GET ``url`` following redirects manually, refusing any hop that is a
    non-public URL or resolves to a private/loopback address (SSRF guard for
    user-supplied apply URLs)."""
    current = url
    for _ in range(6):
        if not is_web_url(current):
            return None
        host = urlparse(current).hostname or ""
        if await asyncio.to_thread(_hostname_resolves_private, host):
            return None
        res = await client.get(current, headers=headers, follow_redirects=False)
        if 300 <= res.status_code < 400:
            location = res.headers.get("location")
            if not location:
                return None
            current = urljoin(current, location)
            continue
        return res
    return None


_BAMBOOHR_DETAIL_RE = re.compile(r"/careers/(\d+)(?:[/?#]|$)")
_ORACLECLOUD_DETAIL_RE = re.compile(r"/sites/([^/]+)/job/(\d+)(?:[/?#]|$)")


async def _fetch_public_json(
    client: httpx.AsyncClient, url: str
) -> dict[str, Any] | None:
    """Fetch JSON from a public HTTPS detail endpoint (reusing SSRF guards)."""
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "application/json",
        "Accept-Encoding": "gzip, deflate",
    }
    res = await _fetch_public_html(client, url, headers)
    if res is None or res.status_code >= 400:
        return None
    try:
        data = res.json()
    except Exception:
        return None
    return data if isinstance(data, dict) else None


async def _enrich_bamboohr(
    client: httpx.AsyncClient, job_row: dict[str, Any], apply_url: str
) -> dict[str, Any] | None:
    parsed_url = urlparse(apply_url)
    host = (parsed_url.hostname or "").lower()
    m = _BAMBOOHR_DETAIL_RE.search(parsed_url.path)
    if not host or not m:
        return None
    detail_url = f"https://{host}/careers/{m.group(1)}/detail"
    data = await _fetch_public_json(client, detail_url)
    if not data:
        return None
    result = data.get("result") or {}
    jo = result.get("jobOpening") if isinstance(result, dict) else None
    if not isinstance(jo, dict):
        jo = result if isinstance(result, dict) else {}
    raw_desc = str(jo.get("description") or "")
    if not raw_desc.strip():
        return None
    loc_obj = jo.get("location") or jo.get("atsLocation") or {}
    loc = ""
    if isinstance(loc_obj, dict):
        loc = ", ".join(
            str(x).strip()
            for x in (
                loc_obj.get("city"),
                loc_obj.get("state") or loc_obj.get("province"),
                loc_obj.get("addressCountry") or loc_obj.get("country"),
            )
            if x
        )
    loc_type = str(jo.get("locationType") or "").strip().lower()
    is_remote = True if (jo.get("isRemote") or loc_type == "remote") else None
    return await asyncio.to_thread(
        _finalize_enriched_job,
        job_row,
        apply_url,
        raw_description=raw_desc,
        title=_clean_job_title(str(jo.get("jobOpeningName") or job_row.get("title") or "")),
        company=(job_row.get("company") or "").strip(),
        location=loc or (job_row.get("location") or "").strip(),
        job_type=str(jo.get("employmentType") or jo.get("employmentStatusLabel") or job_row.get("job_type") or "").strip(),
        department=str(jo.get("departmentLabel") or job_row.get("department") or "").strip(),
        salary_hint=str(jo.get("compensation") or "").strip(),
        experience_hint=str(jo.get("minimumExperience") or "").strip(),
        is_remote=is_remote,
    )


async def _enrich_oraclecloud(
    client: httpx.AsyncClient, job_row: dict[str, Any], apply_url: str
) -> dict[str, Any] | None:
    parsed_url = urlparse(apply_url)
    host = (parsed_url.hostname or "").lower()
    m = _ORACLECLOUD_DETAIL_RE.search(parsed_url.path)
    if not host or not m:
        return None
    site, jid = m.group(1), m.group(2)
    detail_url = (
        f"https://{host}/hcmRestApi/resources/latest/recruitingCEJobRequisitionDetails"
        f'?expand=all&onlyData=true&finder=ById;Id="{jid}",siteNumber="{site}"'
    )
    data = await _fetch_public_json(client, detail_url)
    if not data:
        return None
    items = data.get("items") or []
    it = items[0] if items and isinstance(items[0], dict) else None
    if not it:
        return None
    parts = [
        str(it.get(k) or "").strip()
        for k in ("ExternalDescriptionStr", "ExternalResponsibilitiesStr", "ExternalQualificationsStr")
        if str(it.get(k) or "").strip()
    ]
    if not parts and str(it.get("CorporateDescriptionStr") or "").strip():
        parts = [str(it.get("CorporateDescriptionStr")).strip()]
    raw_desc = "\n".join(parts)
    if not raw_desc.strip():
        return None
    loc = str(it.get("PrimaryLocation") or job_row.get("location") or "").strip()
    wp = str(it.get("WorkplaceTypeCode") or "").strip().upper()
    is_remote = True if "REMOTE" in wp else None
    contact_email = str(it.get("ExternalContactEmail") or "").strip()
    return await asyncio.to_thread(
        _finalize_enriched_job,
        job_row,
        apply_url,
        raw_description=raw_desc,
        title=_clean_job_title(str(it.get("Title") or job_row.get("title") or "")),
        company=(job_row.get("company") or "").strip(),
        location=loc,
        job_type=str(it.get("JobSchedule") or it.get("ContractType") or it.get("JobType") or job_row.get("job_type") or "").strip(),
        department=str(it.get("Category") or it.get("JobFamily") or job_row.get("department") or "").strip(),
        is_remote=is_remote,
        extra_hr_text=contact_email,
    )


async def enrich_job_detail(
    client: httpx.AsyncClient,
    job_row: dict[str, Any],
) -> dict[str, Any] | None:
    """Fetch a job's apply_url on demand to fill missing description, location, and work mode."""
    apply_url = (job_row.get("apply_url") or "").strip()
    if not is_web_url(apply_url):
        return None
    host = (urlparse(apply_url).hostname or "").lower()
    if host in ("localhost", "127.0.0.1") or host.endswith(".example.com") or host == "example.com":
        return None

    platform = (job_row.get("platform") or "").strip().lower()
    if platform == "bamboohr" or (host.endswith(".bamboohr.com") and _BAMBOOHR_DETAIL_RE.search(apply_url)):
        enriched = await _enrich_bamboohr(client, job_row, apply_url)
        if enriched:
            return enriched
    if platform == "oraclecloud" or _ORACLECLOUD_DETAIL_RE.search(apply_url):
        enriched = await _enrich_oraclecloud(client, job_row, apply_url)
        if enriched:
            return enriched

    headers = {"User-Agent": USER_AGENT, "Accept": "text/html,application/xhtml+xml", "Accept-Encoding": "gzip, deflate"}
    res = await _fetch_public_html(client, apply_url, headers)
    if res is None or res.status_code >= 400:
        return None

    page_html = res.text
    final_url = str(res.url)
    soup = BeautifulSoup(page_html, "html.parser")

    # iCIMS wraps job pages inside an iframe (?in_iframe=1).
    iframe = soup.select_one("iframe[src*='in_iframe=1'], iframe#icims_content_iframe")
    if iframe and iframe.get("src"):
        iframe_url = urljoin(final_url, iframe["src"])
        if is_web_url(iframe_url):
            res2 = await _fetch_public_html(client, iframe_url, headers)
            if res2 is not None and res2.status_code < 400 and len(res2.text) > 200:
                page_html = res2.text
                final_url = str(res2.url)

    return await asyncio.to_thread(_build_enriched_job_detail, page_html, job_row, apply_url)


def _build_enriched_job_detail(page_html: str, job_row: dict[str, Any], apply_url: str) -> dict[str, Any] | None:
    """CPU-bound parse/build tail for enrich_job_detail (run via asyncio.to_thread)."""
    soup = BeautifulSoup(page_html, "html.parser")
    title = _clean_job_title(job_row.get("title") or "")
    company = (job_row.get("company") or "").strip()
    location = (job_row.get("location") or "").strip()
    job_type = (job_row.get("job_type") or "").strip()
    department = (job_row.get("department") or "").strip()
    salary_hint = ""
    raw_description = ""
    is_remote: bool | None = None

    for script in soup.find_all("script", type="application/ld+json"):
        raw_json = (script.string or "").strip()
        if not raw_json:
            continue
        try:
            parsed = json.loads(raw_json)
        except json.JSONDecodeError:
            try:
                parsed = json.loads(html.unescape(raw_json))
            except json.JSONDecodeError:
                continue
        postings = _iter_jsonld_postings(parsed)
        if not postings:
            continue
        post = postings[0]
        ld_title = _clean_job_title(str(post.get("title") or ""))
        if ld_title and ld_title.casefold() not in _PLACEHOLDER_VALUES:
            title = ld_title
        org = post.get("hiringOrganization")
        if isinstance(org, dict) and _clean_non_placeholder(org.get("name")):
            company = _clean_non_placeholder(org.get("name"))
        ld_loc = _clean_non_placeholder(_parse_jsonld_location(post.get("jobLocation")))
        if ld_loc:
            location = ld_loc
        if post.get("jobLocationType") == "TELECOMMUTE":
            is_remote = True
        ld_emp = post.get("employmentType")
        if isinstance(ld_emp, list):
            ld_emp = ", ".join(str(x) for x in ld_emp if x)
        if _clean_non_placeholder(ld_emp) and not job_type:
            job_type = _clean_non_placeholder(ld_emp)
        ld_desc = _clean_non_placeholder(post.get("description"))
        if ld_desc and len(ld_desc) > 40:
            raw_description = str(post.get("description"))
        break

    if not raw_description:
        # Extract iCIMS structured header fields (Category, Salary Range, Position Type)
        # before stripping header/nav chrome from the description body.
        for dl in soup.select(".iCIMS_JobHeaderField, .iCIMS_JobHeaderTag"):
            label_el = dl.select_one("dt, .iCIMS_JobHeaderTagLabel, span")
            val_el = dl.select_one("dd, .iCIMS_JobHeaderData, span:last-child")
            if not label_el or not val_el or label_el is val_el:
                continue
            label = label_el.get_text(" ", strip=True).casefold()
            val = val_el.get_text(" ", strip=True)
            if not val or val.casefold() in _PLACEHOLDER_VALUES:
                continue
            if "category" in label and not department:
                department = val
            elif "salary" in label and not salary_hint:
                salary_hint = val
            elif "position type" in label and not job_type:
                job_type = val
            elif "location" in label and not location:
                location = val

        for selector in (
            ".iCIMS_JobContent",
            "[itemprop='description']",
            ".job-description",
            ".posting-description",
            ".job_description",
            "article",
            "main",
        ):
            node = soup.select_one(selector)
            if node:
                for hidden in node.select(
                    "script, style, nav, footer, .iCIMS_JobHeaderGroup, "
                    ".iCIMS_JobOptions, .iCIMS_MessageBox, .iCIMS_ErrorMessage, "
                    ".iCIMS_Logo, .iCIMS_JobFooter, .iCIMS_JobsTable, "
                    ".iCIMS_ShareContainer, .iCIMS_Navigation, .sr-only"
                ):
                    hidden.decompose()
                candidate = node.get_text("\n", strip=True)
                if len(candidate) > 80:
                    raw_description = str(node)
                    break

    return _finalize_enriched_job(
        job_row,
        apply_url,
        raw_description=raw_description,
        title=title,
        company=company,
        location=location,
        job_type=job_type,
        department=department,
        salary_hint=salary_hint,
        is_remote=is_remote,
        extra_hr_text=page_html,
    )


def _finalize_enriched_job(
    job_row: dict[str, Any],
    apply_url: str,
    *,
    raw_description: str,
    title: str,
    company: str,
    location: str,
    job_type: str,
    department: str,
    salary_hint: str = "",
    experience_hint: str = "",
    is_remote: bool | None = None,
    extra_hr_text: str = "",
) -> dict[str, Any] | None:
    """Shared HTML-strip, boilerplate-clean, and metadata-extract tail."""
    desc = strip_html(raw_description)
    # Strip leftover iCIMS footer/share boilerplate lines if present.
    if desc:
        cleaned_lines = [
            ln for ln in desc.splitlines()
            if not re.match(
                r"^(?:Options|Apply for this job|Apply|Share|Refer a friend|Refer|"
                r"Sorry the Share function.*|Share on your newsfeed|"
                r"Software Powered by ICIMS|www\.icims\.com)$",
                ln.strip(),
                re.I,
            )
        ]
        desc = "\n".join(cleaned_lines).strip()
    if not desc or desc.casefold() in _PLACEHOLDER_VALUES:
        return None

    hr_emails = extract_hr_emails(extra_hr_text, desc)
    work_mode = infer_work_mode(location, title, desc, is_remote=is_remote)
    salary = (job_row.get("salary") or "").strip() or salary_hint or extract_salary(desc)
    experience = (job_row.get("experience") or "").strip() or experience_hint or extract_experience(desc)
    existing_skills = json.loads(job_row.get("skills_json") or "[]") if isinstance(job_row.get("skills_json"), str) else []
    skills = extract_skills(f"{title}\n{desc}", extra_tags=existing_skills)
    chash = compute_content_hash(
        title, company, location, apply_url, desc[:25000],
        department=department, skills=skills,
    )
    return {
        "title": title,
        "company": company,
        "location": location,
        "work_mode": work_mode,
        "job_type": job_type,
        "department": department,
        "salary": salary,
        "experience": experience,
        "hr_emails": hr_emails,
        "skills": skills,
        "description": desc[:25000],
        "content_hash": chash,
    }
