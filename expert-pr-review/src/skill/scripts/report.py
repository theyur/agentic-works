"""Render review.md (brief section 10). Pure functions, no I/O."""
from __future__ import annotations

import adjudicate as adj
import stats as st

JUDGE_STATE = {"failed": "failed; the candidates it did not settle are listed as unresolved",
               "skipped": "skipped, because no reviewer returned a result"}


def _one(text) -> str:
    """Model text on one line, so it cannot break the report's structure."""
    return " ".join(str(text).split())


def _cell(text) -> str:
    return _one(text).replace("|", "\\|")


def _loc(loc: dict) -> str:
    s = loc.get("path", "?")
    if loc.get("line"):
        s += f":{loc['line']}"
        if loc.get("end_line") and loc["end_line"] != loc["line"]:
            s += f"-{loc['end_line']}"
    if loc.get("snapshot") == "base":
        s += " (base)"
    return s


def _finding(f: dict) -> list[str]:
    lines = [
        f"### {f['id']} — {f['severity']} {f['category']} ({f['confidence']} confidence)"
        + (" — blocking" if f.get("blocking") else ""),
        "",
        f"- **Where:** `{_loc(f['location'])}`",
        f"- **Claim:** {_one(f['claim'])}",
        f"- **Trigger:** {_one(f['trigger'])}",
        f"- **Impact:** {_one(f['impact'])}",
    ]
    if f["evidence"]:
        lines.append("- **Evidence:** " + "; ".join(
            f"`{_loc(e)}` {_one(e['note'])}" for e in f["evidence"]))
    if f.get("assumptions"):
        lines.append("- **Assumptions:** " + "; ".join(_one(x) for x in f["assumptions"]))
    lines.append(f"- **Recommendation:** {_one(f.get('recommendation') or f.get('suggestion') or 'none')}")
    if f.get("from"):
        lines.append(f"- **From:** {', '.join(f['from'])}")
    if f.get("why_unresolved"):
        lines.append(f"- **Why unresolved:** {_one(f['why_unresolved'])}")
    return [*lines, ""]


def _ci_line(ci: list[dict] | None) -> str:
    if ci is None:
        return "- **CI:** not available"
    if not ci:
        return "- **CI:** no checks reported"
    n: dict[str, int] = {}
    for x in ci:
        b = x.get("bucket") or x.get("state") or "unknown"
        n[b] = n.get(b, 0) + 1
    where = "for the reviewed commit" if all(x.get("matches_head") for x in ci) else "possibly for another commit"
    return f"- **CI:** {', '.join(f'{v} {k}' for k, v in sorted(n.items()))} ({where}; not run by this review)"


def _header(meta: dict, plan: dict | None, verdict: str, finals: list[dict], judge_verdict: str | None) -> list[str]:
    rng, tgt = meta["range"], meta["target"]
    title = f"PR #{tgt['pr']}" if tgt["kind"] == "pr" else f"local branch `{tgt['branch']}`"
    lines = [
        f"# Expert PR review — {meta['repository']} {title}", "",
        "## 1. Target and verdict", "",
        f"- **Verdict:** `{verdict}` ({len(finals)} final finding(s), {sum(f['blocking'] for f in finals)} blocking). "
        "Advice to a human reviewer, not an approval.",
    ]
    if judge_verdict and judge_verdict != verdict:
        lines.append(f"- **Judge's own verdict:** `{judge_verdict}` (the verdict above is computed by fixed rules)")
    lines += [
        f"- **Range:** `{rng['merge_base'][:12]}..{rng['head'][:12]}` (base `{rng['base_ref']}` tip "
        f"`{rng['base_tip'][:12]}`)",
        f"- **Mode:** {meta['mode']} · **Run:** `{meta['run_id']}` · **Started:** {meta['started_utc']}",
    ]
    if tgt.get("pr_url"):
        lines.append(f"- **PR:** {tgt['pr_url']} (state {tgt.get('pr_state')})")
    if plan:
        lines.append(f"- **Risk (planner):** {plan['risk']} — {_one(plan['risk_rationale'])}")
        lines.append(f"- **Summary (planner):** {_one(plan['summary'])}")
    return [*lines, ""]


def _reviewer_state(r: dict | None) -> str:
    if r is None:
        return "failed (no valid result)"
    note = f" ({r['coverage_note']})" if r.get("coverage_note") else ""
    return f"coverage {r['coverage']}{note}, {len(r['inspected'])} file(s) opened, {len(r['candidates'])} candidate(s)"


def _focus(items: list[str], states: list[dict] | None) -> list[str]:
    if not states:
        return [f"  - focus: {_one(x)}" for x in items]
    return [f"  - focus ({x['status']}): {_one(x['focus'])}"
            + (f" — still open: {_one(x['note'])}" if x["status"] != "done" and x["note"] else "") for x in states]


def _coverage(plan: dict | None, routing: dict, findings: dict[str, dict | None], judge: dict,
              ci: list[dict] | None, focus: dict[str, list[dict]]) -> list[str]:
    lines = ["## 2. Review coverage", ""]
    if routing.get("planner_failed"):
        lines.append("- **Planner:** failed; fallback plan used (mandatory roles + correctness)")
    sel = routing.get("selected") or []
    if not sel:
        lines.append("- No reviewer was selected.")
    for s in sel:
        why = "mandatory" if s.get("mandatory") else f"planned, priority {s.get('priority')}"
        model = f"{s.get('model')}/{s.get('effort')}"
        if s.get("hard"):
            model += f", hard ({s.get('hard_reason') or 'planner'})"
        lines.append(f"- **{s['role']}** ({why}; {model}): {_reviewer_state(findings.get(s['role']))}")
        lines += [f"  - trigger: {x}" for x in s.get("mandatory_reasons") or []]
        lines += _focus(s.get("focus") or [], focus.get(s["role"]))
    for u in routing.get("unavailable") or []:
        lines.append(f"- **{u['role']}** not run: {u['reason']}")
    for d in routing.get("dropped") or []:
        lines.append(f"- **{d['role']}** dropped: {d['reason']}")
    for h in routing.get("hard_denied") or []:
        lines.append(f"- **{h['role']}** ran without the hard-role model: {h['reason']}")
    for o in (plan or {}).get("omitted") or []:
        lines.append(f"- **{o['role']}** not planned: {_one(o['reason'])}")
    if routing.get("cap_exceeded"):
        lines.append(f"- Mandatory roles exceeded the reviewer cap ({routing.get('cap')}); all ran.")

    esc = judge["escalation"]
    if esc:
        q = esc["requested"]
        if esc["allowed"]:
            lines.append(f"- **Escalation to {q['role']}** ({esc.get('model')}/{esc.get('effort')}): "
                         f"{_reviewer_state(findings.get(q['role'] + '-esc'))}")
        else:
            lines.append(f"- **Escalation to {q['role']}** requested but not run: {esc['reason']}")
        lines.append(f"  - why: {_one(q['reason'])}")
        lines += _focus(q["focus"], focus.get(q["role"] + "-esc"))
    elif (plan or {}).get("suggested_escalation"):
        h = plan["suggested_escalation"]
        lines.append(f"- Planner's escalation hint, not taken up by the judge: {h['role']}: {_one(h['reason'])}")
    lines.append("- **Judge:** " + (JUDGE_STATE.get(judge["status"])
                                    or f"ran ({'2 passes' if judge['second_pass'] else '1 pass'})"))
    if judge.get("escalation_decision"):
        lines.append(f"- **Escalation decision:** {_one(judge['escalation_decision'])}")
    lines += [f"- **Gap:** {_one(g)}" for g in judge["coverage_gaps"]]
    return [*lines, _ci_line(ci), ""]


def _documents(speckit: dict | None, governing: list[dict]) -> list[str]:
    lines = []
    if speckit:
        const = f"`{speckit['constitution']}`" if speckit["constitution"] else "not found"
        lines.append(f"- **Spec Kit:** constitution {const}; {len(speckit['confirmed'])} confirmed feature(s)")
        for f in speckit["confirmed"]:
            gap = f"; missing: {', '.join(f['missing'])}" if f["missing"] else ""
            lines.append(f"  - `{f['dir']}` (link confidence {f['confidence']}): "
                         f"{_one('; '.join(f['evidence']) or 'no evidence given')}{gap}")
    if governing:
        lines.append("- **Governing documents changed by this PR:** "
                     + "; ".join(f"`{g['path']}` ({g['kind']}, {g['status']})" for g in governing[:20])
                     + (f"; {len(governing) - 20} more" if len(governing) > 20 else ""))
    return lines


def _row(*cells) -> str:
    return "| " + " | ".join(str(x) for x in cells) + " |"


def _statistics(stats: dict) -> list[str]:
    n = stats["counts"]
    lines = [
        "## 6. Review statistics", "",
        f"- Elapsed: {stats['elapsed_seconds']} s",
        f"- Candidates: {n['proposed']} proposed; " + ", ".join(f"{n[d]} {d}" for d in adj.DISPOSITIONS),
        f"- Final findings: {n['final']}, of them {n['blocking']} blocking", "",
    ]
    if stats["roles"]:
        lines += [_row("Role", "Proposed", *(d.capitalize() for d in adj.DISPOSITIONS), "Final, alone",
                       "Final, shared"),
                  "|---|" + "---|" * (len(adj.DISPOSITIONS) + 3)]
        lines += [_row(role, r["proposed"], *(r[d] for d in adj.DISPOSITIONS), r["final_unique"], r["final_shared"])
                  for role, r in stats["roles"].items()]
        lines.append("")
    if not stats["agents"]:
        return [*lines, f"- Token usage: not available ({stats['agents_problem']})", ""]
    lines += [_row("Agent", "Model", "Effort", "Input", "Output", "Cache read", "Cache write", "Turns", "Tool calls",
                   "Time (s)"), "|---|" + "---|" * 9]
    for a in stats["agents"]:
        t = a["tokens"] or dict.fromkeys(st.TOKENS, "n/a")
        lines.append(_row(a["label"], ", ".join(a["actual_models"]) or "n/a",
                          ", ".join(a["actual_efforts"] or []) or f"{a['requested_effort']} (requested)",
                          *(t[k] for k in st.TOKENS), a["turns"], a["tool_uses"], a["duration_seconds"]))
    t = stats["totals"]
    lines.append(_row("**Total**", "", "", *(t[k] for k in st.TOKENS), t["turns"], t["tool_uses"], ""))
    blocked = sum(o["blocked"] for a in stats["agents"] for o in a.get("outside_reads") or [])
    if blocked:
        lines += ["", f"{blocked} attempt(s) to read outside the review snapshot were blocked or failed."]
    return [*lines, "", "Tokens of the parent session and cost are not included.", ""]


def render_md(*, meta: dict, plan: dict | None, routing: dict, findings: dict[str, dict | None], judge: dict,
              rec: dict, candidates: dict[str, dict], verdict: str, limitations: list[str], stats: dict,
              ci: list[dict] | None, speckit: dict | None = None, governing: list[dict] | None = None,
              focus: dict[str, list[dict]] | None = None) -> str:
    finals = rec["final_findings"]
    problems = [f for f in finals if f["category"] in ("defect", "policy-violation")]
    other = [f for f in finals if f["category"] not in ("defect", "policy-violation")]
    unresolved = [{**candidates[i], "why_unresolved": d["reason"]} for i, d in rec["dispositions"].items()
                  if d["disposition"] == "unresolved"]
    unresolved.sort(key=lambda x: (adj.SEV_ORDER.index(x["severity"]), x["id"]))

    lines = _header(meta, plan, verdict, finals, judge["verdict"]) + _coverage(plan, routing, findings, judge, ci, focus or {})
    lines[-1:-1] = _documents(speckit, governing or [])
    lines += ["## 3. Defects and policy violations", ""]
    lines += [x for f in problems for x in _finding(f)] or ["None.", ""]
    lines += ["## 4. Risks, recommendations and questions", ""]
    lines += [x for f in other for x in _finding(f)] or ["None.", ""]
    if unresolved:
        lines += ["**Unresolved candidates.** The judge did not settle these; treat them as open questions.", ""]
        lines += [x for f in unresolved for x in _finding(f)]
    lines += ["## 5. Limitations", ""]
    lines += [f"- {_one(x)}" for x in limitations] or ["- None recorded."]
    lines += ["", *_statistics(stats), "## 7. Candidate dispositions", ""]
    if not candidates:
        return "\n".join([*lines, "No candidates were proposed.", ""])
    lines += [_row("Candidate", "Proposed as", "Disposition", "Final", "Reason"), "|---|---|---|---|---|"]
    for i, d in rec["dispositions"].items():
        x = candidates[i]
        into = f" into {d['merged_into']}" if d["disposition"] == "merged" else ""
        lines.append(_row(i, f"{x['severity']} {x['category']}: {_cell(x['claim'])}", d["disposition"] + into,
                          ", ".join(f["id"] for f in finals if i in f["from"]) or "none", _cell(d["reason"])))
    return "\n".join([*lines, ""])
