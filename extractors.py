"""Fast HTML cleaning, HR email, salary, work-mode, and skill extractors."""

from __future__ import annotations

import hashlib
import html
import re
from typing import Iterable

_TAG_RE = re.compile(r"</?[a-z][a-z0-9:-]*(?:\s[^<>]*?)?/?>", re.I)
_HIDDEN_HTML_RE = re.compile(r"<!--[\s\S]*?-->|<(script|style)\b[^>]*>.*?(?:</\1\s*>|\Z)", re.I | re.S)
_WS_RE = re.compile(r"\s+")
_BREAK_TAG_RE = re.compile(r"</?(?:p|div|li|br|h[1-6]|tr|td|th|section|article)\b[^<>]*>", re.I)

_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,15}\b")
_IGNORE_EMAIL_DOMAINS = {
    "example.com",
    "example.org",
    "domain.com",
    "company.com",
    "email.com",
    "sentry.io",
    "sentry.wixpress.com",
    "wixpress.com",
    "github.com",
    "w3.org",
    "schema.org",
    "placeholder.com",
}
_IGNORE_EMAIL_LOCAL = {"noreply", "no-reply", "donotreply", "do-not-reply", "mailer-daemon", "postmaster"}
_IGNORE_EMAIL_EXT = (".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".css", ".js")
_RECRUITING_LOCAL_RE = re.compile(
    r"(?:^|[._+-])(?:careers?|jobs?|hr|recruit\w*|talent\w*|hiring|people|apply|staffing)(?:$|[._+-])"
)

_SALARY_RE = re.compile(
    r"(?:"
    r"(?:(?:USD|US|CAD|AUD|EUR|GBP|INR)\s*)?(?:\$|₹|€|£|USD|INR|EUR|GBP|CAD|AUD)\s*\d[\d,]*(?:\.\d+)?(?:\s*(?:LPA|lpa|[kKML])\b)?(?:\s*(?:[-–]|to)\s*(?:(?:USD|US|CAD|AUD|EUR|GBP|INR)\s*)?(?:\$|₹|€|£|USD|INR|EUR|GBP|CAD|AUD)?\s*\d[\d,]*(?:\.\d+)?(?:\s*(?:LPA|lpa|[kKML])\b)?)?"
    r"|"
    r"\b\d+(?:\.\d+)?\s?[-–]\s?\d+(?:\.\d+)?\s?(?:LPA|lpa|Lakhs?)\b"
    r")"
)
_EXP_RE = re.compile(r"\b(\d{1,2}(?:\s*\+|\s*(?:[-–]|to)\s*\d{1,2})?\s*(?:years?|yrs?))\b", re.I)

_SKILL_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (label, re.compile(pattern, re.I))
    for label, pattern in (
        ("Python", r"\bpython\b"),
        ("JavaScript", r"\bjavascript\b|(?<![\w.])js\b"),
        ("TypeScript", r"\btypescript\b"),
        ("React", r"\breact(?:\.js|js)?\b"),
        ("Next.js", r"\bnext\.?js\b"),
        ("Node.js", r"\bnode\.?js\b"),
        ("Java", r"\bjava\b(?!script)"),
        ("Go", r"\bgolang\b|\bgo\s+(?:programming|developer|engineer|backend)\b"),
        ("Rust", r"\brust\b"),
        ("C++", r"\bc\+\+(?![\w+#])"),
        ("C#", r"\bc#(?![\w+#])"),
        (".NET", r"(?<!\w)\.net\b"),
        ("SQL", r"\bsql\b|\bpostgres(?:ql)?\b|\bmysql\b|\bsqlite\b"),
        ("NoSQL", r"\bmongodb\b|\bdynamodb\b|\bredis\b|\bnosql\b"),
        ("AWS", r"\baws\b|\bamazon web services\b"),
        ("GCP", r"\bgcp\b|\bgoogle cloud\b"),
        ("Azure", r"\bazure\b"),
        ("Docker", r"\bdocker\b"),
        ("Kubernetes", r"\bkubernetes\b|\bk8s\b"),
        ("Terraform", r"\bterraform\b"),
        ("GraphQL", r"\bgraphql\b"),
        ("REST API", r"\brest(?:ful)?\s+apis?\b"),
        ("FastAPI", r"\bfastapi\b"),
        ("Django", r"\bdjango\b"),
        ("Flask", r"\bflask\b"),
        ("Spring Boot", r"\bspring\s*boot\b"),
        ("Machine Learning", r"\bmachine learning\b|\bdeep learning\b|\bpytorch\b|\btensorflow\b"),
        ("LLM / AI", r"\bllms?\b|\bgenerative ai\b|\bgenai\b|\brag\b|\blangchain\b|\bopenai\b"),
        ("Data Engineering", r"\bspark\b|\bkafka\b|\bairflow\b|\bsnowflake\b|\bdbt\b"),
        ("Tailwind CSS", r"\btailwind\b"),
        ("Git", r"\bgit\b|\bgithub\b|\bci/cd\b"),
        ("Product Management", r"\bproduct manag(?:er|ement)\b|\broadmap\b"),
        ("UI/UX", r"\bfigma\b|\bui/ux\b|\bux design\b"),
        ("Figma", r"\bfigma\b"),
        ("Linux", r"\blinux\b"),
    )
)

_SKILL_LABELS: tuple[str, ...] = tuple(label for label, _ in _SKILL_PATTERNS)

# Cheap substring prefilter, parallel to _SKILL_PATTERNS: a pattern is only
# worth running its regex when at least one trigger appears in the lowered
# text. Every trigger tuple MUST be a superset of its pattern (if the regex
# can match, some trigger must be present) - false positives only cost one
# regex search, false negatives would change results. (A single combined
# alternation regex was measured ~2x SLOWER than per-pattern searches in
# CPython's re engine, hence prefilter + per-pattern search.)
_SKILL_TRIGGERS: tuple[tuple[str, ...], ...] = (
    ("python",),  # Python
    ("javascript", "js"),  # JavaScript
    ("typescript",),  # TypeScript
    ("react",),  # React
    ("next",),  # Next.js
    ("node",),  # Node.js
    ("java",),  # Java
    ("golang", "go"),  # Go
    ("rust",),  # Rust
    ("c++",),  # C++
    ("c#",),  # C#
    (".net",),  # .NET
    ("sql", "postgres", "mysql", "sqlite"),  # SQL
    ("mongodb", "dynamodb", "redis", "nosql"),  # NoSQL
    ("aws", "amazon web services"),  # AWS
    ("gcp", "google cloud"),  # GCP
    ("azure",),  # Azure
    ("docker",),  # Docker
    ("kubernetes", "k8s"),  # Kubernetes
    ("terraform",),  # Terraform
    ("graphql",),  # GraphQL
    ("rest",),  # REST API
    ("fastapi",),  # FastAPI
    ("django",),  # Django
    ("flask",),  # Flask
    ("spring",),  # Spring Boot
    ("machine learning", "deep learning", "pytorch", "tensorflow"),  # Machine Learning
    ("llm", "generative ai", "genai", "rag", "langchain", "openai"),  # LLM / AI
    ("spark", "kafka", "airflow", "snowflake", "dbt"),  # Data Engineering
    ("tailwind",),  # Tailwind CSS
    ("git", "ci/cd"),  # Git
    ("product manag", "roadmap"),  # Product Management
    ("figma", "ui/ux", "ux design"),  # UI/UX
    ("figma",),  # Figma
    ("linux",),  # Linux
)
if len(_SKILL_TRIGGERS) != len(_SKILL_PATTERNS):
    raise RuntimeError("_SKILL_TRIGGERS must stay parallel to _SKILL_PATTERNS")


def _trigger_present(lowered: str, triggers: tuple[str, ...]) -> bool:
    return any(trigger in lowered for trigger in triggers)


def strip_html(raw: str | None) -> str:
    """Convert HTML job descriptions to readable plain text quickly."""
    if not raw:
        return ""
    # Unescape first so entity-escaped markup (e.g. &lt;p&gt;) is handled too.
    text = html.unescape(raw)
    # Only run the HTML passes when a tag-like "<" survives, so plain text
    # (including comparisons such as "5 < 10") keeps its fast path.
    if "<" in text:
        text = _HIDDEN_HTML_RE.sub("", text)
        text = _BREAK_TAG_RE.sub("\n", text)
        text = _TAG_RE.sub("", text)
        text = html.unescape(text)
    lines = [_WS_RE.sub(" ", line).strip() for line in text.splitlines()]
    return "\n".join(line for line in lines if line)


def extract_contact_email(text: str) -> str:
    match = _EMAIL_RE.search(text)
    return match.group(0) if match else ""


def extract_hr_emails(*texts: str | None, only_recruiting: bool = False) -> list[str]:
    """Extract and rank valid HR/recruiter contact emails from job text/HTML."""
    found: list[str] = []
    seen: set[str] = set()
    for chunk in texts:
        if not chunk:
            continue
        decoded = html.unescape(chunk)
        for match in _EMAIL_RE.findall(decoded):
            email = match.strip(".,;:!?'\"").lower()
            if email in seen or email.endswith(_IGNORE_EMAIL_EXT):
                continue
            local, _, domain = email.partition("@")
            if not local or not domain or domain in _IGNORE_EMAIL_DOMAINS:
                continue
            if local in _IGNORE_EMAIL_LOCAL or len(domain) < 4:
                continue
            if only_recruiting and not _RECRUITING_LOCAL_RE.search(local):
                continue
            seen.add(email)
            found.append(email)
    found.sort(key=lambda addr: (not _RECRUITING_LOCAL_RE.search(addr.partition("@")[0]), addr))
    return found[:6]


def infer_work_mode(location: str | None, title: str | None, text: str | None, is_remote: bool | None = None) -> str:
    """Normalize work mode into Remote, Hybrid, On-site, or Unspecified."""
    if is_remote is True:
        return "Remote"
    # Quick combined check without allocating a new string when possible
    has_location = location and location.strip()
    has_title = title and title.strip()
    # Check location first (cheapest)
    if has_location:
        cl = location.lower()
        if "hybrid" in cl:
            return "Hybrid"
        if "remote" in cl or "work from home" in cl or "anywhere" in cl:
            return "Remote"
        if "on-site" in cl or "onsite" in cl or "in-office" in cl:
            return "On-site"
    # Check title
    if has_title:
        ct = title.lower()
        if "hybrid" in ct:
            return "Hybrid"
        if "remote" in ct or "work from home" in ct or "anywhere" in ct:
            return "Remote"
        if "on-site" in ct or "onsite" in ct or "in-office" in ct:
            return "On-site"
    # Check full description text
    if text:
        head = text[:800].lower()
        if "fully remote" in head or "100% remote" in head:
            return "Remote"
        if "hybrid" in head:
            return "Hybrid"
        if "on-site" in head or "onsite" in head or "in-office" in head:
            return "On-site"
    # Fallback: location present means on-site
    if has_location:
        return "On-site"
    return "Unspecified"


def extract_salary(text: str | None) -> str:
    """Extract first plausible salary range or compensation snippet."""
    if not text:
        return ""
    for match in _SALARY_RE.finditer(text):
        snippet = match.group(0).strip()
        if len(snippet) >= 4:
            # Cap at 60 chars to avoid overly long salary strings
            return snippet[:60]
    return ""


_EXP_REJECT_BEFORE_RE = re.compile(r"(?:at\s+least|minimum\s+age|age\s+of|over|older\s+than)\s*$", re.I)
_EXP_REJECT_AFTER_RE = re.compile(r"^\s*(?:of\s+age\b|old\b|or\s+older\b|warranty\b|anniversary\b)", re.I)
_EXP_CONTEXT_RE = re.compile(
    r"(?:experience|background|industry|software|engineering|development|work(?:ing)?\s+in|minimum|required|hands[- ]on)",
    re.I,
)


def parse_experience_years(text: str | None) -> tuple[int, int] | None:
    """Parse an experience snippet like '3-5 years' or '5+ years' into (min_years, max_years)."""
    if not text:
        return None
    # "2 years 6 months" is a single duration, not a 2-6 year range.
    ym = re.search(r"\b(\d{1,2})\s*years?\s+(\d{1,2})\s*months?\b", text, re.I)
    if ym and "+" not in text:
        years, months = int(ym.group(1)), int(ym.group(2))
        if years <= 15 and months < 12 and not re.search(r"\d\s*(?:[-–]|to)\s*\d", text):
            return years, years + (1 if months >= 6 else 0)
    nums = [int(n) for n in re.findall(r"\b\d{1,2}\b", text)]
    if not nums:
        return None
    lo = nums[0]
    if lo > 15:
        return None
    if len(nums) >= 2 and nums[1] >= lo:
        return lo, min(20, nums[1])
    if "+" in text or "minimum" in text.lower() or "at least" in text.lower():
        return lo, 20
    return lo, lo


def extract_experience(text: str | None) -> str:
    """Extract experience requirement snippet such as '3-5 years' while rejecting age clauses."""
    if not text:
        return ""
    matches = list(_EXP_RE.finditer(text))
    valid: list[str] = []
    for match in matches:
        snippet = match.group(1).strip()
        parsed = parse_experience_years(snippet)
        if not parsed:
            continue
        before = text[max(0, match.start() - 35):match.start()]
        after = text[match.end():match.end() + 75]
        if _EXP_REJECT_AFTER_RE.search(after):
            continue
        if _EXP_REJECT_BEFORE_RE.search(before) and "experience" not in after.lower():
            continue
        if re.match(r"\s*(?:of\b[^.!?\n]{0,50})?\s*experience\b", after, re.I):
            return snippet
        if _EXP_CONTEXT_RE.search(before) or _EXP_CONTEXT_RE.search(after):
            valid.append(snippet)
    return valid[0] if valid else ""


def extract_skills(text: str | None, extra_tags: Iterable[str] = ()) -> list[str]:
    """Extract normalized skill tags from description and board tags."""
    out: list[str] = []
    seen: set[str] = set()
    for tag in extra_tags:
        clean = str(tag).strip()
        if clean and clean.lower() not in seen and len(clean) <= 32:
            seen.add(clean.lower())
            out.append(clean)
    if text and len(out) < 18:
        lowered = text.lower()
        for (label, pattern), triggers in zip(_SKILL_PATTERNS, _SKILL_TRIGGERS):
            if len(out) >= 18:
                break
            if label.lower() in seen or not _trigger_present(lowered, triggers):
                continue
            if pattern.search(text):
                seen.add(label.lower())
                out.append(label)
    return out[:18]


def detect_skill_labels(text: str) -> set[str]:
    """Return all recognized skill labels in a resume without limiting the count."""
    if not text:
        return set()
    lowered = text.lower()
    return {
        label.casefold()
        for (label, pattern), triggers in zip(_SKILL_PATTERNS, _SKILL_TRIGGERS)
        if _trigger_present(lowered, triggers) and pattern.search(text)
    }


def compute_content_hash(
    title: str,
    company: str,
    location: str,
    apply_url: str,
    description: str,
    *,
    department: str = "",
    skills: Iterable[str] = (),
) -> str:
    """Compute stable hash to skip unchanged FTS updates during fast sync."""
    payload = "\x1f".join((title, company, location, apply_url, description, department, *skills))
    return hashlib.blake2b(payload.encode("utf-8", errors="ignore"), digest_size=12).hexdigest()
