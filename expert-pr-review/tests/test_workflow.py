"""Workflow routing logic, run under Node with stubbed agent/parallel/log (no model calls)."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

import common as c

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "src" / "skill" / "workflow" / "review.workflow.js"
HARNESS = Path(__file__).resolve().parent / "wf_harness.mjs"
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(not NODE, reason="node not installed")

ROUTING = c.read_json(c.SKILL_DIR / "references" / "routing.json")
CFG = c.read_json(c.SKILL_DIR / "config.default.json")
AVAILABLE = {"correctness", "reliability", "testing", "documentation"}


def make_args(mode="standard", mandatory=(), available=AVAILABLE, speckit=None, governing=()):
    m = dict(CFG["modes"][mode])
    m["judge"] = {k: v for k, v in m["judge"].items() if k != "fable"}
    return {
        "run_id": "r1", "mode": mode,
        "paths": {k: f"/w/{k}" for k in ("work_dir", "head", "diff", "changed", "context", "roles_dir", "planner_ref",
                                          "judge_ref", "speckit_ref")},
        "modes": m, "speckit": speckit, "governing_changes": list(governing),
        "catalogue": [{"role": r, "prefix": v["prefix"], "summary": v["summary"], "available": r in available}
                      for r, v in ROUTING["catalogue"].items()],
        "mandatory": [{"role": r, "reasons": [f"rule for {r}"]} for r in mandatory],
        "schemas": {"plan": {}, "findings": {}, "adjudication": {}},
    }


def plan(*roles, risk="medium"):
    """roles: (role, priority, hard)"""
    return {"summary": "s", "risk": risk, "risk_rationale": "r", "components": [], "features": [],
            "roles": [{"role": r, "focus": [f"focus {r}"], "hard": h, "priority": p} for r, p, h in roles],
            "omitted": [], "uncertainties": []}


def run(tmp_path, args, plan_obj, reviews=None, judges=None):
    sc = tmp_path / "scenario.json"
    sc.write_text(json.dumps({"args": args, "plan": plan_obj, "reviews": reviews or {},
                              "judges": judges or {}}))
    p = subprocess.run([NODE, str(HARNESS), str(SCRIPT), str(sc)], capture_output=True, text=True, encoding="utf-8")
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout)


def roles_of(out):
    return [s["role"] for s in out["result"]["routing"]["selected"]]


def test_planner_picks_routed_with_models(tmp_path):
    out = run(tmp_path, make_args(mandatory=["correctness"]),
              plan(("testing", 2, False), ("correctness", 1, False), ("reliability", 3, True)))
    assert roles_of(out) == ["correctness", "testing", "reliability"]
    rev = {c["label"]: c for c in out["calls"] if c["agentType"] == "pr-expert-reviewer"}
    assert rev["reliability"]["model"] == "opus" and rev["reliability"]["effort"] == "medium"
    assert rev["testing"]["model"] == "sonnet"
    assert "focus testing" in rev["testing"]["prompt"] and "rule for correctness" in rev["correctness"]["prompt"]
    planner = out["calls"][0]
    assert planner["agentType"] == "pr-expert-planner" and planner["model"] == "sonnet"


def test_cap_trims_optional_never_mandatory(tmp_path):
    out = run(tmp_path, make_args(mode="economy", mandatory=["reliability"]),
              plan(("testing", 1, False), ("correctness", 2, False)))
    r = out["result"]["routing"]
    assert roles_of(out) == ["reliability", "testing"]
    assert r["dropped"] == [{"role": "correctness", "reason": "reviewer cap 2"}]
    assert not r["cap_exceeded"]


def test_mandatory_exceeding_cap_all_run(tmp_path):
    out = run(tmp_path, make_args(mode="economy", mandatory=["correctness", "reliability", "testing"]), plan())
    assert sorted(roles_of(out)) == ["correctness", "reliability", "testing"]
    assert out["result"]["routing"]["cap_exceeded"] is True


def test_planner_cannot_remove_mandatory(tmp_path):
    out = run(tmp_path, make_args(mandatory=["reliability"]), plan(("testing", 1, False)))
    assert set(roles_of(out)) == {"reliability", "testing"}


def test_unknown_and_unavailable_roles(tmp_path):
    out = run(tmp_path, make_args(mandatory=["security"]),
              plan(("bogus", 1, False), ("performance", 2, False), ("testing", 3, False)))
    r = out["result"]["routing"]
    assert roles_of(out) == ["testing"]
    assert {"role": "bogus", "reason": "unknown role"} in r["dropped"]
    assert {"role": "performance", "reason": "no role card yet"} in r["dropped"]
    assert r["unavailable"] == [{"role": "security", "reason": "mandatory, but no role card yet"}]
    assert any("security" in f for f in out["result"]["failures"])


def test_hard_cap_and_economy_has_no_hard(tmp_path):
    p = plan(("correctness", 1, True), ("reliability", 2, True))
    out = run(tmp_path, make_args(), p)
    sel = {s["role"]: s for s in out["result"]["routing"]["selected"]}
    assert sel["correctness"]["hard"] and not sel["reliability"]["hard"]
    assert out["result"]["routing"]["hard_denied"] == [{"role": "reliability", "reason": "hard-role cap 1"}]
    out = run(tmp_path, make_args(mode="economy"), p)
    assert all(not s["hard"] and s["model"] == "sonnet" for s in out["result"]["routing"]["selected"])


def hard_roles(out):
    return {s["role"]: s["hard_reason"] for s in out["result"]["routing"]["selected"] if s["hard"]}


def test_hard_slot_by_rule_when_planner_flags_none(tmp_path):
    p = (("testing", 2, False), ("correctness", 1, False))
    for risk in ("medium", "high", "critical"):
        out = run(tmp_path, make_args(mandatory=["testing"]), plan(*p, risk=risk))
        assert hard_roles(out) == {"correctness": f"rule: risk {risk}"}  # by priority, not mandatory first
        assert {x["label"]: x["model"] for x in out["calls"]}["correctness"] == "opus"
    assert hard_roles(run(tmp_path, make_args(), plan(*p, risk="low"))) == {}
    assert hard_roles(run(tmp_path, make_args(mode="economy"), plan(*p, risk="high"))) == {}
    assert hard_roles(run(tmp_path, make_args(mode="deep"), plan(*p, risk="high"))) == {"correctness": "rule: risk high"}
    assert hard_roles(run(tmp_path, make_args(), plan(risk="high"))) == {}  # nothing selected


def test_hard_rule_yields_to_planner_flag_and_covers_planner_failure(tmp_path):
    out = run(tmp_path, make_args(), plan(("correctness", 1, False), ("testing", 2, True)))
    assert hard_roles(out) == {"testing": "planner"}
    assert hard_roles(run(tmp_path, make_args(), None)) == {"correctness": "rule: risk unknown"}


def test_planner_null_fallback(tmp_path):
    out = run(tmp_path, make_args(mandatory=["reliability"]), None)
    r = out["result"]["routing"]
    assert r["planner_failed"] is True
    assert roles_of(out) == ["reliability", "correctness"]
    assert out["result"]["plan"] is None


def test_reviewer_null_and_ids(tmp_path):
    cand = {"local_id": "x", "category": "risk", "severity": "low", "confidence": "low",
            "location": {"path": "a", "snapshot": "head"}, "claim": "c", "trigger": "t", "impact": "i",
            "evidence": [], "assumptions": [], "pre_existing": "no", "suggestion": "s"}
    rel = {"role": "wrong", "inspected": [], "coverage": "full", "uncertainties": [], "missing_evidence": [],
           "candidates": [cand, cand]}
    out = run(tmp_path, make_args(mandatory=["reliability"]), plan(("testing", 1, False)),
              reviews={"testing": None, "reliability": rel})
    f = out["result"]["findings"]
    assert f["testing"] is None
    assert f["reliability"]["role"] == "reliability"
    assert [x["id"] for x in f["reliability"]["candidates"]] == ["REL-001", "REL-002"]
    assert any("testing returned null" in x for x in out["result"]["failures"])


def test_docs_only_no_roles(tmp_path):
    out = run(tmp_path, make_args(), plan())
    assert roles_of(out) == [] and out["result"]["findings"] == {}


# ---------------------------------------------------------------- judge and escalation

def review(*claims):
    return {"role": "x", "inspected": ["a"], "coverage": "full", "uncertainties": [], "missing_evidence": ["m1"],
            "focus_results": [{"item": 1, "status": "done", "note": "a:1"}],
            "candidates": [{"local_id": str(n), "category": "defect", "severity": "high", "confidence": "high",
                            "location": {"path": "a", "snapshot": "head"}, "claim": x, "trigger": "t", "impact": "i",
                            "evidence": [], "assumptions": [], "pre_existing": "no", "suggestion": "s"}
                           for n, x in enumerate(claims)]}


def judged(request=None, **disp):
    out = {"dispositions": [{"candidate_id": k.replace("_", "-"), "disposition": v, "reason": "r"}
                            for k, v in disp.items()],
           "final_findings": [], "coverage_gaps": [], "escalation_decision": "d", "judge_verdict": "inconclusive", "limitations": []}
    if request:
        out["escalation_request"] = {"role": request, "focus": ["check the lock"], "reason": "possible race"}
    return out


def labels(out):
    return [x["label"] for x in out["calls"]]


def test_judge_gets_candidates_and_coverage(tmp_path):
    out = run(tmp_path, make_args(mandatory=["correctness", "security"]), plan(("testing", 2, False)),
              reviews={"correctness": review("claim one"), "testing": None})
    j = out["calls"][-1]
    assert (j["label"], j["agentType"], j["model"], j["effort"]) == ("judge", "pr-expert-judge", "opus", "high")
    for s in ('"id":"COR-001"', "claim one", "not checked: m1", "testing: FAILED", "security: NOT RUN", "/w/judge_ref",
              "One escalation is allowed"):
        assert s in j["prompt"], s
    assert "local_id" not in j["prompt"]
    r = out["result"]
    assert r["judge_status"] == "ok" and r["escalation"] is None and r["adjudication2"] is None
    assert [x["label"] for x in r["calls"]] == labels(out) and r["calls"][1]["role"] == "correctness"


def test_judge_null(tmp_path):
    out = run(tmp_path, make_args(mandatory=["correctness"]), plan(), judges={"judge": None})
    assert out["result"]["judge_status"] == "failed" and any("judge returned null" in f for f in out["result"]["failures"])


def test_judge_skipped_without_reviewer_result(tmp_path):
    out = run(tmp_path, make_args(mandatory=["correctness"]), plan(), reviews={"correctness": None})
    assert out["result"]["judge_status"] == "skipped" and "judge" not in labels(out)
    assert run(tmp_path, make_args(), plan())["result"]["judge_status"] == "skipped"


def test_escalation_runs_once(tmp_path):
    out = run(tmp_path, make_args(mandatory=["correctness"]), plan(risk="low"),
              reviews={"correctness": review("old"), "reliability-esc": review("race")},
              judges={"judge": judged("reliability", COR_001="accepted"),
                      "judge-2": judged("testing", REL_E01="accepted")})
    assert labels(out) == ["planner", "correctness", "judge", "reliability-esc", "judge-2"]  # no second escalation
    r = out["result"]
    assert r["findings"]["reliability-esc"]["candidates"][0]["id"] == "REL-E01"
    assert r["escalation"]["allowed"] and r["escalation"]["hard"] and r["escalation"]["model"] == "opus"
    esc, j2 = out["calls"][3]["prompt"], out["calls"][4]["prompt"]
    assert "/reliability.md" in esc and "check the lock" in esc and "possible race" in esc and "COR-001" in esc
    assert "Judge pass: 2" in j2 and "REL-E01" in j2 and "New candidates, 1" in j2


def test_escalation_uses_reviewer_model_when_hard_budget_is_spent(tmp_path):
    out = run(tmp_path, make_args(), plan(("correctness", 1, True)), judges={"judge": judged("reliability")})
    assert out["result"]["escalation"]["hard"] is False and out["result"]["escalation"]["model"] == "sonnet"


def test_escalation_refused(tmp_path):
    for mode, role, why in (("economy", "reliability", "allows no escalation"), ("standard", "bogus", "unknown role"),
                            ("standard", "security", "no role card yet")):
        out = run(tmp_path, make_args(mode=mode, mandatory=["correctness"]), plan(), judges={"judge": judged(role)})
        assert labels(out) == ["planner", "correctness", "judge"]
        assert out["result"]["escalation"]["allowed"] is False and why in out["result"]["escalation"]["reason"]


def test_escalation_second_pass_only_when_useful(tmp_path):
    a = make_args(mandatory=["correctness"])
    rv = {"correctness": review("old")}
    out = run(tmp_path, a, plan(), reviews=rv, judges={"judge": judged("reliability", COR_001="accepted")})
    assert "judge-2" not in labels(out)  # nothing new, nothing open
    out = run(tmp_path, a, plan(), reviews=rv, judges={"judge": judged("reliability", COR_001="unresolved")})
    assert "judge-2" in labels(out)


def test_escalation_failures(tmp_path):
    a = make_args(mandatory=["correctness"])
    out = run(tmp_path, a, plan(), reviews={"reliability-esc": None}, judges={"judge": judged("reliability")})
    assert out["result"]["findings"]["reliability-esc"] is None and out["result"]["judge_status"] == "ok"
    out = run(tmp_path, a, plan(), reviews={"reliability-esc": review("race")},
              judges={"judge": judged("reliability"), "judge-2": None})
    assert out["result"]["judge_status"] == "failed"


def test_focus_is_numbered_and_open_items_go_to_the_judge(tmp_path):
    p = plan(("correctness", 1, False), ("testing", 2, False))
    p["roles"][0]["focus"] = ["look at A", "look at B", "look at C"]
    done = {**review(), "focus_results": [{"item": 1, "status": "done", "note": "a:1"},
                                          {"item": 2, "status": "partly", "note": "b unread"}]}
    out = run(tmp_path, make_args(mandatory=["correctness"]), p,
              reviews={"correctness": done, "testing": {**review(), "focus_results": []}})
    prompts = {x["label"]: x["prompt"] for x in out["calls"]}
    assert "1. look at A\n2. look at B\n3. look at C" in prompts["correctness"]
    assert [x["status"] for x in out["result"]["focus"]["correctness"]] == ["done", "partly", "not-reported"]
    must = prompts["judge"].split("Unfinished focus of mandatory roles")[1]
    assert "focus 2 (partly): look at B" in must and "focus 3 (not-reported): look at C" in must
    assert "look at A" not in must and "focus testing" not in must  # done, and not mandatory
    assert "focus 1 not-reported: focus testing" in prompts["judge"]
    assert "focus 1 done: look at A (reviewer: a:1)" in prompts["judge"]  # notes of finished items too (M6 pilot run 4)


def test_no_open_focus_no_decision_list(tmp_path):
    out = run(tmp_path, make_args(mandatory=["correctness"]), plan(("correctness", 1, False)))
    assert "Unfinished focus" not in out["calls"][-1]["prompt"]


# ---------------------------------------------------------------- Spec Kit

SPEC = {"constitution": ".specify/memory/constitution.md", "feature_dirs": ["specs/001-a", "specs/002-b"], "notes": ["n1"],
        "candidates": [{"dir": "specs/002-b", "confidence": "high", "evidence": ["the diff changes it"],
                        "missing": ["plan.md"]},
                       {"dir": "specs/001-a", "confidence": "low", "evidence": ["number only"], "missing": []}]}


def with_features(p, *dirs):
    return {**p, "features": [{"dir": d, "association_confidence": "medium", "evidence": ["e"]} for d in dirs]}


def test_confirmed_features_reach_doc_roles_only(tmp_path):
    gov = [{"path": "CLAUDE.md", "kind": "project-rules", "status": "M", "base_copy": "/w/base-docs/CLAUDE.md"}]
    out = run(tmp_path, make_args(mandatory=["documentation", "reliability"], speckit=SPEC, governing=gov),
              with_features(plan(), "./specs/002-b/", "specs/002-b", "specs/009-x"))
    sk = out["result"]["speckit"]
    assert [x["dir"] for x in sk["confirmed"]] == ["specs/002-b"] and sk["confirmed"][0]["missing"] == ["plan.md"]
    assert sk["rejected"] == [{"dir": "specs/009-x", "reason": "no such feature folder"}]
    prompts = {x["label"]: x["prompt"] for x in out["calls"]}
    assert "specs/001-a (evidence low): number only" in prompts["planner"] and "note: n1" in prompts["planner"]
    for who in ("documentation", "judge"):
        assert "specs/002-b (link confidence medium); missing: plan.md" in prompts[who]
        assert "base copy: /w/base-docs/CLAUDE.md" in prompts[who] and "specs/001-a" not in prompts[who]
    assert "Spec Kit" not in prompts["reliability"] and "base-docs" not in prompts["reliability"]


def test_no_confirmed_feature_is_said_and_never_guessed(tmp_path):
    out = run(tmp_path, make_args(mandatory=["documentation"], speckit=SPEC), plan())
    assert out["result"]["speckit"]["confirmed"] == []
    assert "do not hold the change against any feature spec" in out["calls"][1]["prompt"]


def test_planner_failure_uses_strong_candidates_only(tmp_path):
    out = run(tmp_path, make_args(mandatory=["documentation"], speckit=SPEC), None)
    assert [x["dir"] for x in out["result"]["speckit"]["confirmed"]] == ["specs/002-b"]


def test_repo_without_spec_kit(tmp_path):
    out = run(tmp_path, make_args(mandatory=["documentation"]), with_features(plan(), "specs/001-a"))
    assert out["result"]["speckit"] is None and "not used in this repository" in out["calls"][0]["prompt"]
    assert "Spec Kit" not in out["calls"][1]["prompt"]


def test_required_reading_for_documentation(tmp_path):
    gov = [{"path": "CLAUDE.md", "kind": "project-rules", "status": "M", "base_copy": "/w/base-docs/CLAUDE.md"},
           {"path": "docs/adr/1.md", "kind": "adr", "status": "D", "base_copy": "/w/base-docs/docs/adr/1.md"},
           {"path": "AGENTS.md", "kind": "project-rules", "status": "A", "base_copy": None}]
    out = run(tmp_path, make_args(mandatory=["documentation", "correctness"], speckit=SPEC, governing=gov),
              with_features(plan(), "specs/002-b"), judges={"judge": judged("documentation")})
    want = ["/w/speckit_ref", "/w/head/.specify/memory/constitution.md", "/w/head/specs/002-b/spec.md",
            "/w/base-docs/CLAUDE.md", "/w/head/CLAUDE.md", "/w/base-docs/docs/adr/1.md", "/w/head/AGENTS.md"]
    assert out["result"]["required_reading"] == {"documentation": want}
    prompts = {x["label"]: x["prompt"] for x in out["calls"]}
    assert "\n- ".join(want) in prompts["documentation"]
    assert all("Required reading" not in prompts[x] for x in ("correctness", "judge", "documentation-esc"))


def test_package_docs_reach_reviewers_and_judge(tmp_path):
    args = make_args(mandatory=["reliability"])
    args["package_docs"] = {"dir": "/w/packages", "with_docs": [f"P{i} 1.0.0" for i in range(45)], "without": ["Gone 2.0.0"]}
    prompts = {x["label"]: x["prompt"] for x in run(tmp_path, args, plan())["calls"]}
    for who in ("reliability", "judge"):
        assert "package docs: /w/packages/" in prompts[who] and "available for: Gone 2.0.0" in prompts[who]
        assert "P39 1.0.0, … (45 in all" in prompts[who] and "P40" not in prompts[who]
    args["package_docs"] = None
    assert all("package docs" not in x["prompt"] for x in run(tmp_path, args, plan())["calls"])


def test_required_reading_skips_a_missing_spec(tmp_path):
    sk = {**SPEC, "constitution": None, "candidates": [{**SPEC["candidates"][0], "missing": ["spec.md"]}]}
    out = run(tmp_path, make_args(mandatory=["documentation"], speckit=sk), with_features(plan(), "specs/002-b"))
    assert out["result"]["required_reading"] == {"documentation": ["/w/speckit_ref"]}
