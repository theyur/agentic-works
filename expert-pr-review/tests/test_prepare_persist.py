import json
from pathlib import Path

import common as c
import persist
import prepare
from conftest import git, run_main, write_transcript


def _status_snapshot(clone: Path):
    return git("status", "--porcelain", cwd=clone), (clone / ".git" / "index").read_bytes(), \
        git("rev-parse", "HEAD", cwd=clone), git("for-each-ref", cwd=clone)


def test_glob_regex():
    r = prepare.glob_to_regex
    assert r("secret-area/").match("secret-area/a/b.py")
    assert r("**/*.feature").match("x/y/z.feature")
    assert r("*.md").match("a.md") and not r("*.md").match("d/a.md")
    assert r("docs").match("docs/x.md")


def test_numstat_rename_parse():
    raw = b"1\t2\tsrc/a.py\x000\t0\t\x00old.md\x00new.md\x00-\t-\tbin.png\x00"
    out = prepare.parse_numstat_z(raw)
    assert out[1] == {"path": "new.md", "old_path": "old.md", "added": 0, "removed": 0}
    assert out[2]["added"] is None
    assert prepare.parse_name_status_z(b"M\x00src/a.py\x00R100\x00old.md\x00new.md\x00") == \
        {"src/a.py": "M", "new.md": "R"}


def test_local_target(epr_home, fixture_repo):
    clone = fixture_repo["clone"]
    before = _status_snapshot(clone)
    rc, out = run_main(prepare, ["--local"], cwd=clone)
    assert rc == 0, out
    assert _status_snapshot(clone) == before
    ws, rd = Path(out["work_dir"]), Path(out["report_dir"])
    meta = c.read_json(rd / "metadata.json")
    assert meta["status"] == "running" and meta["target"]["branch"] == "feature"
    assert meta["range"]["head"] == fixture_repo["head"] and meta["range"]["merge_base"] == fixture_repo["base"]
    assert "local-feature" in rd.as_posix()
    changed = {x["path"]: x for x in c.read_json(ws / "changed.json")}
    assert changed["README.rst"]["status"] == "R" and changed["src/calc.py"]["added"] == 2
    assert "b == 0" in (ws / "head" / "src" / "calc.py").read_text()
    assert c.marker_path().is_file()
    args = c.read_json(ws / "workflow-args.json")
    assert args["schemas"]["findings"]["type"] == "object" and args["schemas"]["plan"]["type"] == "object"
    assert args["mandatory"][0]["role"] == "correctness"  # calc.py is code
    assert args["modes"]["max_reviewers"] == 4 and "fable" not in args["modes"]["judge"]
    assert {r["role"] for r in args["catalogue"] if r["available"]} == set(
        c.read_json(c.SKILL_DIR / "references" / "routing.json")["catalogue"])  # every role has its card
    assert args["speckit"] is None and args["governing_changes"] == []
    assert args["mandatory"] == [args["mandatory"][0]]


def test_active_run_blocks_then_force(epr_home, fixture_repo):
    clone = fixture_repo["clone"]
    rc, first = run_main(prepare, ["--local"], cwd=clone)
    assert rc == 0
    rc, out = run_main(prepare, ["--local"], cwd=clone)
    assert rc == 2 and "still marked active" in out["error"]
    rc, out = run_main(prepare, ["--local --force"], cwd=clone)
    assert rc == 0, out
    assert c.read_json(Path(first["report_dir"]) / "metadata.json")["status"] == "failed"
    assert not Path(first["work_dir"]).exists()


def test_pr_target_with_exclude(epr_home, fixture_repo, tmp_path):
    ident = c.identity_str(c.local_identity(fixture_repo["upstream"]))
    cfg = json.loads((epr_home / "config.json").read_text())
    cfg["repos"] = {ident: {"exclude_paths": ["secret-area/"]}}
    (epr_home / "config.json").write_text(json.dumps(cfg))
    clone = fixture_repo["clone"]
    before = _status_snapshot(clone)
    rc, out = run_main(prepare, ["1"], cwd=clone)
    assert rc == 0, out
    assert _status_snapshot(clone) == before
    ws, rd = Path(out["work_dir"]), Path(out["report_dir"])
    meta = c.read_json(rd / "metadata.json")
    assert meta["range"]["head"] == fixture_repo["head"] and meta["target"]["pr"] == 1
    assert rd.parent.name == "pr-1"
    assert not (ws / "head" / "secret-area").exists() or not any((ws / "head" / "secret-area").iterdir())
    assert "secret-area" not in (ws / "diff.patch").read_text()
    assert all(not x["path"].startswith("secret-area") for x in c.read_json(ws / "changed.json"))
    assert any("excluded by config" in l for l in meta["limitations"])
    assert any("base branch unknown" in l for l in meta["limitations"])


def test_bad_target(epr_home, fixture_repo):
    rc, out = run_main(prepare, ["https://example.com/not/a/pr"], cwd=fixture_repo["clone"])
    assert rc == 2 and "not a PR number" in out["error"]


def _candidate(**kw):
    base = {"local_id": "1", "category": "defect", "severity": "high", "confidence": "high",
            "location": {"path": "src/calc.py", "line": 3, "snapshot": "head"}, "claim": "Division by zero returns 0",
            "trigger": "b == 0", "impact": "silent wrong result", "evidence": [{"path": "src/calc.py", "line": 3,
                                                                                 "note": "returns 0"}],
            "assumptions": [], "pre_existing": "no", "suggestion": "raise instead", "id": "COR-001"}
    base.update(kw)
    return base


def _adjudication(**kw):
    final = {"local_id": "a", "from": ["COR-001"], "category": "defect", "severity": "high", "confidence": "high",
             "location": {"path": "src/calc.py", "line": 3, "snapshot": "head"}, "claim": "Zero | hides\nan error",
             "trigger": "b == 0", "impact": "wrong result", "evidence": [{"path": "src/calc.py", "note": "seen"}],
             "recommendation": "raise instead"}
    base = {"dispositions": [{"candidate_id": "COR-001", "disposition": "accepted", "reason": "a | b\nchecked"}],
            "final_findings": [final], "coverage_gaps": ["callers not checked"], "escalation_decision": "nothing open",
            "judge_verdict": "changes-recommended", "limitations": ["cannot run code"]}
    base.update(kw)
    return base


def _result(rid, **kw):
    base = {"run_id": rid, "routing": {"selected": [{"role": "correctness", "mandatory": True}]}, "failures": [],
            "judge_status": "ok", "adjudication": _adjudication(), "adjudication2": None, "escalation": None,
            "calls": [{"label": "correctness", "role": "correctness", "model": "sonnet", "effort": "medium"}],
            "findings": {"correctness": {"role": "correctness", "inspected": ["src/calc.py", "src/other.py"],
                                         "coverage": "full", "uncertainties": [], "missing_evidence": [], "focus_results": [],
                                         "candidates": [_candidate()]}}}
    base.update(kw)
    return base


def _persist(fixture_repo, transcripts=None, wrap=False, **kw):
    rc, out = run_main(prepare, ["--local"], cwd=fixture_repo["clone"])
    assert rc == 0, out
    ws, rd = Path(out["work_dir"]), Path(out["report_dir"])
    res = _result(out["run_id"], **kw)
    (ws / "result.json").write_text(json.dumps({"summary": "s", "result": res} if wrap else res))
    extra = ["--transcripts", str(transcripts(out["run_id"], ws))] if transcripts else []
    rc, r = run_main(persist, ["--run", out["run_id"], "--result", str(ws / "result.json"), *extra])
    return rc, r, ws, rd


def test_persist_writes_report_and_cleans_up(epr_home, fixture_repo):
    rc, res, ws, rd = _persist(fixture_repo, wrap=True)
    assert rc == 0, res
    assert res["status"] == "complete" and res["verdict"] == "changes-recommended"
    meta = c.read_json(rd / "metadata.json")
    assert meta["status"] == "complete"
    assert (rd / "findings" / "correctness.json").is_file()
    md = (rd / "review.md").read_text(encoding="utf-8")
    for s in ("F-001", "blocking", "src/calc.py:3", "Zero | hides an error", "a \\| b checked", "callers not checked",
              "judge: cannot run code", "**CI:** not available", "no transcript directory given"):
        assert s in md, s
    adjud = c.read_json(rd / "adjudication.json")
    assert adjud["final_findings"][0]["id"] == "F-001" and adjud["dispositions"][0]["candidate_id"] == "COR-001"
    assert c.read_json(rd.parent / "latest.json")["run_id"] == meta["run_id"]
    assert c.read_json(rd.parent / "feedback" / f"{meta['run_id']}.json")["findings"] == {"F-001": "unassessed"}
    assert not ws.exists() and not c.marker_path().exists()


def test_persist_judge_failed_or_invalid(epr_home, fixture_repo):
    for kw in ({"adjudication": None, "judge_status": "failed"}, {"adjudication": {"dispositions": "x"}},
               {"judge_status": "failed"}):
        rc, res, ws, rd = _persist(fixture_repo, **kw)
        assert rc == 0 and res["status"] == "partial" and res["verdict"] == "inconclusive", kw
    rc, res, ws, rd = _persist(fixture_repo, adjudication=None)
    assert res["counts"]["unresolved"] == 1 and "Unresolved candidates" in (rd / "review.md").read_text(encoding="utf-8")


def test_persist_escalation_refused_and_second_pass(epr_home, fixture_repo):
    q = {"role": "security", "focus": ["f"], "reason": "why"}
    _, res, _, rd = _persist(fixture_repo, escalation={"requested": q, "allowed": False, "reason": "no role card yet"})
    assert any("security" in x and "not run" in x for x in res["limitations"])
    assert "requested but not run: no role card yet" in (rd / "review.md").read_text(encoding="utf-8")

    f = _result("x")["findings"]
    f["reliability-esc"] = {**f["correctness"], "role": "reliability", "inspected": [],
                            "candidates": [_candidate(id="REL-E01")]}
    a2 = _adjudication(dispositions=[{"candidate_id": "REL-E01", "disposition": "rejected", "reason": "guarded"}],
                       final_findings=[], judge_verdict="changes-recommended")
    _, res, _, rd = _persist(fixture_repo, findings=f, adjudication2=a2, escalation={
        "requested": {**q, "role": "reliability"}, "allowed": True, "reason": None, "model": "opus", "effort": "medium"})
    assert (res["counts"]["accepted"], res["counts"]["rejected"], res["counts"]["final"]) == (1, 1, 1)
    md = (rd / "review.md").read_text(encoding="utf-8")
    assert "**Escalation to reliability** (opus/medium)" in md and "2 passes" in md
    assert (rd / "findings" / "reliability-esc.json").is_file()


def test_persist_rejects_foreign_result(epr_home, fixture_repo):
    rc, res, ws, rd = _persist(fixture_repo, run_id="other")
    assert rc == 2 and "belongs to run other" in res["error"]
    assert ws.exists() and c.read_json(rd / "metadata.json")["status"] == "running"
    rc, res = run_main(persist, ["--run", rd.name, "--result", str(ws / "context.json")])
    assert rc == 2 and "no 'findings'" in res["error"]


def test_persist_statistics_from_transcripts(epr_home, fixture_repo, tmp_path):
    def transcripts(run_id, ws):
        d = tmp_path / "wf"
        write_transcript(d, "1", "correctness", run_id, [str(ws / "head" / "src" / "calc.py"), "Z:/repo/.git/HEAD"],
                         ["Z:/repo/x"])
        return d
    rc, res, ws, rd = _persist(fixture_repo, transcripts=transcripts)
    stats = c.read_json(rd / "statistics.json")
    a = stats["agents"][0]
    assert a["tokens"] == {"input": 10, "output": 70, "cache_read": 100, "cache_write": 5}
    assert a["inspected_unverified"] == ["src/other.py"] and "read_paths" not in a
    assert a["requested_effort"] == "medium" and a["actual_efforts"] == ["medium"]
    assert stats["roles"]["correctness"]["final_unique"] == 1
    assert any("did not open: src/other.py" in x for x in res["limitations"])
    md = (rd / "review.md").read_text(encoding="utf-8")
    assert "| correctness | claude-x | medium | 10 | 70 |" in md
    assert any("read outside the review snapshot: Read Z:/repo/.git/HEAD;" in x for x in res["limitations"])
    assert "1 attempt(s) to read outside" in md and "file_calls" not in a


def test_persist_invalid_result_is_partial(epr_home, fixture_repo):
    rc, out = run_main(prepare, ["--local"], cwd=fixture_repo["clone"])
    ws, rd = Path(out["work_dir"]), Path(out["report_dir"])
    bad = {"findings": {"correctness": {"role": "correctness", "coverage": "nope"}, "reliability": None}}
    (ws / "result.json").write_text(json.dumps(bad))
    rc, res = run_main(persist, ["--run", out["run_id"], "--result", str(ws / "result.json")])
    assert rc == 0 and res["status"] == "partial"
    assert (rd / "invalid" / "correctness.json").is_file()
    md = (rd / "review.md").read_text(encoding="utf-8")
    assert "None.\n\n## 4." in md
    assert [l[:5] for l in md.splitlines() if l.startswith("## ")] == ["## 1.", "## 2.", "## 3.", "## 4.", "## 5.",
                                                                       "## 6.", "## 7."]


def test_changed_lines_ignores_header_lookalikes():
    patch = (b"diff --git a/x.py b/x.py\n--- a/x.py\n+++ b/x.py\n@@ -1 +1 @@\n--- not a header\n+++ added\n"
             b"diff --git a/gone.py b/gone.py\n--- a/gone.py\n+++ /dev/null\n@@ -1 +0,0 @@\n-lock (x)\n")
    out = prepare.changed_lines(patch)
    assert out == {"x.py": ["-- not a header", "++ added"], "gone.py": ["lock (x)"]}


def test_mandatory_rules():
    rt = c.read_json(c.SKILL_DIR / "references" / "routing.json")
    rules, docs = rt["rules"], rt["doc_globs"]
    def roles(paths, patch=b""):
        return {m["role"] for m in prepare.mandatory_roles(rules, [{"path": p} for p in paths], patch, docs)}
    assert roles(["README.md", "docs/a.md", ".github/ISSUE_TEMPLATE/bug.yml"]) == set()
    doc_patch = b"diff --git a/docs/x.md b/docs/x.md\n--- a/docs/x.md\n+++ b/docs/x.md\n@@ -1 +1 @@\n+retry with timeout\n"
    assert roles(["docs/x.md"], doc_patch) == set()
    assert roles(["specs/001-a/ac/runs/run-001/analyze-1/ac-results.trx", "specs/001-a/ac/runs/r/x.json"]) == set()
    assert roles([".github/workflows/ci.yml"]) == {"operability"}
    assert roles(["src/App.cs"]) == {"correctness"}
    assert "data-integrity" in roles(["src/Db/Migrations/001_init.cs"])
    p = b"diff --git a/s.cs b/s.cs\n--- a/s.cs\n+++ b/s.cs\n@@ -1 +1 @@\n+  await Task.Run(() => x, ct);\n"
    assert {"correctness", "reliability"} <= roles(["s.cs"], p)
    sec = prepare.mandatory_roles(rules, [{"path": "Api/AuthController.cs"}], b"", docs)
    assert [m for m in sec if m["role"] == "security"][0]["reasons"][0].startswith("authentication")


def test_persist_records_plan_routing_and_mandatory_gap(epr_home, fixture_repo):
    rc, out = run_main(prepare, ["--local"], cwd=fixture_repo["clone"])
    ws, rd = Path(out["work_dir"]), Path(out["report_dir"])
    plan = {"summary": "Guard div by zero", "risk": "low", "risk_rationale": "small", "components": ["calc"],
            "features": [], "roles": [{"role": "correctness", "focus": ["div"], "hard": False, "priority": 1}],
            "omitted": [{"role": "performance", "reason": "trivial"}], "uncertainties": ["none really"]}
    routing = {"selected": [{"role": "correctness", "mandatory": True, "mandatory_reasons": ["code changed"],
                             "focus": ["div"], "priority": 1, "hard": False, "model": "sonnet", "effort": "medium"}],
               "dropped": [{"role": "testing", "reason": "reviewer cap 1"}],
               "unavailable": [{"role": "security", "reason": "mandatory, but no role card yet"}],
               "hard_denied": [], "cap": 1, "cap_exceeded": False, "planner_failed": False, "mandatory": []}
    res = {"plan": plan, "routing": routing, "failures": [], "judge_status": "ok",
           "adjudication": _adjudication(dispositions=[], final_findings=[]),
           "findings": {"correctness": {"role": "correctness", "inspected": ["src/calc.py"], "coverage": "full",
                                        "uncertainties": [], "missing_evidence": [], "focus_results": [], "candidates": []}}}
    (ws / "result.json").write_text(json.dumps(res))
    rc, r = run_main(persist, ["--run", out["run_id"], "--result", str(ws / "result.json")])
    assert rc == 0 and r["status"] == "complete" and r["verdict"] == "inconclusive"
    assert c.read_json(rd / "review-plan.json")["risk"] == "low"
    assert c.read_json(rd / "routing.json")["unavailable"][0]["role"] == "security"
    md = (rd / "review.md").read_text(encoding="utf-8")
    for s in ("Risk (planner):** low", "**correctness** (mandatory; sonnet/medium)", "trigger: code changed",
              "**security** not run", "**testing** dropped: reviewer cap 1", "**performance** not planned",
              "planner: none really"):
        assert s in md, s


def test_persist_planner_failed_is_partial(epr_home, fixture_repo):
    rc, out = run_main(prepare, ["--local"], cwd=fixture_repo["clone"])
    ws = Path(out["work_dir"])
    res = {"plan": None, "routing": {"selected": [], "planner_failed": True}, "findings": {}, "failures": []}
    (ws / "result.json").write_text(json.dumps(res))
    rc, r = run_main(persist, ["--run", out["run_id"], "--result", str(ws / "result.json")])
    assert r["status"] == "partial"


def test_persist_reports_spec_kit(epr_home, fixture_repo):
    f = {"dir": "specs/001-a", "confidence": "high", "evidence": ["branch"], "missing": ["plan.md"]}
    sk = {"confirmed": [f], "rejected": [{"dir": "specs/9", "reason": "no such feature folder"}], "notes": ["n1"],
          "constitution": ".specify/memory/constitution.md"}
    _, res, _, rd = _persist(fixture_repo, speckit=sk)
    md = (rd / "review.md").read_text(encoding="utf-8")
    assert "`specs/001-a` (link confidence high): branch; missing: plan.md" in md
    assert any("specs/9" in x for x in res["limitations"]) and "Spec Kit: n1" in res["limitations"]
    assert c.read_json(rd / "routing.json")["speckit"]["confirmed"] == [f]
    _, res, _, rd = _persist(fixture_repo, speckit={**sk, "confirmed": [], "rejected": [], "notes": []})
    assert any("no Spec Kit feature was confirmed" in x for x in res["limitations"])


def test_persist_checks_required_reading(epr_home, fixture_repo, tmp_path):
    read_both = []

    def transcripts(run_id, ws):
        d = tmp_path / f"wf{len(read_both)}"
        files = ["head/src/calc.py", "head/src/other.py", "base-docs/A.md"] + (["head/A.md"] if read_both else [])
        write_transcript(d, "1", "correctness", run_id, [str(ws / f) for f in files])
        return d
    for expect in ("partial", "full"):
        rc, out = run_main(prepare, ["--local"], cwd=fixture_repo["clone"])
        ws, rd = Path(out["work_dir"]), Path(out["report_dir"])
        base = out["work_dir"]
        res = _result(out["run_id"], required_reading={"correctness": [f"{base}/base-docs/A.md", f"{base}/head/A.md"]})
        (ws / "result.json").write_text(json.dumps(res))
        rc, r = run_main(persist, ["--run", out["run_id"], "--result", str(ws / "result.json"), "--transcripts",
                                   str(transcripts(out["run_id"], ws))])
        assert rc == 0, r
        assert c.read_json(rd / "findings" / "correctness.json")["coverage"] == expect
        assert any("did not open required document(s): head/A.md" in x for x in r["limitations"]) == (expect == "partial")
        agent = c.read_json(rd / "statistics.json")["agents"][0]
        assert agent.get("required_unread") == (["head/A.md"] if expect == "partial" else None)
        assert ("lowered because" in (rd / "review.md").read_text(encoding="utf-8")) == (expect == "partial")
        read_both.append(1)
