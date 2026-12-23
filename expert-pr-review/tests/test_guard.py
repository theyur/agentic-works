import json

import pytest

import common as c
import guard


@pytest.mark.parametrize("cmd,denied", [
    ("git push origin main", True),
    ("git -C /x -c a=b commit -m x", True),
    ("cd repo && git status", False),
    ("git log --oneline | head", False),
    ("echo hi; git.exe checkout main", True),
    ('"C:/Program Files/Git/cmd/git.exe" stash', True),
    ("git diff HEAD~1", False),
    ("gh pr view 12", False),
    ("gh pr comment 12 --body x", True),
    ("gh pr merge 12", True),
    ("gh issue comment 3 -b x", True),
    ("gh issue view 3", False),
    ("gh api repos/o/r/pulls/1", False),
    ("gh api -X GET repos/o/r", False),
    ("gh api -X POST repos/o/r/issues/1/comments", True),
    ("gh api --method=PATCH repos/o/r", True),
    ("gh api -XDELETE repos/o/r", True),
    ("gh api repos/o/r/issues/1/comments -f body=x", True),
    ("gh api graphql -F query=@q.graphql", True),
    ("uv run --script prepare.py 142", False),
])
def test_check_command(cmd, denied):
    assert (guard.check_command(cmd) is not None) == denied


def _cfg(tmp_path):
    return c.deep_merge(json.loads((c.SKILL_DIR / "config.default.json").read_text()),
                        {"data_root": str(tmp_path / "data")})


def _marker(started):
    c.marker_path().parent.mkdir(parents=True, exist_ok=True)
    c.write_json(c.marker_path(), {"run_id": "r", "started_utc": started})


def test_inactive_without_marker(epr_home, tmp_path):
    ev = {"tool_name": "Bash", "tool_input": {"command": "git push"}}
    assert guard.decide(ev, _cfg(tmp_path)) is None


def test_active_marker_denies(epr_home, tmp_path):
    _marker(c.iso(c.utc_now()))
    cfg = _cfg(tmp_path)
    assert guard.decide({"tool_name": "Bash", "tool_input": {"command": "git push"}}, cfg)
    assert guard.decide({"tool_name": "PowerShell", "tool_input": {"command": "gh pr close 1"}}, cfg)
    assert guard.decide({"tool_name": "Write", "tool_input": {"file_path": str(tmp_path / "repo" / "a.cs")}}, cfg)
    assert guard.decide({"tool_name": "Write",
                         "tool_input": {"file_path": str(tmp_path / "data" / "work" / "r" / "result.json")}},
                        cfg) is None
    assert guard.decide({"tool_name": "Read", "tool_input": {"file_path": "x"}}, cfg) is None


def test_stale_marker_is_inactive(epr_home, tmp_path):
    _marker("2020-01-01T00:00:00Z")
    assert guard.decide({"tool_name": "Bash", "tool_input": {"command": "git push"}}, _cfg(tmp_path)) is None
