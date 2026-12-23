"""Consistency rules between candidates and the judge's output, and the verdict."""
import adjudicate as adj


def cands(*ids):
    return {i: {"id": i, "severity": "high", "category": "defect", "confidence": "high"} for i in ids}


def final(*ids, severity="high", category="defect", confidence="high"):
    return {"local_id": "x", "from": list(ids), "severity": severity, "category": category, "confidence": confidence,
            "claim": f"about {ids}"}


def judged(disp, *finals):
    """disp: id -> disposition, or (disposition, merged_into)"""
    out = []
    for i, d in disp.items():
        d, into = d if isinstance(d, tuple) else (d, None)
        out.append({"candidate_id": i, "disposition": d, "reason": "r", **({"merged_into": into} if into else {})})
    return {"dispositions": out, "final_findings": list(finals)}


def outcome(rec):
    return {i: d["disposition"] for i, d in rec["dispositions"].items()}


def test_verdict_rules():
    def v(**kw):
        return adj.compute_verdict(**{"snapshot_ok": True, "judge_ok": True, "mandatory_failed": False, "blocking": 0, **kw})
    assert v() == "no-blocking-findings"
    assert v(blocking=1) == "changes-recommended"
    assert v(blocking=1, unresolved_blocking=1) == "changes-recommended"
    assert v(unresolved_blocking=1) == "inconclusive"
    for kw in ({"judge_ok": False}, {"snapshot_ok": False}, {"mandatory_failed": True}):
        assert v(blocking=3, **kw) == "inconclusive"


def test_blocking():
    assert adj.is_blocking({"category": "defect", "severity": "high", "confidence": "medium"})
    assert adj.is_blocking({"category": "policy-violation", "severity": "critical", "confidence": "high"})
    assert not adj.is_blocking({"category": "risk", "severity": "critical", "confidence": "high"})
    assert not adj.is_blocking({"category": "defect", "severity": "critical", "confidence": "low"})
    assert not adj.is_blocking({"category": "defect", "severity": "medium", "confidence": "high"})


def test_clean_result_gets_ids_in_severity_order():
    rec = adj.reconcile(cands("A", "B", "C"), judged({"A": "accepted", "B": "reclassified", "C": "rejected"},
                                                     final("A", severity="low"), final("B")))
    assert outcome(rec) == {"A": "accepted", "B": "reclassified", "C": "rejected"} and not rec["notes"]
    assert [(f["id"], f["from"], f["blocking"]) for f in rec["final_findings"]] == \
        [("F-001", ["B"], True), ("F-002", ["A"], False)]


def test_no_judge_leaves_all_unresolved():
    assert outcome(adj.reconcile(cands("A"), None)) == {"A": "unresolved"}


def test_missing_unknown_and_contradictory_dispositions():
    j = judged({"A": "accepted", "Z": "accepted"}, final("A"))
    j["dispositions"].append({"candidate_id": "A", "disposition": "rejected", "reason": "r2"})
    rec = adj.reconcile(cands("A", "B"), j)
    assert outcome(rec) == {"A": "unresolved", "B": "unresolved"} and rec["final_findings"] == []
    assert any("unknown candidate Z" in n for n in rec["notes"])


def test_accepted_without_finding_and_finding_from_rejected():
    rec = adj.reconcile(cands("A", "B"), judged({"A": "accepted", "B": "rejected"}, final("B")))
    assert outcome(rec) == {"A": "unresolved", "B": "unresolved"} and rec["final_findings"] == []


def test_finding_without_candidate_is_noted_not_counted():
    rec = adj.reconcile(cands("A"), judged({"A": "rejected"}, final("Z"), final()))
    assert rec["final_findings"] == [] and sum("without a candidate" in n for n in rec["notes"]) == 2
    assert outcome(rec) == {"A": "rejected"}


def test_merge_keeps_attribution_and_follows_chains():
    rec = adj.reconcile(cands("A", "B", "C"), judged({"A": "accepted", "B": ("merged", "A"), "C": ("merged", "B")},
                                                     final("A", "B")))
    assert rec["final_findings"][0]["from"] == ["A", "B", "C"] and not rec["notes"]


def test_merge_into_rejected_missing_or_circular_is_unresolved():
    rec = adj.reconcile(cands("A", "B", "C", "D", "E"), judged(
        {"A": "rejected", "B": ("merged", "A"), "C": ("merged", "D"), "D": ("merged", "C"), "E": "merged"}))
    assert outcome(rec) == {"A": "rejected", "B": "unresolved", "C": "unresolved", "D": "unresolved", "E": "unresolved"}


def test_second_pass_overrides_only_what_it_names():
    c = cands("A", "B", "N")
    p1 = judged({"A": "accepted", "B": "unresolved"}, final("A", severity="low"))
    rec = adj.reconcile(c, p1, judged({"B": "accepted", "N": ("merged", "B")}, final("B", "N")))
    assert outcome(rec) == {"A": "accepted", "B": "accepted", "N": "merged"}
    assert [f["from"] for f in rec["final_findings"]] == [["B", "N"], ["A"]]
    rec = adj.reconcile(c, p1, judged({"N": ("merged", "A")}, final("A", "N", severity="high")))
    assert [(f["from"], f["severity"]) for f in rec["final_findings"]] == [(["A", "N"], "high")]  # restated once


def test_second_pass_that_orphans_a_candidate_is_not_lost():
    p1 = judged({"A": "accepted", "B": "accepted"}, final("A", "B"))
    rec = adj.reconcile(cands("A", "B"), p1, judged({"A": "rejected"}))
    assert outcome(rec) == {"A": "rejected", "B": "unresolved"}


def test_role_stats():
    c = cands("A", "B", "C")
    rec = adj.reconcile(c, judged({"A": "accepted", "B": ("merged", "A"), "C": "accepted"}, final("A"), final("C")))
    s = adj.role_stats(c, {"A": "cor", "B": "tst", "C": "cor"}, rec)
    assert s["cor"]["proposed"] == 2 and s["cor"]["final_unique"] == 1 and s["cor"]["final_shared"] == 1
    assert s["tst"]["merged"] == 1 and s["tst"]["final_shared"] == 1 and s["tst"]["final_unique"] == 0
