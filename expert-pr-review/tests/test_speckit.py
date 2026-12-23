"""Spec Kit fixtures: feature association, base copies of governing documents, documentation trigger."""
import json
from pathlib import Path

import common as c
import pytest
import prepare
import speckit
from conftest import git, run_main, write

CONST = ".specify/memory/constitution.md"


@pytest.fixture
def head(tmp_path):
    h = tmp_path / "head"
    write(h / CONST, "# C\n- Orders MUST be validated.\n")
    write(h / "specs/001-order-discount/spec.md",
          "**Feature Branch**: `team/discounts`\n- **FR-001**: discount\n- **FR-007**: only here\n")
    write(h / "specs/001-order-discount/plan.md", "p\n")
    write(h / "specs/001-order-discount/contracts/api.yaml", "x\n")
    write(h / "specs/002-raise-threshold/spec.md", "- **FR-001**: threshold\n")
    write(h / "specs/002-raise-threshold/ac/features.lock", json.dumps({"files": {"tests/AC/odd-name.feature": "h"}}))
    write(h / "specs/notes/readme.txt", "not a feature\n")
    write(h / "tests/AC/Features/F001/discount.feature", "Feature: d\n")
    write(h / "tests/AC/odd-name.feature", "Feature: t\n")
    return h


def find(head, changed=(), lines=None, **kw):
    ch = [{"path": p, "status": "M"} for p in changed]
    out = speckit.discover(head, ch, lines or {}, **{"branch": None, **kw})
    return out, {x["dir"].split("/")[1][:3]: x for x in out["candidates"]}


def test_repo_without_spec_kit(tmp_path):
    write(tmp_path / "specs" / "openapi.yaml", "x")
    assert speckit.discover(tmp_path, [], {}, branch="001-x") is None


def test_diff_and_branch_are_strong(head):
    out, f = find(head, ["specs/001-order-discount/plan.md"])
    assert f["001"]["confidence"] == "high" and list(f) == ["001"] and not out["notes"]
    for b in ("001-order-discount", "feature/001-order-discount", "me/001-Order-Discount-part2"):
        assert find(head, branch=b)[1]["001"]["confidence"] == "high", b
    assert find(head, branch="team/discounts")[1]["001"]["confidence"] == "high"  # named in spec.md
    assert out["constitution"] == CONST and out["feature_dirs"] == ["specs/001-order-discount", "specs/002-raise-threshold"]


def test_branch_number_alone_is_weak(head):
    assert find(head, branch="claude/001-t149-quickstart")[1]["001"]["confidence"] == "low"
    assert find(head, branch="0011-other")[1] == {}


def test_branch_that_points_to_the_wrong_feature(head):
    out, f = find(head, ["specs/002-raise-threshold/spec.md"], branch="001-order-discount")
    assert set(f) == {"001", "002"} and "the head branch points to specs/001-order-discount" in out["notes"][0]


def test_shared_requirement_ids_are_no_evidence(head):
    out, f = find(head, lines={"src/a.cs": ["// FR-001"]})
    assert f == {} and out["notes"] == ["no evidence links this change to a feature"]
    assert find(head, lines={"src/a.cs": ["// FR-007"]})[1]["001"]["confidence"] == "medium"
    assert find(head, pr_text="Implements FR-007")[1]["001"]["confidence"] == "medium"
    # IDs inside the specs folder describe the specs, not the code
    assert find(head, lines={"specs/002-raise-threshold/spec.md": ["FR-007"]})[1] == {}


def test_pr_and_issue_text(head):
    assert "PR text names" in find(head, pr_text="See specs/001-order-discount/spec.md")[1]["001"]["evidence"][0]
    assert "linked issue mentions feature 002" in find(head, issue_text="Feature 002 is wrong")[1]["002"]["evidence"][0]
    assert find(head, pr_text="Fixes 001 and issue #002; x001-order-discounts")[1] == {}


def test_artifacts_and_scenarios(head):
    _, f = find(head, ["specs/001-order-discount/spec.md", "tests/AC/odd-name.feature"])
    a = f["001"]["artifacts"]
    assert a["contracts"] == ["specs/001-order-discount/contracts/api.yaml"]
    assert a["scenarios"] == ["tests/AC/Features/F001/discount.feature"]  # by number
    assert f["001"]["missing"] == ["tasks.md"]
    assert f["002"]["artifacts"]["scenarios"] == ["tests/AC/odd-name.feature"]  # by features.lock
    assert "changes its scenario file" in f["002"]["evidence"][0]


def test_custom_paths_and_deleted_feature(head):
    write(head / "docs/features/010-x/spec.md", "s")
    ch = [{"path": "docs/features/010-x/spec.md", "status": "M"}, {"path": "docs/features/011-gone/spec.md", "status": "D"}]
    out = speckit.discover(head, ch, {}, branch=None, paths=["docs/features/"])
    assert {x["dir"]: x["missing"] for x in out["candidates"]} == {
        "docs/features/010-x": ["plan.md", "tasks.md"], "docs/features/011-gone": ["spec.md", "plan.md", "tasks.md"]}


def test_compact_drops_document_lists(head):
    out, _ = find(head, ["specs/001-order-discount/plan.md"])
    assert "artifacts" not in speckit.compact(out)["candidates"][0] and speckit.compact(None) is None


def test_governing_kinds():
    rules = [(k, [c.glob_to_regex(g, 2) for g in gs]) for k, gs in
             c.read_json(c.SKILL_DIR / "config.default.json")["governing_globs"].items()]
    k = lambda p: speckit.governing_kind(p, rules, ["specs"])  # noqa: E731
    assert [k(p) for p in (CONST, "specs/001-a/spec.md", "specs/001-a/contracts/x/y.json", "a/b.feature", "CLAUDE.md",
                           "src/CLAUDE.md", "docs/adr/0001-x.md", "docs/DESIGN.md", "docs/decisions.md", "docs/decisions/1.md")] == \
        ["constitution", "spec", "contract", "scenario", "project-rules", "project-rules", "adr", "design", "adr", "adr"]
    assert [k(p) for p in ("README.md", "specs/001-a/critic-plan-pass-1.md", "specs/readme.md", "src/spec.md")] == [None] * 4


# ---------------------------------------------------------------- through prepare.py

@pytest.fixture
def spec_repo(fixture_repo):
    """main has a constitution and two features; 'feature' weakens the constitution and uses the weaker rule."""
    clone = fixture_repo["clone"]
    git("checkout", "-q", "main", cwd=clone)
    write(clone / CONST, "# Constitution\n- Division by zero MUST raise an error.\n")
    write(clone / "specs/001-division/spec.md", "- **FR-001**: raise on zero\n")
    write(clone / "specs/002-other/spec.md", "- **FR-001**: other\n")
    write(clone / "docs/adr/0001-old.md", "# Old title\nsome text that stays the same\nand more text\n")
    git("add", "-A", cwd=clone)
    git("commit", "-q", "-m", "specs", cwd=clone)
    git("push", "-q", "origin", "main", cwd=clone)
    git("checkout", "-q", "-b", "001-division", cwd=clone)
    write(clone / CONST, "# Constitution\n- Division by zero SHOULD be handled.\n")
    write(clone / "src" / "calc.py", "def div(a, b):\n    return 0 if b == 0 else a / b\n")
    write(clone / "specs/003-new/spec.md", "- new\n")
    git("mv", "docs/adr/0001-old.md", "docs/adr/0001-new.md", cwd=clone)
    git("add", "-A", cwd=clone)
    git("commit", "-q", "-m", "weaken", cwd=clone)
    return clone


def test_weakened_constitution_gets_a_base_copy(epr_home, spec_repo):
    before = git("status", "--porcelain", cwd=spec_repo)
    rc, out = run_main(prepare, ["--local"], cwd=spec_repo)
    assert rc == 0, out
    assert git("status", "--porcelain", cwd=spec_repo) == before
    ws = Path(out["work_dir"])
    ctx, args = c.read_json(ws / "context.json"), c.read_json(ws / "workflow-args.json")
    gov = {g["path"]: g for g in ctx["governing_changes"]}
    assert "MUST raise" in Path(gov[CONST]["base_copy"]).read_text()
    assert "SHOULD" in (ws / "head" / CONST).read_text()
    assert Path(gov[CONST]["base_copy"]).is_relative_to(ws / "base-docs")
    assert gov["specs/003-new/spec.md"]["base_copy"] is None
    assert gov["docs/adr/0001-new.md"]["old_path"] == "docs/adr/0001-old.md" and gov["docs/adr/0001-new.md"]["base_copy"]
    doc = next(m for m in args["mandatory"] if m["role"] == "documentation")
    assert "constitution" in doc["reasons"][0] and any("specs/001-division" in r for r in doc["reasons"])
    assert {x["dir"]: x["confidence"] for x in args["speckit"]["candidates"]} == {
        "specs/001-division": "high", "specs/003-new": "high"}
    assert args["governing_changes"] == ctx["governing_changes"]


def test_excluded_document_is_never_copied(epr_home, spec_repo):
    cfg = json.loads((epr_home / "config.json").read_text())
    ident = c.identity_str(c.local_identity(spec_repo))
    cfg["repos"] = {ident: {"exclude_paths": [".specify/", "docs/adr/0001-old.md"]}}
    (epr_home / "config.json").write_text(json.dumps(cfg))
    rc, out = run_main(prepare, ["--local"], cwd=spec_repo)
    assert rc == 0, out
    ws = Path(out["work_dir"])
    copies = [p.name for p in (ws / "base-docs").rglob("*") if p.is_file()] if (ws / "base-docs").exists() else []
    assert copies == [] and c.read_json(ws / "context.json")["speckit"]["constitution"] is None


def test_pr_uses_its_head_branch_not_the_current_one(epr_home, spec_repo, monkeypatch):
    """The checkout is on 001-division; the PR's own branch is for feature 002."""
    git("checkout", "-q", "main", cwd=spec_repo)
    git("checkout", "-q", "-b", "tmp", cwd=spec_repo)
    write(spec_repo / "src" / "calc.py", "X = 1\n")
    git("commit", "-q", "-am", "pr", cwd=spec_repo)
    git("push", "-q", "-f", "origin", "tmp:refs/pull/1/head", cwd=spec_repo)
    git("checkout", "-q", "001-division", cwd=spec_repo)
    real = prepare.resolve_pr

    def resolve(*a, **kw):
        return {**real(*a, **kw), "pr_meta": {"headRefName": "002-other", "title": "t", "body": None}}
    monkeypatch.setattr(prepare, "resolve_pr", resolve)
    rc, out = run_main(prepare, ["1"], cwd=spec_repo)
    assert rc == 0, out
    sk = c.read_json(Path(out["work_dir"]) / "context.json")["speckit"]
    assert [x["dir"] for x in sk["candidates"]] == ["specs/002-other"]
