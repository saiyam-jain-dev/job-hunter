"""Resume parsing and matching tests (no network / no API keys required)."""

import llm_tailor
from llm_tailor import (
    _heuristic_parse_resume,
    _normalize_resume,
    build_local_matcher,
    extract_contact_email,
    extract_skills,
    get_configured_providers,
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


def test_provider_models_honour_environment_overrides(monkeypatch):
    monkeypatch.setenv("GEMINI_MODEL", "gemini-custom")
    monkeypatch.setenv("GROQ_MODEL", "llama-custom")
    models = {provider["id"]: provider["model"] for provider in get_configured_providers()}
    assert models["gemini"] == "gemini-custom"
    assert models["groq"] == "llama-custom"
    assert llm_tailor._gemini_model() == "gemini-custom"
    assert llm_tailor._groq_models()[0] == "llama-custom"
