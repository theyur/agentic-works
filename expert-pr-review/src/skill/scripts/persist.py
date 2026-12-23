# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Validate the workflow result, write run artifacts, render review.md, compute the verdict, clean up.

Prints one JSON line {status, verdict, report, counts, limitations} or {error}.
"""
from __future__ import annotations

import argparse
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import adjudicate as adj  # noqa: E402
import common as c  # noqa: E402
import report  # noqa: E402
import stats as st  # noqa: E402


def repo_paths(items: list[dict], work_dir: str) -> None:
    """Agents sometimes cite the snapshot or the base copy by its full path, which is gone after the run."""
    def split(path: str) -> tuple[str, bool]:
        p = path.replace("\\", "/")
        if p.lower().startswith(work_dir.lower() + "/"):
            p = p[len(work_dir) + 1:]
            for part in ("head/", "base-docs/"):
                if p.startswith(part):
                    return p[len(part):], part == "base-docs/"
            return p, False
        return (p.removeprefix("base-docs/"), True) if p.startswith("base-docs/") else (path, False)
    for x in items:
        x["location"]["path"], base = split(x["location"]["path"])
        if base:
            x["location"]["snapshot"] = "base"
        for e in x["evidence"]:
            e["path"], base = split(e["path"])
            if base:
                e["snapshot"] = "base"


def drop_impossible_lines(items: list[dict], work_dir: str, who: str) -> list[str]:
    """Agents sometimes cite a line number of diff.patch. A line past the end of its file is removed and reported.

    A file that is not in the snapshot (deleted, excluded) cannot be checked and stays as it is.
    """
    notes = []
    for x in items:
        ids = ", ".join(x.get("from") or [x.get("id") or x["local_id"]])
        seen = set()
        for loc in [x["location"], *x["evidence"]]:
            last = max(loc.get("line") or 0, loc.get("end_line") or 0)
            if not last:
                continue
            root = Path(work_dir) / ("base-docs" if loc.get("snapshot") == "base" else "head")
            try:
                f = c.ensure_inside(root, root / loc["path"])
                if not f.is_file():
                    continue
                count = len(f.read_bytes().splitlines())
            except (c.EprError, OSError, ValueError):
                continue
            if last <= count:
                continue
            if (loc.get("line") or 0) > count:
                loc.pop("line")
            loc.pop("end_line", None)
            if (loc["path"], last) not in seen:
                seen.add((loc["path"], last))
                notes.append(f"{who} cited line {last} of {loc['path']}, which has {count} lines ({ids}); line removed")
    return notes


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", required=True)
    ap.add_argument("--result", required=True)
    ap.add_argument("--transcripts")
    a = ap.parse_args(argv)
    try:
        cfg = c.load_config()
        root = c.data_root(cfg)
        ws = c.ensure_inside(root, root / "work" / c.safe_segment(a.run))
        if not (ws / "run.json").is_file():
            raise c.EprError(f"no workspace for run {a.run}")
        run = c.read_json(ws / "run.json")
        report_dir = c.ensure_inside(root, Path(run["report_dir"]))
        meta = c.read_json(report_dir / "metadata.json")
        if meta.get("status") != "running":
            raise c.EprError(f"run {a.run} is not running (status {meta.get('status')})")
        result = c.read_json(Path(a.result))
        if isinstance(result, dict) and "findings" not in result and isinstance(result.get("result"), dict):
            result = result["result"]  # the Workflow tool's own output file wraps the returned object
        if not isinstance(result, dict) or not isinstance(result.get("findings"), dict):
            raise c.EprError("the result file does not hold a workflow result (no 'findings' object)")
        if result.get("run_id", a.run) != a.run:
            raise c.EprError(f"the result file belongs to run {result['run_id']}, not {a.run}")
        context = c.read_json(ws / "context.json")
    except (c.EprError, OSError, ValueError) as e:
        c.emit({"error": str(e)})
        return 2

    schema = c.load_schema("findings")
    limitations = list(meta.get("limitations", []))
    partial = False
    routing = result.get("routing") or {}
    plan = result.get("plan")
    if plan is not None:
        perrs = c.validate(plan, c.load_schema("plan"))
        if perrs:
            c.write_json(c.ensure_inside(root, report_dir / "invalid" / "plan.json"), plan)
            limitations.append(f"planner result failed validation ({perrs[0]}); stored under invalid/")
            plan = None
            partial = True
    if routing.get("planner_failed"):
        partial = True
        limitations.append("planner failed; fallback plan used")
    for u in routing.get("unavailable") or []:
        limitations.append(f"mandatory role '{u['role']}' not run: {u['reason']}")
    for d in routing.get("dropped") or []:
        if d.get("reason", "").startswith("reviewer cap"):
            limitations.append(f"planned role '{d['role']}' dropped: {d['reason']}")
    for q in (plan or {}).get("uncertainties") or []:
        limitations.append(f"planner: {q}")
    speckit = result.get("speckit")
    for x in (speckit or {}).get("rejected") or []:
        limitations.append(f"planner named feature '{x['dir']}': {x['reason']}; ignored")
    if speckit and not speckit["confirmed"]:
        limitations.append("no Spec Kit feature was confirmed, so the change was not checked against a feature spec")
    for x in (speckit or {}).get("notes") or []:
        limitations.append(f"Spec Kit: {x}")
    focus = result.get("focus") or {}
    mandatory = {s["role"] for s in routing.get("selected") or [] if s.get("mandatory")}
    findings: dict[str, dict | None] = {}
    for role, r in (result.get("findings") or {}).items():
        role_s = c.safe_segment(role)
        if r is None:
            findings[role_s] = None
            partial = True
            limitations.append(f"reviewer '{role}' returned no result")
            continue
        check = {**r, "candidates": [{k: v for k, v in x.items() if k != "id"} for x in r.get("candidates", [])]}
        errs = c.validate(check, schema)
        if errs:
            c.write_json(c.ensure_inside(root, report_dir / "invalid" / f"{role_s}.json"), r)
            findings[role_s] = None
            partial = True
            limitations.append(f"reviewer '{role}' result failed validation ({errs[0]}); stored under invalid/")
            continue
        repo_paths(r["candidates"], run["work_dir"])
        limitations += drop_impossible_lines(r["candidates"], run["work_dir"], f"reviewer '{role}'")
        unfinished = [x for x in focus.get(role) or [] if x["status"] != "done"]
        if unfinished and r["coverage"] == "full":
            r["coverage"], r["coverage_note"] = "partial", "reported full; lowered because focus items are open"
        if role in mandatory or role.endswith("-esc"):
            limitations += [f"reviewer '{role}' left focus item {x['item']} open ({x['status']}): {x['focus']}" for x in unfinished]
        findings[role_s] = r
        c.write_json(c.ensure_inside(root, report_dir / "findings" / f"{role_s}.json"), r)
        if r["coverage"] != "full":
            limitations.append(f"reviewer '{role}' coverage: {r['coverage']}")
    for f in result.get("failures") or []:
        limitations.append(f"workflow: {f}")
    if not findings and (routing.get("selected") or routing == {}):
        partial = True
        limitations.append("no reviewer results")
    mandatory_failed = bool(routing.get("unavailable")) or any(
        s.get("mandatory") and (findings.get(s["role"]) is None or findings[s["role"]]["coverage"] == "truncated")
        for s in routing.get("selected") or [])

    # ---- adjudication
    adjs: list[dict | None] = []
    judge_invalid = False
    for name in ("adjudication", "adjudication2"):
        v = result.get(name)
        errs = c.validate(v, c.load_schema("adjudication")) if v is not None else []
        if errs:
            c.write_json(c.ensure_inside(root, report_dir / "invalid" / f"{name}.json"), v)
            limitations.append(f"judge result failed validation ({errs[0]}); stored under invalid/")
            judge_invalid, v = True, None
        elif v:
            repo_paths(v["final_findings"], run["work_dir"])
            limitations += drop_impossible_lines(v["final_findings"], run["work_dir"], "judge")
        adjs.append(v)
    adj1, adj2 = adjs
    if not any(findings.values()):
        judge_status = "skipped"
        limitations.append("no reviewer returned a result; the change was not reviewed")
    elif adj1 is None or judge_invalid or result.get("judge_status") != "ok":
        judge_status, partial = "failed", True
        limitations.append("the judge failed, so some or all candidates are unverified")
    else:
        judge_status = "ok"

    candidates: dict[str, dict] = {}
    owner: dict[str, str] = {}
    for role, r in findings.items():
        for x in r["candidates"] if r else []:
            cid = x.get("id") or f"{role}-{x['local_id']}"
            candidates[cid] = {**x, "id": cid}
            owner[cid] = role
    rec = adj.reconcile(candidates, adj1, adj2)
    limitations += rec["notes"]
    for v in (adj1, adj2):
        limitations += [f"judge: {x}" for x in (v or {}).get("limitations", [])]
    escalation = result.get("escalation")
    if escalation and not escalation["allowed"]:
        limitations.append(f"escalation to '{escalation['requested']['role']}' was requested but not run: "
                           f"{escalation['reason']}")
    last = adj2 or adj1 or {}
    judge = {"status": judge_status, "second_pass": adj2 is not None, "verdict": last.get("judge_verdict"),
             "coverage_gaps": last.get("coverage_gaps", []), "escalation": escalation,
             "escalation_decision": (adj1 or {}).get("escalation_decision")}

    # ---- statistics and verdict
    agents, problem = st.collect(Path(a.transcripts) if a.transcripts else None, a.run, result.get("calls") or [])
    if problem:
        limitations.append(f"statistics incomplete: {problem}")
    unverified: dict[str, list[str] | None] = {}
    for role, r in findings.items():
        if r:
            unverified[role] = st.inspected_unverified(r["inspected"], agents, role, f"{run['work_dir']}/head")
            if unverified[role]:
                limitations.append(f"reviewer '{role}' listed file(s) as opened that it did not open: "
                                   f"{', '.join(unverified[role])}")
    required_unread: dict[str, list[str]] = {}
    for role, req in (result.get("required_reading") or {}).items():
        missed = st.unread(req, agents, role)
        if not missed or not findings.get(role):
            continue
        required_unread[role] = [p.removeprefix(f"{run['work_dir']}/") for p in missed]
        limitations.append(f"reviewer '{role}' did not open required document(s): {', '.join(required_unread[role])}")
        if findings[role]["coverage"] == "full":
            findings[role]["coverage"] = "partial"
            findings[role]["coverage_note"] = "reported full; lowered because required documents were not opened"
            c.write_json(c.ensure_inside(root, report_dir / "findings" / f"{role}.json"), findings[role])
    for x in agents or []:
        x["outside_reads"] = st.outside_reads(x, [run["work_dir"], c.posix(c.SKILL_DIR)])
        leaked = [f"{o['tool']} {o['path']}" for o in x["outside_reads"] if not o["blocked"]]
        if leaked:
            limitations.append(f"agent '{x['label']}' read outside the review snapshot: {', '.join(leaked)}; "
                               f"its conclusions may rest on that")
        del x["read_paths"], x["file_calls"]
        if x["label"] in required_unread:
            x["required_unread"] = required_unread[x["label"]]
        if x["label"] in unverified:
            x["inspected_unverified"] = unverified[x["label"]]
    finals = rec["final_findings"]
    unresolved = [i for i, d in rec["dispositions"].items() if d["disposition"] == "unresolved"]
    blocking = sum(f["blocking"] for f in finals)
    unresolved_blocking = sum(adj.is_blocking(candidates[i]) for i in unresolved)
    if unresolved_blocking:
        limitations.append(f"{unresolved_blocking} unresolved candidate(s) would be blocking if confirmed")
    verdict = adj.compute_verdict(snapshot_ok=True, judge_ok=judge_status == "ok", mandatory_failed=mandatory_failed,
                                  blocking=blocking, unresolved_blocking=unresolved_blocking)

    started = datetime.fromisoformat(meta["started_utc"].replace("Z", "+00:00"))
    finished = c.utc_now()
    stats = {
        "run_id": a.run, "elapsed_seconds": int((finished - started).total_seconds()),
        "counts": {"proposed": len(candidates),
                   **{k: sum(d["disposition"] == k for d in rec["dispositions"].values()) for k in adj.DISPOSITIONS},
                   "final": len(finals), "blocking": blocking},
        "roles": adj.role_stats(candidates, owner, rec),
        "agents": agents, "agents_problem": problem, "totals": st.totals(agents),
        "parent_tokens": None, "cost": None, "transcripts_dir": a.transcripts,
    }
    status = "partial" if partial else "complete"

    c.write_json(report_dir / "review-plan.json", plan)
    governing = context.get("governing_changes") or []
    c.write_json(report_dir / "routing.json", {
        **routing, "speckit": speckit,
        "governing_changes": [{k: v for k, v in g.items() if k != "base_copy"} for g in governing]})
    c.write_json(report_dir / "adjudication.json", {
        "judge_status": judge_status, "judge_verdict": judge["verdict"], "verdict": verdict,
        "dispositions": [{"candidate_id": i, **d} for i, d in rec["dispositions"].items()], "final_findings": finals,
        "coverage_gaps": judge["coverage_gaps"], "escalation": escalation,
        "escalation_decision": judge["escalation_decision"], "focus": focus, "consistency_notes": rec["notes"],
        "raw": {"pass1": adj1, "pass2": adj2}})
    c.write_json(report_dir / "statistics.json", stats)
    md = report.render_md(meta=meta, plan=plan, routing=routing, findings=findings, judge=judge, rec=rec,
                          candidates=candidates, verdict=verdict, limitations=limitations, stats=stats,
                          ci=context.get("ci"), speckit=speckit, governing=governing, focus=focus)
    (report_dir / "review.md").write_text(md, encoding="utf-8", newline="\n")
    fb = c.ensure_inside(root, report_dir.parent / "feedback" / f"{a.run}.json")
    if not fb.exists():
        to_assess = [*(f["id"] for f in finals), *unresolved]
        c.write_json(fb, {"run_id": a.run, "findings": {i: "unassessed" for i in to_assess}, "missed": [], "notes": ""})
    c.write_json(report_dir.parent / "latest.json",
                 {"run_id": a.run, "status": status, "verdict": verdict, "head": meta["range"]["head"],
                  "finished_utc": c.iso(finished)})
    meta.update(status=status, verdict=verdict, finished_utc=c.iso(finished), limitations=limitations)
    c.write_json(report_dir / "metadata.json", meta)  # last: marks the run complete/partial

    c.rmtree(ws)
    mp = c.marker_path()
    if mp.is_file() and c.read_json(mp).get("run_id") == a.run:
        mp.unlink()
    c.emit({"status": status, "verdict": verdict, "report": c.posix(report_dir / "review.md"),
            "counts": stats["counts"], "limitations": limitations})
    return 0


def run(argv: list[str]) -> int:
    """main(), but an unexpected fault is still one JSON line. Workspace and marker stay, so it can be run again."""
    try:
        return main(argv)
    except Exception as e:
        c.emit({"error": f"internal error: {type(e).__name__}: {e}"})
        return 3


if __name__ == "__main__":
    sys.exit(run(sys.argv[1:]))
