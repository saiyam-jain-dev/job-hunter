"""Additional connector tests: Workday pagination and robots handling."""

import asyncio
import json

import httpx
import pytest

from connectors import (
    enrich_job_detail,
    fetch_cutshort,
    fetch_freshersworld,
    fetch_instahyre,
    fetch_internshala,
    fetch_personio,
    fetch_workday,
)


def _source(board_url: str) -> dict:
    return {
        "slug": "acme.myworkdayjobs.com",
        "name": "Acme",
        "board_url": board_url,
        "etag": None,
        "last_modified": None,
    }


def _mock_client(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def _run_workday(handler, source: dict) -> dict:
    async def go():
        async with _mock_client(handler) as client:
            return await fetch_workday(client, source)

    return asyncio.run(go())


def _postings(start: int, count: int) -> list[dict]:
    return [
        {
            "title": f"Engineer {i}",
            "externalPath": f"/job/{i}",
            "locationsText": "Remote",
            "bulletFields": ["Build things"],
        }
        for i in range(start, start + count)
    ]


def test_fetch_workday_paginates_until_short_page():
    offsets: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content.decode() or "{}")
        offset = int(payload.get("offset") or 0)
        offsets.append(offset)
        if offset == 0:
            postings = _postings(0, 20)
        elif offset == 20:
            postings = _postings(20, 3)
        else:
            postings = []
        return httpx.Response(200, json={"jobPostings": postings})

    source = _source("https://acme.myworkdayjobs.com/en-US/Careers")
    result = _run_workday(handler, source)

    assert result["status"] == "ok"
    assert offsets == [0, 20]
    assert len(result["jobs"]) == 23
    assert result["jobs"][0]["title"] == "Engineer 0"
    assert result["jobs"][0]["apply_url"] == "https://acme.myworkdayjobs.com/en-US/Careers/job/0"
    assert result["jobs"][-1]["title"] == "Engineer 22"


def test_fetch_workday_pagination_capped_at_ten_pages_per_site():
    offsets: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content.decode() or "{}")
        offset = int(payload.get("offset") or 0)
        offsets.append(offset)
        return httpx.Response(200, json={"jobPostings": _postings(offset, 20)})

    source = _source("https://acme.myworkdayjobs.com/en-US/Careers")
    result = _run_workday(handler, source)

    assert result["status"] == "ok"
    assert offsets == [page * 20 for page in range(10)]
    assert len(result["jobs"]) == 200


def test_fetch_workday_robots_403_returns_error_not_exception():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, text="Forbidden")

    source = _source("https://acme.myworkdayjobs.com/")
    result = _run_workday(handler, source)

    assert result["status"] == "error"
    assert "403" in result["error"]


def _instahyre_payload(jid: int) -> dict:
    return {
        "objects": [
            {
                "id": jid,
                "title": "Engineer",
                "candidate_title": "",
                "public_url": f"/job-{jid}/",
                "employer": {"company_name": "Acme"},
                "locations": "India",
                "keywords": ["Python"],
            }
        ]
    }


def test_fetch_instahyre_later_page_transport_failure_skips_page():
    def handler(request: httpx.Request) -> httpx.Response:
        if "offset=50" in str(request.url):
            raise httpx.ConnectError("boom", request=request)
        return httpx.Response(200, json=_instahyre_payload(1), headers={"etag": '"v1"'})

    async def go():
        async with _mock_client(handler) as client:
            return await fetch_instahyre(client, _source("https://www.instahyre.com/search-jobs/"))

    result = asyncio.run(go())
    assert result["status"] == "ok"
    assert len(result["jobs"]) == 1
    assert result["etag"] == '"v1"'


def test_fetch_instahyre_first_page_transport_failure_propagates():
    def handler(request: httpx.Request) -> httpx.Response:
        if "offset=0&" in str(request.url):
            raise httpx.ConnectError("boom", request=request)
        return httpx.Response(200, json=_instahyre_payload(2))

    async def go():
        async with _mock_client(handler) as client:
            return await fetch_instahyre(client, _source("https://www.instahyre.com/search-jobs/"))

    with pytest.raises(httpx.ConnectError):
        asyncio.run(go())


def test_fetch_cutshort_later_page_http_error_skips_page():
    payload = {
        "props": {
            "pageProps": {
                "dehydratedState": {
                    "queries": [
                        {
                            "state": {
                                "data": {
                                    "data": {
                                        "pageData": {
                                            "jobs": [
                                                {
                                                    "_id": "1",
                                                    "headline": "Engineer",
                                                    "companyName": "Acme",
                                                    "publicUrl": "https://cutshort.io/job/1",
                                                    "locations": ["Bengaluru"],
                                                    "allSkills": ["Python"],
                                                }
                                            ]
                                        }
                                    }
                                }
                            }
                        }
                    ]
                }
            }
        }
    }
    html_doc = f'<script id="__NEXT_DATA__" type="application/json">{json.dumps(payload)}</script>'

    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url).rstrip("/").endswith("cutshort.io/jobs"):
            return httpx.Response(200, text=html_doc, headers={"etag": '"c1"'})
        return httpx.Response(500, text="Server Error")

    async def go():
        async with _mock_client(handler) as client:
            return await fetch_cutshort(client, _source("https://cutshort.io/jobs"))

    result = asyncio.run(go())
    assert result["status"] == "ok"
    assert len(result["jobs"]) == 1
    assert result["jobs"][0]["title"] == "Engineer"
    assert result["etag"] == '"c1"'


def test_fetch_internshala_later_page_http_error_skips_page():
    html_doc = """
    <div class="individual_internship" internshipid="1" data-href="/detail/1">
      <a class="job-title-href" href="/detail/1">Engineer</a>
      <div class="job-internship-name">Engineer</div>
      <div class="company-name">Acme</div>
      <div class="locations">Work From Home</div>
    </div>
    """

    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url).rstrip("/").endswith("internshala.com/jobs"):
            return httpx.Response(200, text=html_doc)
        return httpx.Response(500, text="Server Error")

    async def go():
        async with _mock_client(handler) as client:
            return await fetch_internshala(client, _source("https://internshala.com/jobs/"))

    result = asyncio.run(go())
    assert result["status"] == "ok"
    assert len(result["jobs"]) == 1
    assert result["jobs"][0]["title"] == "Engineer"


def test_fetch_freshersworld_later_page_transport_failure_skips_page():
    html_doc = """
    <div class="job-container" job_id="1" job_display_url="https://www.freshersworld.com/jobs/1">
      <div class="wrap-title">Engineer</div>
      <div class="company-name">Acme</div>
      <div class="job-location-name">Remote</div>
    </div>
    """

    def handler(request: httpx.Request) -> httpx.Response:
        if "fresher-jobs" in str(request.url):
            raise httpx.ConnectError("boom", request=request)
        return httpx.Response(200, text=html_doc)

    async def go():
        async with _mock_client(handler) as client:
            return await fetch_freshersworld(client, _source("https://www.freshersworld.com/jobs"))

    result = asyncio.run(go())
    assert result["status"] == "ok"
    assert len(result["jobs"]) == 1
    assert result["jobs"][0]["title"] == "Engineer"


def test_fetch_personio_parses_xml_feed():
    xml_doc = (
        "<positions><position><id>42</id><name>Engineer</name><office>Remote</office>"
        "<department>Engineering</department><employmentType>Full-time</employmentType>"
        "<jobDescription><value>Build Python services</value></jobDescription>"
        "<createdAt>2026-01-01</createdAt></position></positions>"
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=xml_doc, headers={"content-type": "application/xml"})

    source = {"slug": "acme", "name": "Acme", "etag": None, "last_modified": None}

    async def go():
        async with _mock_client(handler) as client:
            return await fetch_personio(client, source)

    result = asyncio.run(go())
    assert result["status"] == "ok"
    assert len(result["jobs"]) == 1
    assert result["jobs"][0]["title"] == "Engineer"
    assert result["jobs"][0]["apply_url"] == "https://acme.jobs.personio.de/job/42"


def test_fetch_workday_robots_transport_failure_returns_error():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("boom", request=request)

    source = _source("https://acme.myworkdayjobs.com/")
    result = _run_workday(handler, source)

    assert result["status"] == "error"
    assert "boom" in result["error"]


def test_fetch_workday_robots_404_is_gone():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, text="Not Found")

    source = _source("https://acme.myworkdayjobs.com/")
    result = _run_workday(handler, source)

    assert result == {"status": "gone"}


def test_enrich_job_detail_bamboohr_json_api(monkeypatch):
    import connectors

    monkeypatch.setattr(connectors, "_hostname_resolves_private", lambda _h: False)
    seen_urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_urls.append(str(request.url))
        if str(request.url).endswith("/careers/26/detail"):
            return httpx.Response(
                200,
                json={
                    "result": {
                        "jobOpening": {
                            "jobOpeningName": "Backend Engineer",
                            "description": "<p>Build Python and FastAPI microservices for our platform.</p>",
                            "location": {"city": "Manchester", "state": "Greater Manchester", "addressCountry": "United Kingdom"},
                            "departmentLabel": "Engineering",
                            "employmentType": "Full-Time",
                            "compensation": "$120k - $150k",
                            "minimumExperience": "3+ years",
                            "locationType": "remote",
                        }
                    }
                },
            )
        return httpx.Response(404)

    async def go():
        async with _mock_client(handler) as client:
            return await enrich_job_detail(
                client,
                {
                    "platform": "bamboohr",
                    "title": "Backend Engineer",
                    "company": "Acme",
                    "apply_url": "https://acme.bamboohr.com/careers/26",
                    "skills_json": "[]",
                },
            )

    enriched = asyncio.run(go())
    assert seen_urls == ["https://acme.bamboohr.com/careers/26/detail"]
    assert enriched is not None
    assert "FastAPI microservices" in enriched["description"]
    assert enriched["location"] == "Manchester, Greater Manchester, United Kingdom"
    assert enriched["work_mode"] == "Remote"
    assert enriched["department"] == "Engineering"
    assert enriched["salary"] == "$120k - $150k"
    assert "Python" in enriched["skills"]


def test_enrich_job_detail_oraclecloud_json_api(monkeypatch):
    import connectors

    monkeypatch.setattr(connectors, "_hostname_resolves_private", lambda _h: False)
    seen_urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_urls.append(str(request.url))
        if "recruitingCEJobRequisitionDetails" in str(request.url):
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "Title": "Cloud Architect",
                            "PrimaryLocation": "Austin, TX, United States",
                            "Category": "Architecture",
                            "JobSchedule": "Full time",
                            "WorkplaceTypeCode": "ORA_HYBRID",
                            "ExternalContactEmail": "talent@acme.example",
                            "ExternalDescriptionStr": "<p>Design AWS and Kubernetes systems at scale.</p>",
                        }
                    ]
                },
            )
        return httpx.Response(404)

    async def go():
        async with _mock_client(handler) as client:
            return await enrich_job_detail(
                client,
                {
                    "platform": "oraclecloud",
                    "title": "Cloud Architect",
                    "company": "Acme",
                    "apply_url": "https://acme.fa.us2.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1/job/43252",
                    "skills_json": "[]",
                },
            )

    enriched = asyncio.run(go())
    assert len(seen_urls) == 1
    assert "recruitingCEJobRequisitionDetails" in seen_urls[0]
    assert enriched is not None
    assert "AWS and Kubernetes" in enriched["description"]
    assert enriched["location"] == "Austin, TX, United States"
    assert enriched["department"] == "Architecture"
    assert enriched["hr_emails"] == ["talent@acme.example"]
