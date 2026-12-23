# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""PreToolUse guard. Active only while active-run.json exists and is fresh (SPEC E-12, §9).

Reads tool_name/tool_input from stdin; prints a deny decision for listed actions; exits 0 otherwise.
"""
from __future__ import annotations

import json
import re
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as c  # noqa: E402

GIT_DENY = {"push", "commit", "merge", "rebase", "reset", "checkout", "switch", "stash", "tag"}
GIT_OPT_WITH_VALUE = {"-c", "-C", "--git-dir", "--work-tree", "--namespace", "--exec-path", "--config-env"}
GH_DENY = {
    "pr": {"comment", "review", "merge", "close", "edit", "ready"},
    "issue": {"comment"},
}
SEGMENT_SPLIT = re.compile(r"\|\||&&|[;|&\n]")
TOKEN = re.compile(r'"[^"]*"|\'[^\']*\'|\S+')


def active_run(max_hours: float) -> dict | None:
    mp = c.marker_path()
    if not mp.is_file():
        return None
    try:
        m = c.read_json(mp)
        started = datetime.fromisoformat(m["started_utc"].replace("Z", "+00:00"))
    except Exception:
        return {}  # unreadable marker: stay safe, treat as active
    if (c.utc_now() - started).total_seconds() > max_hours * 3600:
        return None
    return m


def _tokens(segment: str) -> list[str]:
    return [t.strip("\"'") for t in TOKEN.findall(segment)]


def _prog(tok: str) -> str:
    name = re.split(r"[\\/]", tok)[-1].lower()
    return name[:-4] if name.endswith(".exe") else name


def _subcommand(toks: list[str], start: int) -> tuple[str | None, int]:
    i = start
    while i < len(toks):
        t = toks[i]
        if t in GIT_OPT_WITH_VALUE:
            i += 2
            continue
        if t.startswith("-"):
            i += 1
            continue
        return t.lower(), i
    return None, i


def check_command(cmd: str) -> str | None:
    """Return a deny reason or None."""
    for seg in SEGMENT_SPLIT.split(cmd):
        toks = _tokens(seg)
        for i, tok in enumerate(toks):
            prog = _prog(tok)
            if prog == "git":
                sub, _ = _subcommand(toks, i + 1)
                if sub in GIT_DENY:
                    return f"git {sub}"
            elif prog == "gh" and i + 1 < len(toks):
                group = toks[i + 1].lower()
                if group in GH_DENY and i + 2 < len(toks) and toks[i + 2].lower() in GH_DENY[group]:
                    return f"gh {group} {toks[i + 2].lower()}"
                if group == "api" and _gh_api_writes(toks[i + 2:]):
                    return "gh api with a write method or body"
    return None


def _gh_api_writes(args: list[str]) -> bool:
    for j, a in enumerate(args):
        low = a.lower()
        if low in ("-x", "--method"):
            if j + 1 < len(args) and args[j + 1].upper() != "GET":
                return True
        elif low.startswith("--method="):
            if a.split("=", 1)[1].upper() != "GET":
                return True
        elif a.startswith("-X") and len(a) > 2:
            if a[2:].lstrip("=").upper() != "GET":
                return True
        elif low in ("-f", "--field", "--raw-field", "--input") or a in ("-F",) \
                or low.startswith(("--field=", "--raw-field=", "--input=")):
            return True
    return False


def check_write(path: str, root: Path) -> str | None:
    if not path:
        return None
    try:
        c.ensure_inside(root, Path(path))
        return None
    except c.EprError:
        return f"write outside the expert-pr-review data root ({c.posix(root)})"


def decide(event: dict, cfg: dict) -> str | None:
    if active_run(cfg["guard"]["max_run_hours"]) is None:
        return None
    tool = event.get("tool_name") or ""
    ti = event.get("tool_input") or {}
    if tool in ("Bash", "PowerShell"):
        return check_command(str(ti.get("command") or ""))
    if tool in ("Write", "Edit", "NotebookEdit"):
        return check_write(str(ti.get("file_path") or ti.get("notebook_path") or ""), c.data_root(cfg))
    return None


def main() -> int:
    try:
        event = json.loads(sys.stdin.read() or "{}")
        cfg = c.load_config()
        reason = decide(event, cfg)
    except Exception:
        return 0  # never break the user's session on a guard bug
    if reason:
        c.emit({"hookSpecificOutput": {
            "hookEventName": "PreToolUse", "permissionDecision": "deny",
            "permissionDecisionReason": f"expert-pr-review guard (run in progress): {reason} is not allowed. "
                                        f"The review is read-only; nothing is posted or changed."}})
    return 0


if __name__ == "__main__":
    sys.exit(main())
