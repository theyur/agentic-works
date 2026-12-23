"""Transcript statistics: usage deduplicated by message id, and the check of claimed files."""
import stats
from conftest import write_transcript

HEAD = "C:/w/run1/head"


def test_usage_counted_once_per_message(tmp_path):
    write_transcript(tmp_path, "1", "correctness", "run1", [f"{HEAD}/a.py", f"{HEAD}/b.py"], [f"{HEAD}/gone.py"])
    agents, problem = stats.collect(tmp_path, "run1", [{"label": "correctness", "role": "correctness",
                                                         "model": "opus", "effort": "high"}])
    assert problem is None
    a = agents[0]
    assert a["tokens"] == {"input": 10, "output": 70, "cache_read": 100, "cache_write": 5}
    assert (a["turns"], a["tool_uses"], a["tool_errors"], a["tools"]) == (2, 3, 1, {"Read": 3})
    assert a["duration_seconds"] == 10.5 and a["actual_models"] == ["claude-x"]
    assert (a["requested_model"], a["requested_effort"], a["actual_efforts"]) == ("opus", "high", ["medium"])


def test_totals_order_and_missing(tmp_path):
    write_transcript(tmp_path, "1", "judge", "run1", [])
    write_transcript(tmp_path, "2", "planner", "run1", [])
    write_transcript(tmp_path, "3", "planner", "other", [])
    agents, problem = stats.collect(tmp_path, "run1", [{"label": x} for x in ("planner", "testing", "judge")])
    assert [a["label"] for a in agents] == ["planner", "judge"] and problem == "no transcript for: testing"
    assert stats.totals(agents)["output"] == 80 and stats.totals(None) is None


def test_unusable_transcripts(tmp_path):
    assert stats.collect(None, "r", [])[0] is None
    assert stats.collect(tmp_path / "nope", "r", [])[1] == "no agent transcripts found"
    write_transcript(tmp_path, "1", "planner", "other", [])
    assert "do not belong" in stats.collect(tmp_path, "run1", [])[1]


def test_unread(tmp_path):
    write_transcript(tmp_path, "1", "documentation", "run1", ["C:\\w\\a.md"], ["C:/w/b.md"])
    agents, _ = stats.collect(tmp_path, "run1", [])
    assert stats.unread(["C:/w/A.md", "C:/w/b.md"], agents, "documentation") == ["C:/w/b.md"]
    assert stats.unread(["C:/w/a.md"], agents, "other") is None


def test_inspected_unverified(tmp_path):
    write_transcript(tmp_path, "1", "correctness", "run1",
                     ["C:\\w\\run1\\head\\src\\A.py", f"{HEAD}/b.py", "C:/elsewhere/d.py"], [f"{HEAD}/c.py"])
    agents, _ = stats.collect(tmp_path, "run1", [])
    claimed = ["src/A.py", "head/b.py", "./b.py", "c.py", "d.py"]
    assert stats.inspected_unverified(claimed, agents, "correctness", HEAD) == ["c.py", "d.py"]
    assert stats.inspected_unverified(claimed, agents, "testing", HEAD) is None
    assert stats.inspected_unverified(claimed, None, "correctness", HEAD) is None


def test_outside_reads(tmp_path):
    write_transcript(tmp_path, "1", "judge", "run1", [f"{HEAD}/a.py", "C:/repo/.git/logs/HEAD", f"{HEAD}/../../run2/x"],
                     ["D:/other"])
    agents, _ = stats.collect(tmp_path, "run1", [])
    a = agents[0]
    a["file_calls"] += [("Grep", "", "x", False), ("Glob", "", f"{HEAD}/**", False), ("Grep", "C:/w/run10", "x", False)]
    out = stats.outside_reads(a, ["C:/w/run1", "C:/skill"])
    assert [(o["path"], o["blocked"]) for o in out] == [
        ("C:/repo/.git/logs/HEAD", False), (f"{HEAD}/../../run2/x", False), ("D:/other", True),
        ("(working folder)", False), ("C:/w/run10", False)]
