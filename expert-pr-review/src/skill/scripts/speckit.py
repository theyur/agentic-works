"""Spec Kit discovery and base copies of changed governing documents (SPEC section 6). Reads the snapshot only.

Feature candidates come with evidence and are never a decision: the planner confirms them. Requirement IDs restart at
FR-001 in every feature, so an ID counts only when exactly one feature defines it.
"""
from __future__ import annotations

import re
from pathlib import Path

import common as c

CONSTITUTION = ".specify/memory/constitution.md"
STRONG, MEDIUM, WEAK = 3, 2, 1
CONFIDENCE = {STRONG: "high", MEDIUM: "medium", WEAK: "low"}
FEATURE_DOCS = {"spec.md": "spec", "plan.md": "plan", "tasks.md": "tasks", "data-model.md": "data-model",
                "research.md": "research", "acceptance.md": "acceptance"}
MAX_LIST = 50
MAX_BASE_COPIES = 100
REQ_ID = re.compile(r"\b(?:FR|NFR|SC|AC|US)-?\d{1,4}[a-z]?\b")


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _number(name: str) -> str | None:
    m = re.match(r"(\d{3,})-", name)
    return m.group(1) if m else None


def _branch_tail(branch: str | None) -> str:
    """`feature/001-x` and `user/001-x` name the feature in their last segment."""
    return (branch or "").rsplit("/", 1)[-1]


def feature_dirs(head: Path, roots: list[str]) -> list[str]:
    out = []
    for root in roots:
        base = head / root
        if base.is_dir():
            out += [f"{root}/{d.name}" for d in sorted(base.iterdir())
                    if d.is_dir() and any((d / f).is_file() for f in ("spec.md", "plan.md", "tasks.md"))]
    return out


def artifacts(head: Path, fdir: str, scenarios: list[str]) -> dict:
    d = head / fdir
    out: dict = {kind: f"{fdir}/{f}" for f, kind in FEATURE_DOCS.items() if (d / f).is_file()}
    contracts = [p.relative_to(head).as_posix() for p in sorted((d / "contracts").rglob("*")) if p.is_file()]
    if contracts:
        out["contracts"] = contracts[:MAX_LIST]
    linked = set()
    try:  # Spec Kit AC records the feature's scenario files
        linked = set(c.read_json(d / "ac" / "features.lock").get("files") or {})
    except (OSError, ValueError, AttributeError):
        pass
    num = _number(d.name)
    seg = re.compile(rf"(?:^|/)(?:F?0*{int(num)}|{re.escape(d.name)})(?:/|\.feature$)", re.I) if num else None
    hits = [s for s in scenarios if s in linked or s.startswith(fdir + "/") or (seg and seg.search(s))]
    if hits:
        out["scenarios"] = hits[:MAX_LIST]
    return out


def discover(head: Path, changed: list[dict], lines: dict[str, list[str]], *, branch: str | None, pr_text: str = "",
             issue_text: str = "", paths: list[str] | None = None) -> dict | None:
    """None when the repository does not use Spec Kit. `branch` is the head branch under review, never another one."""
    roots = [p.strip("/").replace("\\", "/") for p in paths or ["specs"]]
    dirs = feature_dirs(head, roots)
    has_dot = (head / ".specify").is_dir()
    touched: dict[str, str] = {}
    for x in changed:
        for p in (x["path"], x.get("old_path") or ""):
            for root in roots:
                rest = p.removeprefix(root + "/")
                if rest != p and "/" in rest:
                    touched.setdefault(f"{root}/{rest.split('/', 1)[0]}", p)
    if not (has_dot or any((head / d / "spec.md").is_file() for d in dirs)):
        return None

    scenarios = [p.relative_to(head).as_posix() for p in sorted(head.rglob("*.feature")) if p.is_file()]
    specs = {d: _read(head / d / "spec.md") for d in dirs}
    defined: dict[str, set[str]] = {}
    for d, text in specs.items():
        for rid in set(REQ_ID.findall(text)):
            defined.setdefault(rid, set()).add(d)
    outside = [ln for f, ls in lines.items() if not any(f.startswith(r + "/") for r in roots) for ln in ls]
    used_ids = set(REQ_ID.findall("\n".join([*outside, pr_text])))
    changed_paths = {x["path"] for x in changed}

    tail = _branch_tail(branch).lower()
    candidates = []
    for d in sorted(set(dirs) | {t for t in touched if t in dirs or not (head / t).exists()}):
        name = d.rsplit("/", 1)[-1]
        num = _number(name)
        arts = artifacts(head, d, scenarios)
        ev: list[tuple[int, str]] = []
        if d in touched:
            ev.append((STRONG, f"the diff changes {touched[d]}"))
        if tail and re.match(re.escape(name.lower()) + r"(?:$|[-_.])", tail):
            ev.append((STRONG, f"head branch '{branch}' names the feature folder"))
        elif tail and num and re.match(num + r"(?:$|[-_.])", tail):
            ev.append((WEAK, f"head branch '{branch}' has the number {num} but another name"))
        m = re.search(r"^\*\*Feature Branch\*\*:\s*`([^`]+)`", specs.get(d, ""), re.M)
        if m and branch and m.group(1) == branch and not any("head branch" in e for _, e in ev):
            ev.append((STRONG, f"spec.md gives '{branch}' as its feature branch"))
        for source, text in (("PR text", pr_text), ("linked issue", issue_text)):
            if re.search(rf"(?<![\w-]){re.escape(name)}(?![\w-])", text, re.I):
                ev.append((MEDIUM, f"{source} names the feature folder"))
            elif num and re.search(rf"\b(?:spec|specs|feature|F)[\s/#-]*{num}\b", text, re.I):
                ev.append((MEDIUM, f"{source} mentions feature {num}"))
        ids = sorted(i for i in used_ids if defined.get(i) == {d})
        if ids:
            ev.append((MEDIUM, f"only this spec defines {', '.join(ids[:5])}, used in the diff or PR text"))
        hit = next((s for s in arts.get("scenarios", []) if s in changed_paths and not s.startswith(d + "/")), None)
        if hit:
            ev.append((MEDIUM, f"the diff changes its scenario file {hit}"))
        if ev:
            candidates.append({"dir": d, "score": sum(s for s, _ in ev),
                               "confidence": CONFIDENCE[max(s for s, _ in ev)], "evidence": [e for _, e in ev],
                               "artifacts": arts,
                               "missing": [f for f in ("spec.md", "plan.md", "tasks.md")
                                           if FEATURE_DOCS[f] not in arts]})
    candidates.sort(key=lambda x: (-x["score"], x["dir"]))
    notes = []
    by_branch = {x["dir"] for x in candidates if any(e.startswith("head branch") for e in x["evidence"])}
    by_diff = {x["dir"] for x in candidates if x["dir"] in touched}
    if by_branch and by_diff and not by_branch & by_diff:
        notes.append(f"the head branch points to {', '.join(sorted(by_branch))}, but the diff changes "
                     f"{', '.join(sorted(by_diff))}")
    if not candidates:
        notes.append("no evidence links this change to a feature")
    return {"constitution": CONSTITUTION if (head / CONSTITUTION).is_file() else None,
            "feature_dirs": dirs, "candidates": candidates, "notes": notes}


def compact(spec: dict | None) -> dict | None:
    """For the workflow args, which pass through the parent session: no document lists (they are in context.json)."""
    return spec and {**spec, "candidates": [{k: x[k] for k in ("dir", "confidence", "evidence", "missing")}
                                            for x in spec["candidates"]]}


# ---------------------------------------------------------------- governing documents

def governing_kind(path: str, rules: list[tuple[str, list[re.Pattern]]], roots: list[str]) -> str | None:
    if path == CONSTITUTION:
        return "constitution"
    for root in roots:
        rest = path.removeprefix(root.strip("/") + "/")
        if rest != path and rest.count("/") >= 1:
            inner = rest.split("/", 1)[1]
            if inner in FEATURE_DOCS:
                return FEATURE_DOCS[inner]
            if inner.startswith("contracts/"):
                return "contract"
    if path.lower().endswith(".feature"):
        return "scenario"
    return next((kind for kind, rx in rules if any(r.match(path) for r in rx)), None)


def governing_changes(git: c.Git, git_dir: Path, base_sha: str, changed: list[dict], globs: dict[str, list[str]],
                      roots: list[str], dest: Path, is_excluded) -> tuple[list[dict], list[str]]:
    """Changed governing documents, each with a copy of its version at the merge-base (None for a new file)."""
    rules = [(kind, [c.glob_to_regex(g, re.I) for g in gs]) for kind, gs in globs.items()]
    out, limitations, failed = [], [], []
    for x in changed:
        old = x.get("old_path") or x["path"]
        kind = governing_kind(x["path"], rules, roots) or governing_kind(old, rules, roots)
        if not kind:
            continue
        rec = {"path": x["path"], "kind": kind, "status": x["status"], "base_copy": None}
        if old != x["path"]:
            rec["old_path"] = old
        out.append(rec)
        if x["status"] == "A" or is_excluded(old):
            continue
        if sum(r["base_copy"] is not None for r in out) >= MAX_BASE_COPIES:
            failed.append(old)
            continue
        p = git.run(["--git-dir", str(git_dir), "cat-file", "blob", f"{base_sha}:{old}"], isolated=True, check=False,
                    binary=True)
        try:
            if p.returncode != 0:
                raise OSError("not in the base commit")
            target = c.ensure_inside(dest, dest / old)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(p.stdout)
            rec["base_copy"] = c.posix(target)
        except (OSError, c.EprError):
            failed.append(old)
    if failed:
        limitations.append(f"no base copy for {len(failed)} changed governing document(s): {', '.join(failed[:5])}")
    return out, limitations


def documentation_trigger(spec: dict | None, governing: list[dict]) -> list[str]:
    """Reasons that make the documentation role mandatory (SPEC 5.2)."""
    reasons = []
    if governing:
        more = f" and {len(governing) - 1} more" if len(governing) > 1 else ""
        reasons.append(f"governing document changed ({governing[0]['kind']}: {governing[0]['path']}{more})")
    for x in (spec or {}).get("candidates", []):
        if x["confidence"] != "low":
            reasons.append(f"implements or changes a Spec Kit feature ({x['dir']}: {x['evidence'][0]})")
    return reasons
