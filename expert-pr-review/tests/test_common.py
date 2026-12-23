import datetime as dt
from pathlib import Path

import pytest

import common as c


@pytest.mark.parametrize("url", [
    "https://github.com/Owner/Repo.git",
    "https://user:tok@github.com/owner/repo",
    "git@github.com:owner/repo.git",
    "ssh://git@github.com:22/owner/repo.git",
    "https://GitHub.com/owner/REPO/",
])
def test_identity_forms_agree(url):
    assert c.identity_from_url(url) == ("github.com", "owner", "repo")


@pytest.mark.parametrize("url", ["C:\\repos\\x", "/srv/git/x.git", "./x", "file:///srv/x.git", "", "https://h/only"])
def test_identity_none_for_local_or_bad(url):
    assert c.identity_from_url(url) is None


def test_parse_pr_url():
    assert c.parse_pr_url("https://github.com/O/R/pull/142/files") == (("github.com", "o", "r"), 142)
    assert c.parse_pr_url("https://github.com/o/r/issues/1") is None


@pytest.mark.parametrize("raw,expected", [
    ("feature/x y", "feature-x-y"), ("CON", "CON_"), ("nul.txt", "nul.txt_"), ("ok-1.2_3", "ok-1.2_3"),
])
def test_safe_segment(raw, expected):
    assert c.safe_segment(raw) == expected


@pytest.mark.parametrize("raw", ["", ".", ".."])
def test_safe_segment_rejects(raw):
    with pytest.raises(c.EprError):
        c.safe_segment(raw)


def test_safe_segment_long_gets_hash():
    s = c.safe_segment("a" * 100)
    assert len(s) == 60 + 9 and s.startswith("a" * 60 + "-")


def test_ensure_inside(tmp_path):
    assert c.ensure_inside(tmp_path, tmp_path / "a" / "b")
    with pytest.raises(c.EprError):
        c.ensure_inside(tmp_path / "a", tmp_path / "a" / ".." / "b")


def test_run_id_collision(tmp_path):
    now = dt.datetime(2026, 12, 15, 10, 5, 0, tzinfo=dt.timezone.utc)
    first = c.new_run_id(tmp_path, "a4c98e1ff", now)
    assert first == "20261215T100500Z-a4c98e1-01"
    (tmp_path / first).mkdir()
    assert c.new_run_id(tmp_path, "a4c98e1ff", now).endswith("-02")


def test_deep_merge():
    assert c.deep_merge({"a": {"x": 1, "y": 2}, "b": 1}, {"a": {"y": 3}, "c": 4}) == \
        {"a": {"x": 1, "y": 3}, "b": 1, "c": 4}


def test_validator():
    schema = {"type": "object", "required": ["a"], "additionalProperties": False,
              "properties": {"a": {"type": "integer", "minimum": 1}, "b": {"enum": ["x"]},
                             "l": {"type": "array", "items": {"type": "string"}}}}
    assert c.validate({"a": 1, "l": ["s"]}, schema) == []
    errs = c.validate({"a": True, "b": "y", "l": [1], "z": 0}, schema)
    assert len(errs) == 4
    assert c.validate({}, schema) == ["$: missing 'a'"]


def test_findings_schema_loads_and_accepts_empty():
    s = c.load_schema("findings")
    ok = {"role": "correctness", "inspected": [], "coverage": "full", "uncertainties": [],
          "missing_evidence": [], "focus_results": [], "candidates": []}
    assert c.validate(ok, s) == []
