"""Equivalence tests for the trigger-prefiltered skill extraction.

Expected values are the exact output (including emission order) of the
original per-pattern implementation.
"""

from __future__ import annotations

import pytest

import extractors
from extractors import detect_skill_labels, extract_skills

# (text, exact extract_skills(text) output)
_EQUIVALENCE_CASES: list[tuple[str | None, list[str]]] = [
    ("", []),
    (None, []),
    ("Python Django developer with JavaScript and React experience",
     ["Python", "JavaScript", "React", "Django"]),
    ("django flask fastapi python", ["Python", "FastAPI", "Django", "Flask"]),
    # Case-insensitive matching.
    ("PYTHON JavaScript python", ["Python", "JavaScript"]),
    # JavaScript must not also emit Java; separate "java" must.
    ("javascript", ["JavaScript"]),
    ("java javascript", ["JavaScript", "Java"]),
    ("Java developer", ["Java"]),
    ("typescript js javascript java", ["JavaScript", "TypeScript", "Java"]),
    # The "js" suffix of node/next/react must not emit JavaScript.
    ("node.js", ["Node.js"]),
    ("js", ["JavaScript"]),
    ("node.js and js", ["JavaScript", "Node.js"]),
    ("nodejs nextjs reactjs", ["React", "Next.js", "Node.js"]),
    ("next.js react.js", ["React", "Next.js"]),
    ("react.js javascript typescript", ["JavaScript", "TypeScript", "React"]),
    # PostgreSQL/MySQL are SQL; NoSQL/MongoDB are not (no stray "sql").
    ("postgresql", ["SQL"]),
    ("sql mysql postgres sqlite", ["SQL"]),
    ("nosql mongodb redis dynamodb", ["NoSQL"]),
    ("postgresql nosql", ["SQL", "NoSQL"]),
    # C++, C# and .NET, including adjacent-token forms.
    ("c++ and c# developer, .net", ["C++", "C#", ".NET"]),
    ("c++", ["C++"]),
    ("asp.net", []),
    (".net", [".NET"]),
    ("c++.net", ["C++", ".NET"]),
    ("c# .net c++", ["C++", "C#", ".NET"]),
    # "figma" matches both the UI/UX pattern and the Figma pattern.
    ("figma", ["UI/UX", "Figma"]),
    ("Figma UI/UX designer", ["UI/UX", "Figma"]),
    ("ux design", ["UI/UX"]),
    ("ui/ux", ["UI/UX"]),
    # Multi-word and alternative-token patterns.
    ("machine learning and deep learning with pytorch and tensorflow",
     ["Machine Learning"]),
    ("golang go developer go programming", ["Go"]),
    ("go", []),
    ("github git ci/cd", ["Git"]),
    ("rest api fastapi restful apis", ["REST API", "FastAPI"]),
    ("spring boot springboot go backend", ["Go", "Spring Boot"]),
    ("amazon web services google cloud aws gcp azure", ["AWS", "GCP", "Azure"]),
    ("kubernetes k8s docker terraform graphql",
     ["Docker", "Kubernetes", "Terraform", "GraphQL"]),
    ("rust linux tailwind spark kafka airflow snowflake dbt",
     ["Rust", "Data Engineering", "Tailwind CSS", "Linux"]),
    ("llm generative ai genai rag langchain openai llms", ["LLM / AI"]),
    ("product manager roadmap product management", ["Product Management"]),
    ("no recognized skills in this generic office role", []),
]

_ALL_SKILLS_TEXT = " ".join(
    [
        "python", "javascript", "typescript", "react", "next.js", "node.js",
        "java", "golang", "rust", "c++", "c#", ".net", "sql", "mongodb",
        "aws", "gcp", "azure", "docker", "kubernetes", "terraform",
        "graphql", "rest api", "fastapi", "django", "flask", "spring boot",
        "machine learning", "llm", "spark", "tailwind", "git",
        "product manager", "figma", "linux",
    ]
)

_FIRST_18_PATTERN_LABELS = [
    "Python", "JavaScript", "TypeScript", "React", "Next.js", "Node.js",
    "Java", "Go", "Rust", "C++", "C#", ".NET", "SQL", "NoSQL", "AWS",
    "GCP", "Azure", "Docker",
]


@pytest.mark.parametrize("text,expected", _EQUIVALENCE_CASES)
def test_extract_skills_equivalence(text, expected):
    assert extract_skills(text) == expected


@pytest.mark.parametrize(
    "text,expected",
    [
        ("", set()),
        ("javascript", {"javascript"}),
        ("node.js react.js next.js", {"node.js", "react", "next.js"}),
        ("figma", {"figma", "ui/ux"}),
        ("postgresql nosql", {"sql", "nosql"}),
        ("machine learning", {"machine learning"}),
        ("c++ c# .net", {"c++", "c#", ".net"}),
        ("PYTHON docker", {"python", "docker"}),
        ("asp.net go", set()),
    ],
)
def test_detect_skill_labels_equivalence(text, expected):
    assert detect_skill_labels(text) == expected


def test_extract_skills_extra_tags_first_and_deduped():
    assert extract_skills("python docker", extra_tags=("FastAPI", "python")) == [
        "FastAPI",
        "python",
        "Docker",
    ]
    assert extract_skills(
        "python java", extra_tags=(" Python ", "PYTHON", "x" * 33, "", "Docker")
    ) == ["Python", "Docker", "Java"]
    assert extract_skills(None, extra_tags=("Python",)) == ["Python"]
    assert extract_skills("", extra_tags=("Python", "python", " Go ")) == ["Python", "Go"]


def test_extract_skills_eighteen_cap_in_pattern_order():
    assert extract_skills(_ALL_SKILLS_TEXT) == _FIRST_18_PATTERN_LABELS
    assert extract_skills(_ALL_SKILLS_TEXT, extra_tags=("Alpha", "Beta")) == [
        "Alpha",
        "Beta",
        *_FIRST_18_PATTERN_LABELS[:16],
    ]
    many_extra = tuple(f"T{i:02d}" for i in range(20))
    assert extract_skills(_ALL_SKILLS_TEXT, extra_tags=many_extra) == [
        f"T{i:02d}" for i in range(18)
    ]


def test_extract_skills_scans_to_end_of_large_text():
    text = ("lorem ipsum dolor sit amet " * 900) + "kubernetes figma"
    assert len(text) > 24000
    assert extract_skills(text) == ["Kubernetes", "UI/UX", "Figma"]


def test_skill_triggers_are_parallel_to_patterns():
    assert len(extractors._SKILL_TRIGGERS) == len(extractors._SKILL_PATTERNS)


class _CountingPattern:
    """Delegating wrapper recording regex searches (prefilter effectiveness)."""

    def __init__(self, real):
        self._real = real
        self.search_calls = 0

    def search(self, text, *args, **kwargs):
        self.search_calls += 1
        return self._real.search(text, *args, **kwargs)


def test_prefilter_skips_regex_for_absent_skills(monkeypatch):
    wrapped = {
        label: _CountingPattern(pattern) for label, pattern in extractors._SKILL_PATTERNS
    }
    monkeypatch.setattr(
        extractors,
        "_SKILL_PATTERNS",
        tuple((label, wrapped[label]) for label, _ in extractors._SKILL_PATTERNS),
    )

    assert extract_skills("python developer role") == ["Python"]
    assert wrapped["Python"].search_calls == 1
    # No trigger present in the text -> regex must not run at all.
    assert wrapped["Docker"].search_calls == 0
    assert wrapped["Kubernetes"].search_calls == 0
    assert wrapped["Rust"].search_calls == 0

    assert detect_skill_labels("figma python") == {"python", "ui/ux", "figma"}
    assert wrapped["Figma"].search_calls >= 1
