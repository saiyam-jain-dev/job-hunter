"""Connector tests: URL detection, normalisation, and custom career-page scraping."""

import asyncio
import json

import httpx
import pytest

from connectors import (
    CONNECTORS,
    _check_snapshot,
    _looks_like_job_link,
    _normalize_job,
    detect_source_from_url,
    fetch_eightfold,
    fetch_icims,
    _clean_job_title,
    enrich_job_detail,
    fetch_jazzhr,
    fetch_jibe,
    fetch_jobvite,
    fetch_jobscore,
    fetch_oraclecloud,
    fetch_softgarden,
    fetch_successfactors,
    fetch_custom_career_page,
    is_web_url,
)
from extractors import compute_content_hash


def test_detect_source_from_url_known_platforms():
    assert detect_source_from_url("https://boards.greenhouse.io/acme")[:3] == (
        "greenhouse",
        "acme",
        "Acme",
    )
    assert detect_source_from_url("https://jobs.lever.co/acme")[:2] == ("lever", "acme")
    assert detect_source_from_url("https://jobs.ashbyhq.com/acme")[:2] == ("ashby", "acme")


def test_detect_source_from_url_custom_and_invalid():
    platform, _slug, name, board_url = detect_source_from_url("https://thejobify.in/")
    assert platform == "custom"
    assert name == "Thejobify"
    assert board_url == "https://thejobify.in/"
    with pytest.raises(ValueError):
        detect_source_from_url("not-a-url")


def test_is_web_url():
    assert is_web_url("https://example.com") is True
    assert is_web_url("http://example.com/path") is True
    assert is_web_url("ftp://example.com") is False
    assert is_web_url("https://example.com/a b") is False
    assert is_web_url("") is False
    assert is_web_url(None) is False


def test_normalize_job_extracts_skills_from_title_and_description():
    job = _normalize_job(
        platform="test",
        slug="acme",
        ext_id="1",
        company="Acme",
        title="Python Developer",
        apply_url="https://acme.example.com/jobs/1",
        raw_description="<p>Build services on AWS Lambda.</p>",
    )
    assert job is not None
    assert "Python" in job["skills"]
    assert "AWS" in job["skills"]
    assert job["description"] == "Build services on AWS Lambda."


def test_normalize_job_workplace_type_beats_remote_inference():
    job = _normalize_job(
        platform="test",
        slug="acme",
        ext_id="1",
        company="Acme",
        title="Engineer",
        apply_url="https://acme.example.com/jobs/1",
        location="Remote",
        is_remote=True,
        workplace_type="hybrid",
    )
    assert job["work_mode"] == "Hybrid"


def test_normalize_job_requires_title_and_web_url():
    assert _normalize_job(
        platform="test", slug="acme", ext_id="1", company="Acme", title="", apply_url="https://x.test"
    ) is None
    assert _normalize_job(
        platform="test", slug="acme", ext_id="1", company="Acme", title="Engineer", apply_url="not-a-url"
    ) is None


def test_check_snapshot_rejects_duplicates_but_allows_short_batches():
    _check_snapshot([{"id": "a"}, {"id": "b"}])
    with pytest.raises(ValueError):
        _check_snapshot([{"id": "a"}, {"id": "a"}])


def test_looks_like_job_link_requires_job_path_or_query():
    assert _looks_like_job_link("https://acme.test/careers/123-software-engineer", "Software Engineer") is True
    assert _looks_like_job_link("https://acme.test/blog/2026-launch", "Launch") is False
    assert _looks_like_job_link("https://acme.test/embed?gh_jid=42", "Role") is True
    assert _looks_like_job_link("https://acme.test/about", "About") is False


def _mock_client(html_doc: str) -> httpx.AsyncClient:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=html_doc, headers={"content-type": "text/html"})

    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def _source() -> dict:
    return {
        "board_url": "https://example.com/careers",
        "slug": "example",
        "name": "Example",
        "etag": None,
        "last_modified": None,
    }


def test_fetch_custom_career_page_reads_jsonld():
    html_doc = """
    <html><head><script type="application/ld+json">
    {
      "@context": "https://schema.org",
      "@type": "JobPosting",
      "title": "Senior Python Engineer",
      "url": "/jobs/42-senior-python-engineer",
      "description": "<p>Build Python services</p>",
      "hiringOrganization": {"name": "Acme"},
      "jobLocation": {"address": {"addressLocality": "Remote", "addressCountry": "US"}},
      "datePosted": "2026-01-01"
    }
    </script></head><body></body></html>
    """

    async def run():
        async with _mock_client(html_doc) as client:
            return await fetch_custom_career_page(client, _source())

    result = asyncio.run(run())
    assert result["status"] == "ok"
    assert len(result["jobs"]) == 1
    job = result["jobs"][0]
    assert job["title"] == "Senior Python Engineer"
    assert job["company"] == "Acme"
    assert job["apply_url"] == "https://example.com/jobs/42-senior-python-engineer"
    assert job["work_mode"] == "Remote"
    assert "Python" in job["skills"]


def test_fetch_custom_career_page_falls_back_to_job_links():
    html_doc = '<a href="/careers/123-software-engineer">Software Engineer</a>'

    async def run():
        async with _mock_client(html_doc) as client:
            return await fetch_custom_career_page(client, _source())

    result = asyncio.run(run())
    assert result["status"] == "ok"
    assert len(result["jobs"]) == 1
    assert result["jobs"][0]["title"] == "Software Engineer"
    assert result["jobs"][0]["apply_url"] == "https://example.com/careers/123-software-engineer"


def test_fetch_custom_career_page_ignores_non_job_links():
    html_doc = '<a href="/blog/2026-launch">Product launch</a>'

    async def run():
        async with _mock_client(html_doc) as client:
            return await fetch_custom_career_page(client, _source())

    result = asyncio.run(run())
    assert result["status"] == "ok"
    assert result["jobs"] == []


def test_fetch_custom_career_page_button_only_page_does_not_crash():
    html_doc = '<div><h2>Careers</h2><button type="button">View Job</button></div>'

    async def run():
        async with _mock_client(html_doc) as client:
            return await fetch_custom_career_page(client, _source())

    result = asyncio.run(run())
    assert result["status"] == "ok"
    assert result["jobs"] == []


def test_compute_content_hash_is_stable():
    first = compute_content_hash("Title", "Acme", "Remote", "https://x.test", "Desc")
    assert first == compute_content_hash("Title", "Acme", "Remote", "https://x.test", "Desc")
    assert first != compute_content_hash("Title", "Acme", "On-site", "https://x.test", "Desc")


# ── Round 2 connectors ───────────────────────────────────────────────────────


def _routed_client(routes: dict[str, tuple[int, str, str]]):
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        for needle, (status, text, ctype) in routes.items():
            if needle in url:
                return httpx.Response(status, text=text, headers={"content-type": ctype})
        return httpx.Response(404, text="not found", headers={"content-type": "text/plain"})

    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def _run(source, route_url, payload, content_type, connector):
    async def go():
        async with _routed_client({route_url: (200, payload, content_type)}) as client:
            return await connector(client, source)

    return asyncio.run(go())


def test_connectors_cover_every_slugs_platform():
    platforms = {
        "ashby", "bamboohr", "breezy", "comeet", "cornerstone", "crelate", "dark",
        "dayforce", "eightfold", "gohire", "governmentjobs", "greenhouse", "icims",
        "jazzhr", "jibe", "jobscore", "jobvite", "join", "lever", "oraclecloud",
        "paycom", "paylocity", "personio", "phenom", "pinpoint", "recruitee",
        "recruiterbox", "smartrecruiters", "softgarden", "successfactors", "taleo",
        "teamtailor", "ukg", "usajobs", "workable", "workday",
    }
    assert platforms <= set(CONNECTORS)


def test_fetch_eightfold_parses_json_board():
    payload = json.dumps(
        {
            "count": 1,
            "positions": [
                {
                    "id": 123,
                    "name": "Data Engineer",
                    "location": "Remote",
                    "department": "Data",
                    "canonicalPositionUrl": "/careers/job/123",
                    "t_create": 1767225600,
                    "work_location_option": "remote",
                }
            ],
        }
    )
    source = {"slug": "acme", "name": "Acme", "etag": None, "last_modified": None}
    result = _run(source, "eightfold.ai", payload, "application/json", fetch_eightfold)
    assert result["status"] == "ok"
    assert len(result["jobs"]) == 1
    job = result["jobs"][0]
    assert job["title"] == "Data Engineer"
    assert job["company"] == "Acme"
    assert job["apply_url"] == "https://acme.eightfold.ai/careers/job/123"
    assert job["work_mode"] == "Remote"
    assert job["posted_at"] == "2026-01-01T00:00:00Z"


def test_fetch_jibe_parses_wrapped_json_board():
    payload = json.dumps(
        {
            "totalCount": 1,
            "jobs": [
                {
                    "data": {
                        "req_id": "42",
                        "title": "Store Manager",
                        "location_name": "Pittsburgh, PA",
                        "categories": [{"name": "Retail"}],
                        "employment_type": "FULL_TIME",
                        "apply_url": "https://careers.acme.com/jobs/42",
                        "posted_date": "2026-12-10T18:52:00+0000",
                        "description": "<p>Run the store</p>",
                    }
                }
            ],
        }
    )
    source = {"slug": "careers.acme.com", "name": "Acme", "etag": None, "last_modified": None}
    result = _run(source, "/api/jobs", payload, "application/json", fetch_jibe)
    assert result["status"] == "ok"
    job = result["jobs"][0]
    assert job["title"] == "Store Manager"
    assert job["department"] == "Retail"
    assert job["job_type"] == "FULL_TIME"
    assert job["apply_url"] == "https://careers.acme.com/jobs/42"
    assert "Run the store" in job["description"]


def test_fetch_oraclecloud_parses_requisition_list():
    payload = json.dumps(
        {
            "items": [
                {
                    "requisitionList": [
                        {
                            "Id": "999",
                            "Title": "Maintenance Technician",
                            "PostedDate": "2026-12-10",
                            "PrimaryLocationCountry": "US",
                            "Department": "Operations",
                        }
                    ]
                }
            ]
        }
    )
    source = {"slug": "acme.fa.us2.oraclecloud.com", "name": "Acme", "etag": None, "last_modified": None}
    result = _run(source, "hcmRestApi", payload, "application/json", fetch_oraclecloud)
    assert result["status"] == "ok"
    job = result["jobs"][0]
    assert job["title"] == "Maintenance Technician"
    assert job["apply_url"] == "https://acme.fa.us2.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1/job/999"
    assert job["department"] == "Operations"


def test_fetch_softgarden_scrapes_job_links():
    html_doc = '<a href="../job/69016026/Bezirksleiter-m-w-d-NRW?jobDbPVId=1">Bezirksleiter (m/w/d)</a>'
    source = {"slug": "4wheels.softgarden.io", "name": "4Wheels", "etag": None, "last_modified": None}
    result = _run(source, "softgarden.io", html_doc, "text/html", fetch_softgarden)
    assert result["status"] == "ok"
    job = result["jobs"][0]
    assert job["title"] == "Bezirksleiter (m/w/d)"
    assert job["apply_url"] == "https://4wheels.softgarden.io/job/69016026/Bezirksleiter-m-w-d-NRW?jobDbPVId=1"


def test_fetch_jazzhr_scrapes_detail_links():
    html_doc = '<a href="/apply/jobs/details/09YwVtnrsx?&">Warehouse Associate</a>'
    source = {"slug": "24g", "name": "24G", "etag": None, "last_modified": None}
    result = _run(source, "applytojob.com", html_doc, "text/html", fetch_jazzhr)
    assert result["status"] == "ok"
    job = result["jobs"][0]
    assert job["title"] == "Warehouse Associate"
    assert job["apply_url"] == "https://24g.applytojob.com/apply/jobs/details/09YwVtnrsx?&"


def test_fetch_jobvite_scrapes_company_job_links():
    html_doc = '<a href="/acme/job/oQr4AfwF">Retail Associate</a>'
    source = {"slug": "acme", "name": "Acme", "etag": None, "last_modified": None}
    result = _run(source, "jobvite.com", html_doc, "text/html", fetch_jobvite)
    assert result["status"] == "ok"
    assert result["jobs"][0]["apply_url"] == "https://jobs.jobvite.com/acme/job/oQr4AfwF"


def test_fetch_jobscore_scrapes_career_job_links():
    html_doc = '<a href="/careers/acme/jobs/construction-estimator-abc123">Construction Estimator</a>'
    source = {"slug": "acme", "name": "Acme", "etag": None, "last_modified": None}
    result = _run(source, "jobscore.com", html_doc, "text/html", fetch_jobscore)
    assert result["status"] == "ok"
    job = result["jobs"][0]
    assert job["title"] == "Construction Estimator"
    assert job["apply_url"] == "https://careers.jobscore.com/careers/acme/jobs/construction-estimator-abc123"


def test_fetch_icims_scrapes_job_detail_links():
    html_doc = '<a href="https://careers-quanta.icims.com/jobs/25640/software-engineer">Software Engineer</a>'
    source = {"slug": "allcareers-quanta", "name": "Quanta", "etag": None, "last_modified": None}
    result = _run(source, "icims.com", html_doc, "text/html", fetch_icims)
    assert result["status"] == "ok"
    job = result["jobs"][0]
    assert job["title"] == "Software Engineer"
    assert job["apply_url"] == "https://careers-quanta.icims.com/jobs/25640/software-engineer"


def test_fetch_successfactors_scrapes_job_links():
    html_doc = '<a href="/job/Austin-Lead-Engineer/1322193500/">Austin Lead Engineer</a>'
    source = {"slug": "careers.acme.com", "name": "Acme", "etag": None, "last_modified": None}
    result = _run(source, "careers.acme.com", html_doc, "text/html", fetch_successfactors)
    assert result["status"] == "ok"
    job = result["jobs"][0]
    assert job["title"] == "Austin Lead Engineer"
    assert job["apply_url"] == "https://careers.acme.com/job/Austin-Lead-Engineer/1322193500/"


def test_generic_ats_connector_scrapes_join_board():
    html_doc = '<a href="/companies/113/jobs/42-software-engineer">Software Engineer</a>'
    source = {
        "platform": "join",
        "slug": "113",
        "name": "113 Zelfmoordpreventie",
        "board_url": "https://join.com/companies/113",
        "etag": None,
        "last_modified": None,
    }
    result = _run(source, "join.com", html_doc, "text/html", CONNECTORS["join"])
    assert result["status"] == "ok"
    job = result["jobs"][0]
    assert job["platform"] == "join"
    assert job["apply_url"] == "https://join.com/companies/113/jobs/42-software-engineer"


def test_detect_source_from_url_new_platforms():
    assert detect_source_from_url("https://acme.eightfold.ai/careers")[:2] == ("eightfold", "acme")
    assert detect_source_from_url("https://24g.applytojob.com/apply/jobs")[:2] == ("jazzhr", "24g")
    assert detect_source_from_url("https://jobs.jobvite.com/acme/jobs")[:2] == ("jobvite", "acme")
    assert detect_source_from_url("https://careers.jobscore.com/careers/acme")[:2] == ("jobscore", "acme")
    assert detect_source_from_url("https://allcareers-quanta.icims.com/jobs/search")[:2] == ("icims", "allcareers-quanta.icims.com")
    assert detect_source_from_url("https://4wheels.softgarden.io/")[:2] == ("softgarden", "4wheels.softgarden.io")
    assert detect_source_from_url("https://cbdt.fa.us2.oraclecloud.com/hcmUI")[:2] == ("oraclecloud", "cbdt.fa.us2.oraclecloud.com")
    assert detect_source_from_url("https://join.com/companies/113")[:2] == ("join", "113")
    assert detect_source_from_url("https://www.governmentjobs.com/careers/Alabama")[:2] == ("governmentjobs", "Alabama")


def test_clean_job_title_and_icims_prefix():
    assert _clean_job_title("Job Posting Title AI Engineer, AI.x") == "AI Engineer, AI.x"
    assert _clean_job_title("Job Title: Yard Loader") == "Yard Loader"

    html_doc = (
        '<a href="https://careers-quanta.icims.com/jobs/25640/software-engineer">'
        '<span class="sr-only">Job Posting Title</span> Software Engineer</a>'
    )
    source = {"slug": "allcareers-quanta", "name": "Quanta", "etag": None, "last_modified": None}
    result = _run(source, "icims.com", html_doc, "text/html", fetch_icims)
    assert result["jobs"][0]["title"] == "Software Engineer"


def test_enrich_job_detail_follows_icims_iframe():
    wrapper = '<iframe src="https://careers-acme.icims.com/jobs/1/engineer/job?in_iframe=1"></iframe>'
    iframe_html = """
    <html><head>
      <script type="application/ld+json">
        {"@type":"JobPosting","title":"Job Title Senior Engineer","hiringOrganization":{"name":"Acme Corp"},
         "jobLocation":{"address":{"addressLocality":"Austin","addressRegion":"TX","addressCountry":"US"}},
         "employmentType":"FULL_TIME","description":"UNAVAILABLE"}
      </script>
    </head><body>
      <div class="iCIMS_JobContent">
        <div class="iCIMS_JobOptions">Apply for this job</div>
        <p>Build distributed Python and FastAPI backend services in a hybrid model.</p>
        <p>Compensation: USD $160,000.00 - $190,000.00 / Year</p>
      </div>
    </body></html>
    """

    def handler(request: httpx.Request) -> httpx.Response:
        if "in_iframe=1" in str(request.url):
            return httpx.Response(200, text=iframe_html, headers={"content-type": "text/html"})
        return httpx.Response(200, text=wrapper, headers={"content-type": "text/html"})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await enrich_job_detail(
                client,
                {
                    "title": "Job Title Senior Engineer",
                    "company": "Acme",
                    "apply_url": "https://careers-acme.icims.com/jobs/1/engineer/job",
                    "skills_json": "[]",
                },
            )

    enriched = asyncio.run(run())
    assert enriched is not None
    assert enriched["title"] == "Senior Engineer"
    assert enriched["company"] == "Acme Corp"
    assert enriched["location"] == "Austin, TX, US"
    assert enriched["work_mode"] == "Hybrid"
    assert "Python" in enriched["skills"]
    assert "Apply for this job" not in enriched["description"]

