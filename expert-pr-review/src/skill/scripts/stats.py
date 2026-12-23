"""Per-agent statistics from the workflow transcripts (agent-<id>.meta.json and agent-<id>.jsonl).

One model message spans several transcript lines that repeat the same usage, so usage is counted once per message id.
The transcript format is not a public contract: anything missing becomes null, never a guess.
"""
from __future__ import annotations

import json
import posixpath
import re
from datetime import datetime
from pathlib import Path

TOKENS = {"input": "input_tokens", "output": "output_tokens", "cache_read": "cache_read_input_tokens",
          "cache_write": "cache_creation_input_tokens"}


def _lines(path: Path):
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            try:
                rec = json.loads(line)
            except ValueError:
                continue  # blank or half-written line
            if isinstance(rec, dict):
                yield rec


def _ts(s) -> datetime | None:
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        return None


def read_agent(jsonl: Path) -> dict:
    usage: dict[str, dict] = {}
    models, efforts = {}, {}  # dicts as ordered sets
    tools: dict[str, tuple[str, dict]] = {}
    failed: set[str] = set()
    start = end = None
    for rec in _lines(jsonl):
        msg = rec.get("message")
        if t := _ts(rec.get("timestamp")):
            # The log starts with a copy of the user's request that keeps its old time; the task itself comes after it.
            if start is None or (rec.get("type") == "user" and not usage):
                start = t
            end = max(end, t) if end else t
        if rec.get("type") not in ("assistant", "user") or not isinstance(msg, dict):
            continue
        content = msg.get("content")
        blocks = [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []
        if rec["type"] == "user":
            failed.update(b.get("tool_use_id") for b in blocks if b.get("type") == "tool_result" and b.get("is_error"))
            continue
        if msg.get("model") == "<synthetic>":
            continue
        if msg.get("model"):
            models[msg["model"]] = True
        if rec.get("effort"):
            efforts[rec["effort"]] = True
        if msg.get("id"):
            seen = usage.setdefault(msg["id"], {})
            for k, v in (msg.get("usage") or {}).items():
                if isinstance(v, int) and not isinstance(v, bool):
                    seen[k] = max(v, seen.get(k, 0))
        for b in blocks:
            if b.get("type") == "tool_use":
                tools[b.get("id")] = (b.get("name"), b.get("input") if isinstance(b.get("input"), dict) else {})
    by_tool: dict[str, int] = {}
    for name, _ in tools.values():
        by_tool[name] = by_tool.get(name, 0) + 1
    return {
        "actual_models": list(models), "actual_efforts": list(efforts) or None,
        "tokens": {k: sum(u.get(src, 0) for u in usage.values()) for k, src in TOKENS.items()} if usage else None,
        "turns": len(usage), "tool_uses": len(tools), "tool_errors": len(failed & set(tools)), "tools": by_tool,
        "duration_seconds": round((end - start).total_seconds(), 1) if start else None,
        "read_paths": [str(i.get("file_path", "")) for tid, (n, i) in tools.items()
                       if n == "Read" and tid not in failed],
        "file_calls": [(n, str(i.get("file_path" if n == "Read" else "path") or ""), str(i.get("pattern") or ""),
                        tid in failed) for tid, (n, i) in tools.items() if n in ("Read", "Grep", "Glob")],
    }


def collect(transcripts: Path | None, run_id: str, calls: list[dict]) -> tuple[list[dict] | None, str | None]:
    """(agents, problem). calls: what the workflow requested per label."""
    if not transcripts:
        return None, "no transcript directory given"
    metas = sorted(transcripts.glob("agent-*.meta.json")) if transcripts.is_dir() else []
    if not metas:
        return None, "no agent transcripts found"
    asked = {x.get("label"): x for x in calls}
    agents = []
    for mp in metas:
        jsonl = mp.with_name(mp.name.removesuffix(".meta.json") + ".jsonl")
        try:
            meta = json.loads(mp.read_text(encoding="utf-8"))
            if run_id not in jsonl.read_text(encoding="utf-8", errors="replace"):
                continue  # another run's transcript
            data = read_agent(jsonl)
        except (OSError, ValueError):
            continue
        label = meta.get("description")
        req = asked.get(label, {})
        agents.append({"label": label, "role": req.get("role"), "agent_type": meta.get("agentType"),
                       "requested_model": req.get("model") or meta.get("model"),
                       "requested_effort": req.get("effort"), **data})
    if not agents:
        return None, "the transcripts do not belong to this run"
    order = list(asked)
    agents.sort(key=lambda a: order.index(a["label"]) if a["label"] in asked else len(order))
    missing = [x for x in order if x not in {a["label"] for a in agents}]
    return agents, f"no transcript for: {', '.join(missing)}" if missing else None


def totals(agents: list[dict] | None) -> dict | None:
    if not agents:
        return None
    return {"agents": len(agents), **{k: sum((a["tokens"] or {}).get(k, 0) for a in agents) for k in TOKENS},
            "turns": sum(a["turns"] for a in agents), "tool_uses": sum(a["tool_uses"] for a in agents)}


def _norm(p: str) -> str:
    return p.replace("\\", "/").removeprefix("./").casefold()


def outside_reads(agent: dict, roots: list[str]) -> list[dict]:
    """File calls outside the given folders. Second check next to read_guard.py, in case the hook did not run."""
    allowed = [_norm(r).rstrip("/") for r in roots]
    out = []
    for tool, path, pattern, failed in agent["file_calls"]:
        target = path or (pattern if tool == "Glob" and re.match(r"[A-Za-z]:|/", pattern) else "")
        n = posixpath.normpath(_norm(target)) if target else ""
        if not any(n == r or n.startswith(r + "/") for r in allowed):
            out.append({"tool": tool, "path": target or "(working folder)", "blocked": failed})
    return out


def unread(required: list[str], agents: list[dict] | None, label: str) -> list[str] | None:
    """Required absolute paths without a successful Read; None when there is no transcript to compare with."""
    mine = [a for a in agents or [] if a["label"] == label]
    if not mine:
        return None
    read = {_norm(p) for a in mine for p in a["read_paths"]}
    return [p for p in required if _norm(p) not in read]


def inspected_unverified(inspected: list[str], agents: list[dict] | None, label: str, head: str) -> list[str] | None:
    """Claimed paths without a successful Read of head/<path>; None when there is no transcript to compare with."""
    mine = [a for a in agents or [] if a["label"] == label]
    if not mine:
        return None
    root = _norm(head).rstrip("/") + "/"
    read = {_norm(p).removeprefix(root) for a in mine for p in a["read_paths"] if _norm(p).startswith(root)}

    def opened(p: str) -> bool:
        n = _norm(p).removeprefix(root)
        return n in read or n.removeprefix("head/") in read

    return [p for p in inspected if not opened(p)]
