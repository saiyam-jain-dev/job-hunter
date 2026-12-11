"""Resume parsing and matching tests (no network / no API keys required)."""

import asyncio
import json

import llm_tailor
from llm_tailor import (
    _heuristic_parse_resume,
    _normalize_resume,
    build_local_matcher,
    extract_contact_email,
    extract_skills,
    get_configured_providers,
    tailor_resume_for_job,
)


def test_extract_contact_email_exact_results():
    assert extract_contact_email("Send CV to john@company.com now") == "john@company.com"
    assert extract_contact_email("no email here") == ""
    assert extract_contact_email("test@acme.com") == "test@acme.com"


def test_extract_skills_returns_recognized_skills():
    skills = extract_skills("Python Django developer with JavaScript and React experience")
    assert "Python" in skills
    assert "Django" in skills
    assert "JavaScript" in skills
    assert "React" in skills


def test_build_local_matcher_exact_coverage_and_score():
    resume = {
        "name": "Test User",
        "skills": ["Python", "Django"],
        "experience": [
            {"title": "Software Engineer", "company": "Acme", "bullets": ["Built services with Python"]}
        ],
        "target_roles": ["Software Engineer"],
    }
    matcher = build_local_matcher(resume)

    full = matcher({"title": "Software Engineer", "skills": ["Python", "Django"], "description": ""})
    assert full == {"match_percent": 100, "covered_keywords": ["Python", "Django"], "missing_keywords": []}

    partial = matcher({"title": "Software Engineer", "skills": ["Python", "AWS"], "description": ""})
    assert partial["covered_keywords"] == ["Python"]
    assert partial["missing_keywords"] == ["AWS"]
    # 0.68 * 0.5 skill coverage + 0.32 * 1.0 title overlap = 66
    assert partial["match_percent"] == 66


def test_heuristic_parse_resume_extracts_structured_fields():
    raw_text = """John Doe
john@doe.com
(123) 456-7890

Summary: Experienced software engineer

Skills: Python, Django, SQL, JavaScript

Experience:
- Software Engineer at Test Corp
- Built services with Python
"""
    parsed = _heuristic_parse_resume(raw_text)
    assert parsed["name"] == "John Doe"
    assert parsed["email"] == "john@doe.com"
    assert parsed["phone"] == "(123) 456-7890"
    assert {"Python", "Django", "SQL", "JavaScript"} <= set(parsed["skills"])
    assert parsed["experience"][0]["bullets"] == ["Software Engineer at Test Corp", "Built services with Python"]


def test_normalize_resume_strips_empty_bullets_and_fields():
    normalized = _normalize_resume(
        {
            "name": "  Jane Doe  ",
            "skills": ["Python", "  ", ""],
            "experience": [{"title": " Dev ", "bullets": ["Built X", "", "   "]}],
        }
    )
    assert normalized["name"] == "Jane Doe"
    assert normalized["skills"] == ["Python"]
    assert normalized["experience"][0]["title"] == "Dev"
    assert normalized["experience"][0]["bullets"] == ["Built X"]


def test_tailor_prompt_forbids_invented_certifications_and_strips_them(monkeypatch):
    captured = {}

    async def fake_call(system_prompt, user_prompt, preferred_provider="auto"):
        captured["system_prompt"] = system_prompt
        return (
            json.dumps(
                {
                    "tailored_cv": {
                        "summary": "QA engineer with Python experience.",
                        "skills": ["Python"],
                        "certifications": ["Invented Certification"],
                        # Renamed/dropped headings must not survive.
                        "sections": [{"heading": "Work History", "items": ["Built Python tests"]}],
                    },
                    "changes": [],
                    "cover_letter": "Dear team, hello.",
                    "hr_email_subject": "",
                    "hr_email_body": "Hello.",
                }
            ),
            "groq/test-model",
        )

    monkeypatch.setattr(llm_tailor, "call_free_llm", fake_call)
    resume = {
        "name": "Jane Doe",
        "email": "jane@example.com",
        "skills": ["Python"],
        "certifications": [],
        "experience": [],
        "sections": [
            {"heading": "Professional Experience", "items": ["Built Python tests", "Wrote API suites"]},
            {"heading": "Open Source Contributions", "items": ["8 merged PRs to Selenium"]},
        ],
    }
    job = {"title": "QA Engineer", "company": "Acme", "description": "Python testing role", "skills": ["Python"]}

    result = asyncio.run(tailor_resume_for_job(resume, job))

    assert "Preserve EVERY section heading" in captured["system_prompt"]
    assert "Never add, drop, merge, rename, or reorder sections" in captured["system_prompt"]
    assert 'return "certifications": []' in captured["system_prompt"]
    # Even if the model invents one, a field empty in the base stays empty.
    assert result["tailored_cv"]["certifications"] == []
    # Headings come from the base resume, never the model's renaming.
    assert [s["heading"] for s in result["tailored_cv"]["sections"]] == [
        "Professional Experience",
        "Open Source Contributions",
    ]
    assert result["tailored_cv"]["sections"][1]["items"] == ["8 merged PRs to Selenium"]
    assert result["provider_used"] == "groq/test-model"


def test_heuristic_parse_keeps_custom_headings_and_education():
    raw_text = """Jane Doe
Senior QA Engineer | delhi | jane@example.com
Professional Summary
QA engineer with Python and Playwright experience in test
automation for web applications.
Professional Experience
QA Engineer | Acme | Jan 2022 - Dec 2024
- Built Playwright suites for web apps and
passed checks in CI.
- Wrote API tests with Postman.
Open Source Contributions
SeleniumHQ: 8 merged PRs covering Python bindings.
Education
Bachelor of Science | State University | Aug 2018 - Jun 2022
"""
    parsed = _heuristic_parse_resume(raw_text)

    assert [s["heading"] for s in parsed["sections"]] == [
        "Professional Summary",
        "Professional Experience",
        "Open Source Contributions",
        "Education",
    ]
    assert parsed["sections"][1]["items"] == [
        "QA Engineer | Acme | Jan 2022 - Dec 2024",
        "Built Playwright suites for web apps and passed checks in CI.",
        "Wrote API tests with Postman.",
    ]
    assert parsed["sections"][2]["items"] == ["SeleniumHQ: 8 merged PRs covering Python bindings."]
    assert parsed["education"] == [
        {
            "degree": "Bachelor of Science",
            "school": "State University",
            "score": "",
            "start": "Aug 2018",
            "end": "Jun 2022",
        }
    ]
    # The custom heading itself must not leak into experience bullets.
    assert "Open Source Contributions" not in parsed["experience"][0]["bullets"]


def test_normalize_resume_keeps_sections_and_drops_empty_items():
    normalized = _normalize_resume(
        {
            "name": "Jane Doe",
            "sections": [
                {"heading": "  My Heading ", "items": [" One ", "", "  "]},
                {"heading": "", "items": ["orphan"]},
                {"heading": "Empty Section", "items": []},
            ],
        }
    )
    assert normalized["sections"] == [
        {"heading": "My Heading", "items": ["One"]},
        {"heading": "Empty Section", "items": []},
    ]


def test_provider_models_honour_environment_overrides(monkeypatch):
    monkeypatch.setenv("GEMINI_MODEL", "gemini-custom")
    monkeypatch.setenv("GROQ_MODEL", "llama-custom")
    models = {provider["id"]: provider["model"] for provider in get_configured_providers()}
    assert models["gemini"] == "gemini-custom"
    assert models["groq"] == "llama-custom"
    assert llm_tailor._gemini_model() == "gemini-custom"
    assert llm_tailor._groq_models()[0] == "llama-custom"
