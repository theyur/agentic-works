"""Check the judge's output against the candidates and compute the verdict. Pure functions, no I/O.

The judge decides; this module only enforces consistency: every candidate ends with exactly one disposition, and every
final finding rests on candidates that the judge kept. Anything inconsistent becomes `unresolved` with a note, never
silently accepted or lost.
"""
from __future__ import annotations

SEV_ORDER = ["critical", "high", "medium", "low", "info"]
KEPT = ("accepted", "reclassified")
DISPOSITIONS = ("accepted", "reclassified", "merged", "rejected", "unresolved")


def is_blocking(f: dict) -> bool:
    return (f.get("category") in ("defect", "policy-violation") and f.get("severity") in ("critical", "high")
            and f.get("confidence") in ("high", "medium"))


def compute_verdict(*, snapshot_ok: bool, judge_ok: bool, mandatory_failed: bool, blocking: int,
                    unresolved_blocking: int = 0) -> str:
    if not snapshot_ok or not judge_ok or mandatory_failed:
        return "inconclusive"
    if blocking:
        return "changes-recommended"
    return "inconclusive" if unresolved_blocking else "no-blocking-findings"


def _merge_passes(adj1: dict, adj2: dict | None) -> tuple[list[dict], list[dict]]:
    """Pass 2 overrides pass 1 per candidate; a pass-1 finding that shares such a candidate is replaced."""
    if not adj2:
        return list(adj1["dispositions"]), list(adj1["final_findings"])
    redone = {d["candidate_id"] for d in adj2["dispositions"]}
    restated = redone | {i for f in adj2["final_findings"] for i in f["from"]}
    disp = [d for d in adj1["dispositions"] if d["candidate_id"] not in redone] + adj2["dispositions"]
    finals = [f for f in adj1["final_findings"] if not restated & set(f["from"])] + adj2["final_findings"]
    return disp, finals


def reconcile(candidates: dict[str, dict], adj1: dict | None, adj2: dict | None = None) -> dict:
    """candidates: id -> candidate. Returns {dispositions: {id: {...}}, final_findings: [...], notes: [...]}."""
    notes: list[str] = []
    disp: dict[str, dict] = {}
    if not adj1:
        return {"dispositions": {i: {"disposition": "unresolved", "reason": "no judge result"} for i in candidates},
                "final_findings": [], "notes": notes}

    raw_disp, raw_finals = _merge_passes(adj1, adj2)
    for d in raw_disp:
        cid = d["candidate_id"]
        if cid not in candidates:
            notes.append(f"judge gave a disposition for unknown candidate {cid}; ignored")
        elif cid in disp:
            if disp[cid]["disposition"] != d["disposition"]:
                notes.append(f"judge gave {cid} two different dispositions; treated as unresolved")
                disp[cid] = {"disposition": "unresolved", "reason": "contradictory dispositions from the judge"}
        else:
            disp[cid] = {k: v for k, v in d.items() if k != "candidate_id"}

    def unresolve(cid: str, why: str) -> None:
        old = disp.get(cid)
        notes.append(f"{cid}: {why}; treated as unresolved")
        disp[cid] = {"disposition": "unresolved", "reason": why + (f" (judge: {old['reason']})" if old else "")}

    for cid in candidates:
        if cid not in disp:
            unresolve(cid, "the judge gave no disposition")

    def merge_root(cid: str) -> str | None:
        """Follow merged_into to a kept candidate; None if the chain is broken or circular."""
        seen = set()
        while disp[cid]["disposition"] == "merged":
            seen.add(cid)
            cid = disp[cid].get("merged_into")
            if cid not in disp or cid in seen:
                return None
        return cid if disp[cid]["disposition"] in KEPT else None

    finals = []
    for f in raw_finals:
        known = list(dict.fromkeys(i for i in f["from"] if i in candidates))
        kept = [i for i in known if disp[i]["disposition"] in KEPT]
        if not known:
            notes.append(f"judge added a finding without a candidate; not counted: {f['claim']}")
        elif not kept:
            notes.append(f"judge kept a finding but not its candidate(s) {', '.join(known)}; finding dropped")
            for i in known:
                if disp[i]["disposition"] == "rejected":
                    unresolve(i, "the judge both rejected it and kept a finding from it")
        else:
            finals.append({**f, "from": kept})

    backed = {i for f in finals for i in f["from"]}
    for cid in candidates:
        if disp[cid]["disposition"] in KEPT and cid not in backed:
            unresolve(cid, f"the judge marked it {disp[cid]['disposition']} but returned no final finding")
    for cid in candidates:
        if disp[cid]["disposition"] == "merged":
            root = merge_root(cid)
            if root is None:
                unresolve(cid, "the judge merged it into a candidate that was not kept")
            else:
                for f in finals:
                    if root in f["from"]:
                        f["from"].append(cid)

    finals.sort(key=lambda f: (not is_blocking(f), SEV_ORDER.index(f["severity"]), f["from"][0]))
    finals = [{"id": f"F-{n:03d}", **{k: v for k, v in f.items() if k != "local_id"}, "blocking": is_blocking(f)}
              for n, f in enumerate(finals, 1)]
    return {"dispositions": {i: disp[i] for i in candidates}, "final_findings": finals, "notes": notes}


def role_stats(candidates: dict[str, dict], owner: dict[str, str], rec: dict) -> dict[str, dict]:
    """Per role: dispositions of its candidates, and final findings it found alone or together with others."""
    out = {r: {"proposed": 0, **{d: 0 for d in DISPOSITIONS}, "final_unique": 0, "final_shared": 0}
           for r in dict.fromkeys(owner.values())}
    for cid in candidates:
        out[owner[cid]]["proposed"] += 1
        out[owner[cid]][rec["dispositions"][cid]["disposition"]] += 1
    for f in rec["final_findings"]:
        who = {owner[i] for i in f["from"]}
        for r in who:
            out[r]["final_unique" if len(who) == 1 else "final_shared"] += 1
    return out
