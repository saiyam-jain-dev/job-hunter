"""Extractor tests with exact behavioural assertions."""

from extractors import (
    compute_content_hash,
    detect_skill_labels,
    extract_experience,
    extract_hr_emails,
    extract_salary,
    extract_skills,
    infer_work_mode,
    parse_experience_years,
    strip_html,
)


def test_strip_html_removes_raw_tags_and_hidden_blocks():
    result = strip_html("<div><p>Hello <b>World</b></p><script>bad()</script></div>")
    assert result == "Hello World"


def test_strip_html_handles_entity_escaped_markup():
    result = strip_html("&lt;p&gt;Hello&lt;/p&gt;&lt;script&gt;bad()&lt;/script&gt;")
    assert result == "Hello"
    assert "<" not in result
    assert "script" not in result
    assert "bad()" not in result


def test_strip_html_fast_path_keeps_plain_text():
    assert strip_html(" plain text ") == "plain text"
    assert strip_html("5 < 10 and 10 > 5") == "5 < 10 and 10 > 5"
    assert strip_html("") == ""
    assert strip_html(None) == ""


def test_extract_skills_finds_known_tools_and_extra_tags():
    skills = extract_skills("Python Django developer with JavaScript and React experience")
    assert "Python" in skills
    assert "Django" in skills
    assert "JavaScript" in skills
    assert "FastAPI" in extract_skills("Python service", extra_tags=("FastAPI",))


def test_extract_salary_returns_snippet_or_empty():
    assert extract_salary("Salary: USD 100,000 per year") == "USD 100,000"
    assert extract_salary("₹12-18 LPA") == "₹12-18 LPA"
    assert extract_salary("") == ""
    assert extract_salary(None) == ""
    assert extract_salary("No money mentioned") == ""


def test_extract_experience_returns_requirement():
    assert extract_experience("3-5 years of experience required") == "3-5 years"
    assert extract_experience("Must be at least 18 years of age to apply") == ""
    assert extract_experience("21 years old minimum") == ""
    assert extract_experience("") == ""
    assert extract_experience(None) == ""
    assert parse_experience_years("3-5 years") == (3, 5)
    assert parse_experience_years("5+ years") == (5, 20)
    assert parse_experience_years("18 years") is None


def test_infer_work_mode_exact_classification():
    assert infer_work_mode("Remote", "Developer", None) == "Remote"
    assert infer_work_mode("Hybrid - New York", "Developer", None) == "Hybrid"
    assert infer_work_mode("Hybrid", "Developer", None) == "Hybrid"
    assert infer_work_mode("New York, NY", "Developer", None) == "On-site"
    assert infer_work_mode("", "Developer", "Fully remote position") == "Remote"
    assert infer_work_mode("", "Developer", None) == "Unspecified"
    assert infer_work_mode("Hybrid", "Developer", None, is_remote=True) == "Remote"


def test_extract_hr_emails_ignores_placeholders_and_ranks_recruiting():
    emails = extract_hr_emails("Contact careers@acme-inc.com or john@acme-inc.com or hr@example.com")
    assert emails == ["careers@acme-inc.com", "john@acme-inc.com"]
    assert extract_hr_emails("nothing here") == []


def test_detect_skill_labels_returns_casefolded_labels():
    labels = detect_skill_labels("Python JavaScript TypeScript React Docker Kubernetes")
    assert {"python", "javascript", "typescript", "react", "docker", "kubernetes"} <= labels


def test_compute_content_hash_is_deterministic_and_input_sensitive():
    base = compute_content_hash("Title", "Acme", "Remote", "https://x.test", "Desc")
    assert base == compute_content_hash("Title", "Acme", "Remote", "https://x.test", "Desc")
    assert base != compute_content_hash("Title", "Acme", "Hybrid", "https://x.test", "Desc")
