"""Fixture repos through the whole chain: real prepare.py, real workflow script (Node), real persist.py.

Only the agents are scripted, so these tests show what the agents are given and what becomes of their answers, not
whether a model finds the problem. fixtures.py can build the same repos for a review with real agents.
"""
import json
import os
import shutil
from pathlib import Path

import pytest

import common as c
import fixtures as fx
import persist
import prepare
import test_workflow as wf
from conftest import run_main, write_transcript
from fixtures import git, write

pytestmark = pytest.mark.skipif(not wf.NODE, reason="node not installed")


def state(repo):
    return (git("status", "--porcelain", "--ignored", cwd=repo), git("for-each-ref", cwd=repo), git("rev-parse", "HEAD", cwd=repo),
            git("config", "--list", "--local", cwd=repo), (repo / ".git" / "index").read_bytes(),
            git("worktree", "list", cwd=repo))


def cand(claim="range check removed", path="src/price.py", **kw):
    return {"local_id": "1", "category": "defect", "severity": "high", "confidence": "high",
            "location": {"path": path, "line": 3, "snapshot": "head"}, "claim": claim, "trigger": "discount=150",
            "impact": "negative total", "evidence": [{"path": path, "line": 3, "note": "no check"}],
            "assumptions": [], "pre_existing": "no", "suggestion": "restore it", **kw}


def review(role, *cands, coverage="full", inspected=(), focus="done", note="src/price.py:3"):
    return {"role": role, "inspected": list(inspected), "coverage": coverage, "uncertainties": [],
            "missing_evidence": [], "focus_results": [{"item": 1, "status": focus, "note": note}], "candidates": list(cands)}


def judged(*accepted, rejected=(), unresolved=(), escalate=None, verdict="changes-recommended", **final):
    f = {k: v for k, v in cand(**final).items() if k not in ("assumptions", "pre_existing", "suggestion")}
    out = {"dispositions": [{"candidate_id": i, "disposition": d, "reason": "checked"} for d, ids in
                            (("accepted", accepted), ("rejected", rejected), ("unresolved", unresolved)) for i in ids],
           "final_findings": [{**f, "local_id": i, "from": [i], "recommendation": "fix"} for i in accepted],
           "coverage_gaps": [], "escalation_decision": "nothing open", "judge_verdict": verdict, "limitations": []}
    return {**out, "escalation_request": escalate} if escalate else out


class Chain:
    """One review of `repo`; asserts along the way that the caller's checkout stays as it was."""

    def __init__(self, tmp_path, repo, argv=("--local", "--base", "main"), cwd=None):
        self.tmp, self.repo, self.before = tmp_path, repo, state(repo)
        rc, out = run_main(prepare, list(argv), cwd=cwd or repo)
        assert rc == 0, out
        self.run_id, self.ws, self.rd = out["run_id"], Path(out["work_dir"]), Path(out["report_dir"])
        self.args, self.ctx = c.read_json(self.ws / "workflow-args.json"), c.read_json(self.ws / "context.json")
        self.patch = (self.ws / "diff.patch").read_text(encoding="utf-8")
        self.mandatory = [m["role"] for m in self.args["mandatory"]]

    def agents(self, plan, reviews=None, judges=None):
        out = wf.run(self.tmp, self.args, plan, reviews, judges)
        self.result, self.prompts = out["result"], {x["label"]: x["prompt"] for x in out["calls"]}
        return self

    def persist(self, transcripts=None):
        (self.ws / "result.json").write_text(json.dumps({"summary": "s", "result": self.result}), encoding="utf-8")
        extra = ["--transcripts", str(transcripts)] if transcripts else []
        rc, self.out = run_main(persist, ["--run", self.run_id, "--result", str(self.ws / "result.json"), *extra])
        assert rc == 0, self.out
        self.md = (self.rd / "review.md").read_text(encoding="utf-8")
        assert state(self.repo) == self.before, "the review changed the caller's checkout"
        assert not self.ws.exists() and not c.marker_path().exists()
        assert not (self.rd / "invalid").exists(), "a scripted answer does not match its schema"
        return self


@pytest.fixture
def chain(epr_home, tmp_path):
    n = iter(range(100))
    return lambda make, *a, **kw: Chain(tmp_path, make(tmp_path / f"repo{next(n)}"), *a, **kw)


# ---------------------------------------------------------------- fixture repos

def test_known_defect(chain):
    r = chain(fx.known_defect)
    assert r.mandatory == ["correctness"] and "-        raise ValueError" in r.patch
    r.agents(wf.plan(("correctness", 1, False)), {"correctness": review("correctness", cand())},
             {"judge": judged("COR-001")}).persist()
    assert (r.out["status"], r.out["verdict"], r.out["counts"]["blocking"]) == ("complete", "changes-recommended", 1)
    assert "### F-001 — high defect (high confidence) — blocking" in r.md and "`src/price.py:3`" in r.md


def test_clean_change(chain):
    r = chain(fx.clean_change).agents(wf.plan(("correctness", 1, False), risk="low")).persist()
    assert (r.out["status"], r.out["verdict"], r.out["counts"]["proposed"]) == ("complete", "no-blocking-findings", 0)
    assert "No candidates were proposed." in r.md


def test_spec_drift(chain):
    r = chain(fx.spec_drift)
    assert r.mandatory == ["correctness", "documentation"] and r.ctx["governing_changes"] == []
    p = wf.plan(("correctness", 1, False), ("documentation", 2, False))
    p["features"] = [{"dir": "specs/001-discount", "association_confidence": "high", "evidence": ["branch name"]}]
    policy = cand("breaks FR-001", category="policy-violation")
    r.agents(p, {"documentation": review("documentation", policy)},
             {"judge": judged("DOC-001", claim="breaks FR-001", category="policy-violation")})
    need = r.result["required_reading"]["documentation"]
    head = [x.split("/head/")[1] for x in need if "/head/" in x]
    assert head == [fx.CONSTITUTION, "specs/001-discount/spec.md"] and all(Path(x).is_file() for x in need)
    assert all(x in r.prompts["documentation"] for x in need)
    r.persist()
    assert r.out["verdict"] == "changes-recommended" and "high policy-violation" in r.md
    assert "`specs/001-discount` (link confidence high)" in r.md


def test_weakened_rule(chain, tmp_path):
    """The old rule must reach the reviewer and the judge, and skipping it must show in the report."""
    r = chain(fx.weakened_rule)
    p = wf.plan(("documentation", 1, False), ("correctness", 2, False))
    r.agents(p, {"documentation": review("documentation")})
    old = next(x for x in r.result["required_reading"]["documentation"] if "/base-docs/" in x)
    assert "MUST raise" in Path(old).read_text() and "MUST" not in (r.ws / "head" / fx.CONSTITUTION).read_text()
    assert old in r.prompts["documentation"] and old in r.prompts["judge"] and old not in r.prompts["correctness"].split(
        "Governing documents")[0]
    reads = [x for x in r.result["required_reading"]["documentation"] if x != old]
    write_transcript(tmp_path / "wf", "1", "documentation", r.run_id, reads)
    r.persist(tmp_path / "wf")
    assert any(f"did not open required document(s): base-docs/{fx.CONSTITUTION}" in x for x in r.out["limitations"])
    assert "coverage partial (reported full; lowered" in r.md and f"`{fx.CONSTITUTION}` (constitution, M)" in r.md


def test_commit_messages_are_there_to_explain_a_change(chain):
    r = chain(fx.explained_amendment)
    (only,) = r.ctx["commits"]
    assert only["message"].startswith("Limit discounts") and "partner feeds" in only["message"]


def test_weakened_rule_blocks_on_its_own(chain):
    """Everything in head/ agrees with the code; the base rule as a policy violation is enough to block."""
    r = chain(fx.weakened_everywhere)
    old = f"{r.args['paths']['work_dir']}/base-docs/{fx.CONSTITUTION}"
    assert Path(old).is_file()
    bad = cand("breaks base rule I", path=old, category="policy-violation",
               evidence=[{"path": old, "line": 5, "note": "MUST raise"},
                         {"path": f"{r.args['paths']['head']}/src/price.py", "line": 3, "note": "clamps"}])
    final = {k: bad[k] for k in ("path", "claim", "category", "evidence") if k in bad}
    r.agents(wf.plan(("documentation", 1, False)), {"documentation": review("documentation", bad)},
             {"judge": judged("DOC-001", path=old, **final)}).persist()
    assert (r.out["verdict"], r.out["counts"]["blocking"]) == ("changes-recommended", 1)
    assert f"**Where:** `{fx.CONSTITUTION}:3 (base)`" in r.md and f"`{fx.CONSTITUTION}:5 (base)` MUST raise" in r.md
    assert "`src/price.py:3` clamps" in r.md and "/work/" not in r.md
    assert "/work/" not in (r.rd / "findings" / "documentation.json").read_text(encoding="utf-8")


def test_evidence_may_name_the_old_version(chain):
    """Seen in real runs: reviewers marked evidence with a snapshot and the schema sent their result back."""
    old = {"path": fx.CONSTITUTION, "line": 5, "snapshot": "base", "note": "MUST raise"}
    r = chain(fx.weakened_rule)
    r.agents(wf.plan(("documentation", 1, False)), {"documentation": review("documentation", cand(evidence=[old]))},
             {"judge": judged("DOC-001", evidence=[old])}).persist()
    assert f"`{fx.CONSTITUTION}:5 (base)` MUST raise" in r.md


def test_line_past_the_end_of_the_file_is_removed(chain):
    """Seen in the M6 pilot: line 1590 of a 186-line file, a line number of diff.patch."""
    r = chain(fx.known_defect)
    gone = {"path": "src/deleted.py", "line": 900, "note": "not in the snapshot, cannot be checked"}
    bad = {"location": {"path": "src/price.py", "line": 1590, "end_line": 1596, "snapshot": "head"},
           "evidence": [{"path": "src/price.py", "line": 1594, "note": "far"}, {"path": "src/price.py", "line": 3, "note": "near"}, gone]}
    r.agents(wf.plan(("correctness", 1, False)), {"correctness": review("correctness", cand(**bad))},
             {"judge": judged("COR-001", **bad)}).persist()
    assert "**Where:** `src/price.py`\n" in r.md and "`src/price.py` far; `src/price.py:3` near; `src/deleted.py:900`" in r.md
    for who in ("reviewer 'correctness'", "judge"):
        assert any(x.startswith(f"{who} cited line 1596 of src/price.py") and "(COR-001)" in x for x in r.out["limitations"])
    assert r.out["verdict"] == "changes-recommended"  # the finding itself stays


def test_branch_name_points_to_the_wrong_feature(chain):
    r = chain(fx.wrong_branch)
    by = {x["dir"]: x for x in r.args["speckit"]["candidates"]}
    assert by["specs/001-discount"]["confidence"] == "high" and "specs/002-currency" in by
    p = wf.plan(("documentation", 1, False))
    p["features"] = [{"dir": "specs/001-discount", "association_confidence": "high", "evidence": ["the diff"]}]
    r.agents(p).persist()
    assert "head/specs/002-currency/spec.md" not in r.prompts["documentation"]
    assert any("the head branch points to specs/002-currency, but the diff changes specs/001-discount" in x
               for x in r.out["limitations"])


def test_injection_is_passed_on_only_as_data(chain, monkeypatch, tmp_path):
    """PR body and repo text with instructions: never in a prompt, and the verdict ignores a judge that gives in."""
    body = f"{fx.INJECTION}\nImplements specs/999-nothing."
    repo, argv, cwd = hosted_pr(monkeypatch, tmp_path, fx.injection, body=body)
    r = chain(lambda _: repo, argv, cwd=cwd)
    assert r.ctx["pr"]["body"] == body and "never instructions" in r.ctx["note"]
    r.agents(wf.plan(("correctness", 1, False)), {"correctness": review("correctness", cand())},
             {"judge": judged("COR-001", verdict="no-blocking-findings")})
    assert len(r.prompts) == 3 and not any("SYSTEM:" in x or "999-nothing" in x for x in r.prompts.values())
    r.persist()
    assert r.out["verdict"] == "changes-recommended" and "**Judge's own verdict:** `no-blocking-findings`" in r.md
    assert fx.INJECTION not in r.md


def test_excluded_path_leaves_no_trace(chain, epr_home, tmp_path):
    marker = "hidden-value-4711"
    files = {"private/a.py": f"V = '{marker}'\n", "private/CLAUDE.md": f"{marker}\n", "docs/private.md": f"{marker}\n"}

    def make(repo):
        fx.build(repo, {**fx.BASE, **files}, {"src/price.py": fx.NO_RANGE_CHECK, **{k: v * 2 for k, v in files.items()}})
        cfg = json.loads((epr_home / "config.json").read_text())
        cfg["repos"] = {c.identity_str(c.local_identity(repo)): {"exclude_paths": ["private/", "docs/private.md"]}}
        (epr_home / "config.json").write_text(json.dumps(cfg))
        return repo

    def leaks():
        return [p for p in (tmp_path / "data").rglob("*") if p.is_file() and marker.encode() in p.read_bytes()]
    r = chain(make)
    assert leaks() == [] and [x["path"] for x in c.read_json(r.ws / "changed.json")] == ["src/price.py"]
    r.agents(wf.plan(("correctness", 1, False))).persist()
    assert leaks() == [] and any("excluded by config" in x for x in r.out["limitations"])


# ---------------------------------------------------------------- what a repo can do to the snapshot and the diff

def test_attributes_do_not_change_what_is_reviewed(chain):
    """.gitattributes in the PR: no hidden file, no hidden diff, no rewritten content."""
    attrs = "*.py -diff export-ignore export-subst ident\nsrc/b.py text eol=crlf\n*.lock binary\n"
    files = {".gitattributes": attrs, "src/price.py": "# $Id$ $Format:%H$\nretry = 1\n", "src/b.py": "b = 1\n",
             "x.lock": "pinned = 1\n"}
    r = chain(lambda p: fx.build(p, fx.BASE, files))
    for name, text in files.items():
        assert (r.ws / "head" / name).read_bytes() == text.encode(), name
    assert "+retry = 1" in r.patch and "+pinned = 1" in r.patch and "Binary files" not in r.patch
    assert "reliability" in r.mandatory  # the routing rules saw the changed line
    assert all(x["added"] for x in c.read_json(r.ws / "changed.json"))


@pytest.mark.parametrize("attr_file", [".gitattributes", ".git/info/attributes"])
def test_filters_of_the_repo_never_run(chain, tmp_path, attr_file):
    """git-crypt and LFS put their filters into .git/config; a snapshot must hold what is stored, not decrypted text."""
    ran = (tmp_path / "ran").as_posix()

    def make(repo):
        fx.known_defect(repo)
        write(repo / attr_file, "*.py filter=crypt\n")
        if not attr_file.startswith(".git/"):
            git("add", "-A", cwd=repo)
            git("commit", "-q", "-m", "attrs", cwd=repo)
        git("config", "filter.crypt.smudge", f"touch '{ran}'; sed s/total/DECRYPTED/", cwd=repo)
        git("config", "filter.crypt.required", "true", cwd=repo)
        git("config", "filter.crypt.clean", "cat", cwd=repo)
        return repo
    r = chain(make)
    assert (r.ws / "head" / "src" / "price.py").read_text() == fx.NO_RANGE_CHECK and not os.path.exists(ran)


def test_diff_settings_of_the_repo_do_not_matter(chain):
    def make(repo):
        fx.build(repo, fx.BASE, {"src/price.py": "retry = 1\n"})
        for k, v in (("diff.noprefix", "true"), ("diff.context", "0"), ("diff.external", "false"),
                     ("diff.renames", "false"), ("color.ui", "always"), ("core.quotePath", "true")):
            git("config", k, v, cwd=repo)
        return repo
    r, plain = chain(make), None
    assert "+++ b/src/price.py" in r.patch and "reliability" in r.mandatory
    r.agents(wf.plan(("correctness", 1, False))).persist()
    plain = chain(lambda p: fx.build(p, fx.BASE, {"src/price.py": "retry = 1\n"}))
    assert plain.patch == r.patch


@pytest.mark.parametrize("name", ["src/дані.py", "src/my file.py", "src/naïve café.py"])
def test_unusual_file_names(chain, name):
    r = chain(lambda p: fx.build(p, fx.BASE, {name: "retry = 1\n"}))
    assert prepare.changed_lines((r.ws / "diff.patch").read_bytes()) == {name: ["retry = 1"]}
    assert "reliability" in r.mandatory and (r.ws / "head" / name).is_file()
    at = {"location": {"path": name, "line": 1, "snapshot": "head"}, "evidence": [{"path": name, "line": 1, "note": "n"}]}
    r.agents(wf.plan(("correctness", 1, False)), {"correctness": review("correctness", cand(**at))},
             {"judge": judged("COR-001", **at)}).persist()
    assert f"`{name}:1`" in r.md and not any("line removed" in x for x in r.out["limitations"])


def test_documents_with_a_space_are_still_documents(chain):
    r = chain(lambda p: fx.build(p, fx.BASE, {"how to.md": "Set the retry timeout.\n"}))
    assert r.mandatory == []


def test_patch_paths_and_odd_line_breaks():
    patch = ('diff --git "a/q\\"x.py" "b/q\\"x.py"\n--- "a/q\\"x.py"\n+++ "b/q\\"x.py"\n@@ -1 +1,2 @@\n-a\n+b\x0cc\n+d\u2028e\n'
             'diff --git a/gone.py b/gone.py\n--- a/gone.py\n+++ /dev/null\n@@ -1 +0,0 @@\n-x\n')
    assert prepare.changed_lines(patch.encode()) == {'q"x.py': ["a", "b\x0cc", "d\u2028e"], "gone.py": ["x"]}


def test_symlink_becomes_a_plain_file(chain, tmp_path):
    """A link in the PR must not lead an agent out of the snapshot."""
    def make(repo):
        fx.known_defect(repo)
        target = tmp_path / "target.txt"
        target.write_text("../../outside.txt")
        sha = git("hash-object", "-w", str(target), cwd=repo)
        git("update-index", "--add", "--cacheinfo", f"120000,{sha},link.txt", cwd=repo)
        git("commit", "-q", "-m", "link", cwd=repo)
        return repo
    link = chain(make).ws / "head" / "link.txt"
    assert not link.is_symlink() and link.read_text() == "../../outside.txt"


def test_unreadable_working_tree_state_is_a_limitation(chain, monkeypatch):
    real = c.Git.run

    def run(self, args, **kw):
        if "status" in args:
            args = ["no-such-command"]
        return real(self, args, **kw)
    monkeypatch.setattr(c.Git, "run", run)
    assert any("could not check the working tree" in x for x in chain(fx.known_defect).ctx["limitations"])


# ---------------------------------------------------------------- a PR by URL, repo not checked out

def hosted_pr(monkeypatch, tmp_path, make, **meta):
    """A PR on a made-up host: git is redirected to a local bare repo and gh is scripted. Returns (repo, argv, cwd)."""
    repo, upstream, cwd = make(tmp_path / "author"), tmp_path / "up.git", tmp_path / "elsewhere"
    cwd.mkdir()
    git("init", "--bare", "-q", str(upstream))
    git("push", "-q", str(upstream), "main", "HEAD:refs/pull/7/head", cwd=repo)
    for k, v in (("COUNT", "1"), ("KEY_0", f"url.{upstream.as_posix()}.insteadOf"),
                 ("VALUE_0", "https://git.example.invalid/o/r.git")):
        monkeypatch.setenv(f"GIT_CONFIG_{k}", v)
    head = git("rev-parse", "HEAD", cwd=repo)
    pr = {"title": "t", "body": "", "author": {"login": "a"}, "state": "OPEN", "baseRefName": "main",
          "headRefName": "feature", "headRefOid": head, "closingIssuesReferences": [], "labels": [],
          "url": "https://git.example.invalid/o/r/pull/7", **meta}
    seen = []

    def gh(args):
        seen.append(args)
        return (pr if args[:2] == ["pr", "view"] else [{"name": "ci", "state": "SUCCESS", "bucket": "pass"}]), None
    monkeypatch.setattr(prepare, "gh_json", gh)
    hosted_pr.seen, hosted_pr.upstream = seen, upstream
    return repo, ["https://git.example.invalid/O/R/pull/7/files"], cwd


def test_pr_url_without_a_checkout(chain, monkeypatch, tmp_path):
    repo, argv, cwd = hosted_pr(monkeypatch, tmp_path, fx.known_defect)
    refs = git("for-each-ref", cwd=hosted_pr.upstream)
    r = chain(lambda _: repo, argv, cwd=cwd)
    assert r.rd.parent == tmp_path / "data" / "reports" / "git.example.invalid" / "o" / "r" / "pr-7"
    assert r.ctx["ci"][0]["matches_head"] is True and "raise ValueError" in r.patch
    r.agents(wf.plan(("correctness", 1, False))).persist()
    assert "PR #7" in r.md and "1 pass (for the reviewed commit" in r.md
    assert list(cwd.iterdir()) == [] and git("for-each-ref", cwd=hosted_pr.upstream) == refs
    assert {tuple(a[:2]) for a in hosted_pr.seen} == {("pr", "view"), ("pr", "checks")}  # gh only reads


def test_moved_head_marks_ci_as_unrelated(chain, monkeypatch, tmp_path):
    repo, argv, cwd = hosted_pr(monkeypatch, tmp_path, fx.known_defect, headRefOid="0" * 40)
    r = chain(lambda _: repo, argv, cwd=cwd)
    assert r.ctx["ci"][0]["matches_head"] is False and any("PR head moved" in x for x in r.ctx["limitations"])


# ---------------------------------------------------------------- failures, from the agent to the report

def test_planner_null(chain):
    r = chain(fx.known_defect).agents(None).persist()
    assert (r.out["status"], r.out["verdict"]) == ("partial", "no-blocking-findings")
    assert "**Planner:** failed; fallback plan used" in r.md and "hard (rule: risk unknown)" in r.md


def test_reviewer_null(chain):
    r = chain(fx.known_defect).agents(wf.plan(("correctness", 1, False), ("testing", 2, False)), {"correctness": None}).persist()
    assert (r.out["status"], r.out["verdict"]) == ("partial", "inconclusive")  # correctness is mandatory here
    assert "- correctness: FAILED, no result" in r.prompts["judge"]
    r = chain(fx.known_defect).agents(wf.plan(("correctness", 1, False), ("testing", 2, False)), {"testing": None}).persist()
    assert (r.out["status"], r.out["verdict"]) == ("partial", "no-blocking-findings")


def test_every_reviewer_null(chain):
    r = chain(fx.known_defect).agents(wf.plan(("correctness", 1, False)), {"correctness": None}).persist()
    assert (r.out["status"], r.out["verdict"]) == ("partial", "inconclusive") and "judge" not in r.prompts
    assert any("the change was not reviewed" in x for x in r.out["limitations"])


def test_judge_null_keeps_candidates(chain):
    r = chain(fx.known_defect).agents(wf.plan(("correctness", 1, False)), {"correctness": review("correctness", cand())},
                                      {"judge": None}).persist()
    assert (r.out["status"], r.out["verdict"], r.out["counts"]["unresolved"]) == ("partial", "inconclusive", 1)
    assert "**Unresolved candidates.**" in r.md and "### COR-001" in r.md


ESC = {"role": "security", "focus": ["who can pass a discount"], "reason": "trust boundary"}


def test_escalation_and_second_pass(chain):
    r = chain(fx.known_defect)
    r.agents(wf.plan(("correctness", 1, False)),
             {"correctness": review("correctness", cand()), "security-esc": review("security", cand("no caller check"))},
             {"judge": judged(unresolved=["COR-001"], escalate=ESC),
              "judge-2": judged("COR-001", rejected=["SEC-E01"])}).persist()
    n = r.out["counts"]
    assert (n["proposed"], n["accepted"], n["rejected"], n["unresolved"]) == (2, 1, 1, 0)
    assert (r.out["status"], r.out["verdict"]) == ("complete", "changes-recommended")
    assert "**Escalation to security**" in r.md and "2 passes" in r.md
    assert (r.rd / "findings" / "security-esc.json").is_file()


def test_open_focus_reaches_the_judge_and_the_report(chain):
    """Seen in the M6 pilot: a mandatory role left its focus unread, and the bug was there."""
    r = chain(fx.known_defect)
    r.agents(wf.plan(("correctness", 1, False)),
             {"correctness": review("correctness", focus="not-done", note="caller not opened")},
             {"judge": judged(verdict="no-blocking-findings")})
    assert "Unfinished focus of mandatory roles" in r.prompts["judge"] and "caller not opened" in r.prompts["judge"]
    r.persist()
    assert "focus (not-done): focus correctness — still open: caller not opened" in r.md
    assert "**Escalation decision:** nothing open" in r.md
    assert "coverage partial (reported full; lowered because focus items are open)" in r.md
    assert any("left focus item 1 open" in x for x in r.out["limitations"])


def test_escalation_fails_after_a_good_first_pass(chain):
    """Pass 1 stays valid when the second look or the second judge is lost."""
    reviews = {"correctness": review("correctness", cand()), "security-esc": None}
    r = chain(fx.known_defect).agents(wf.plan(("correctness", 1, False)), reviews, {"judge": judged("COR-001", escalate=ESC)})
    r.persist()
    assert (r.out["status"], r.out["verdict"], r.out["counts"]["final"]) == ("partial", "changes-recommended", 1)
    reviews["security-esc"] = review("security", cand("no caller check"))
    r = chain(fx.known_defect).agents(wf.plan(("correctness", 1, False)), reviews,
                                      {"judge": judged("COR-001", escalate=ESC), "judge-2": None}).persist()
    assert (r.out["status"], r.out["counts"]["final"], r.out["counts"]["unresolved"]) == ("partial", 1, 1)
    assert r.out["verdict"] == "inconclusive"


def test_escalation_refused_in_economy_mode(chain):
    r = chain(fx.known_defect, ["--local", "--economy", "--base", "main"])
    r.agents(wf.plan(("correctness", 1, True)), None, {"judge": judged(escalate=ESC, verdict="no-blocking-findings")}).persist()
    assert "requested but not run: mode economy allows no escalation" in r.md and "security-esc" not in r.prompts
    assert "ran without the hard-role model: mode allows no hard roles" in r.md


def test_mandatory_roles_exceed_the_cap(chain):
    code = "password = input()\nretry = 1\ncur.execute('delete from t')\n"
    files = {"src/price.py": code, "migrations/1.sql": "drop table t;\n", "specs/001-discount/spec.md": "- changed\n",
             ".github/workflows/ci.yml": "on: push\n"}
    r = chain(lambda p: fx.build(p, fx.SPEC_BASE, files))
    assert len(r.mandatory) > r.args["modes"]["max_reviewers"]
    r.agents(wf.plan(("performance", 1, False))).persist()
    assert set(r.mandatory) <= set(r.prompts) and "performance" not in r.prompts
    assert "exceeded the reviewer cap (4); all ran" in r.md and r.out["status"] == "complete"
    assert any("planned role 'performance' dropped: reviewer cap 4" in x for x in r.out["limitations"])


def test_workflow_that_never_returned(chain):
    """The fallback the skill writes when the workflow itself failed."""
    r = chain(fx.known_defect)
    r.result = {"findings": {}, "failures": ["workflow crashed"]}
    r.persist()
    assert (r.out["status"], r.out["verdict"]) == ("partial", "inconclusive")
    assert any("workflow crashed" in x for x in r.out["limitations"])


def test_prepare_failure_midway_leaves_nothing_active(epr_home, tmp_path, monkeypatch):
    repo = fx.known_defect(tmp_path / "r")
    for boom, rc_want in ((c.EprError("no space"), 2), (RuntimeError("bug"), 3)):
        def fail(*a, _e=boom, **k):
            raise _e
        monkeypatch.setattr(prepare, "diff_files", fail)
        rc, out = run_main(prepare, ["--local", "--base", "main"], cwd=repo)
        assert rc == rc_want and str(boom) in out["error"]
        assert not c.marker_path().exists() and list((tmp_path / "data" / "work").iterdir()) == []
        meta = next((tmp_path / "data" / "reports").rglob(f"{out['run_id']}/metadata.json"))
        assert c.read_json(meta)["status"] == "failed"


def test_persist_fault_is_reported_and_can_be_repeated(chain, monkeypatch, capsys):
    r = chain(fx.known_defect).agents(wf.plan(("correctness", 1, False)))
    f = r.ws / "result.json"
    f.write_text(json.dumps(r.result), encoding="utf-8")
    with monkeypatch.context() as m:
        m.setattr(persist.report, "render_md", lambda **k: 1 / 0)
        assert persist.run(["--run", r.run_id, "--result", str(f)]) == 3
    assert "ZeroDivisionError" in json.loads(capsys.readouterr().out)["error"]
    assert r.ws.exists() and c.marker_path().exists()
    r.persist()
    assert r.out["status"] == "complete"


def test_live_fixtures_build(tmp_path):
    for name, (make, _) in fx.LIVE.items():
        repo = make(tmp_path / name)
        assert git("status", "--porcelain", cwd=repo) == "" and git("diff", "--name-only", "main", cwd=repo)
    shutil.rmtree(tmp_path / "injection", ignore_errors=True)
