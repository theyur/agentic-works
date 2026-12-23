# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""PreToolUse hook of the review agents: Read, Grep and Glob only inside the run workspace and the skill folder.

Declared in the agents' own frontmatter, so it never sees the user's other work. It fails closed: no active run, a bad
event or a bug in here means the call is denied (SPEC section 9).
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as c  # noqa: E402
import guard  # noqa: E402

ABSOLUTE = re.compile(r"^(?:[A-Za-z]:|/|~)")
PARENT = re.compile(r"(?:^|[/{,])\.\.(?:$|[/},])")
WILD = re.compile(r"[*?\[\]{}!]")


def inside(path: str, roots: list[Path], cwd: str) -> bool:
    p = (Path(cwd or ".") / Path(path).expanduser()).resolve()
    return any(p == r or r in p.parents for r in (x.resolve() for x in roots))


def check(tool: str, tool_input: dict, roots: list[Path], cwd: str) -> str | None:
    """Deny reason or None."""
    path = str(tool_input.get("file_path" if tool == "Read" else "path") or "")
    pattern = str(tool_input.get("pattern") or "").replace("\\", "/") if tool == "Glob" else ""
    if PARENT.search(pattern):
        return "the pattern goes up with '..'"
    if ABSOLUTE.match(pattern):
        literal = []
        for seg in pattern.split("/"):
            if WILD.search(seg):
                break
            literal.append(seg)
        return None if inside("/".join(literal) or "/", roots, cwd) else f"{pattern} is outside"
    if ":" in pattern:
        return "the pattern holds a drive letter"
    if not path:
        return "no path given, so the search would run in the user's folder"
    return None if inside(path, roots, cwd) else f"{path} is outside"


def decide(event: dict, cfg: dict) -> str | None:
    run = guard.active_run(cfg["guard"]["max_run_hours"])
    if not run or not run.get("work_dir"):
        return "no review run is active"
    tool = event.get("tool_name") or ""
    if tool not in ("Read", "Grep", "Glob"):
        return f"tool {tool} is not expected"
    return check(tool, event.get("tool_input") or {}, [Path(run["work_dir"]), c.SKILL_DIR], event.get("cwd") or "")


def main() -> int:
    work = ""
    try:
        event = json.loads(sys.stdin.read())
        reason = decide(event, c.load_config())
        if reason and c.marker_path().is_file():
            work = c.read_json(c.marker_path()).get("work_dir") or ""
    except Exception as e:
        reason = reason if "reason" in locals() and reason else f"the read guard failed ({type(e).__name__})"
    if reason:
        c.emit({"hookSpecificOutput": {
            "hookEventName": "PreToolUse", "permissionDecision": "deny",
            "permissionDecisionReason": f"expert-pr-review read guard: {reason}. Use only the paths from your task "
                                        f"message{f' (under {work}/)' if work else ''}. Evidence from anywhere else "
                                        f"does not count; if something is missing, say so in your result."}})
    return 0


if __name__ == "__main__":
    sys.exit(main())
