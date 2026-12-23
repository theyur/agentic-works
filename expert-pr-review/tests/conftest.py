import io
import json
import os
import sys
from contextlib import redirect_stdout
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parent.parent / "src" / "skill" / "scripts"
sys.path.insert(0, str(SCRIPTS))

from fixtures import git, write  # noqa: E402


def run_main(module, argv, cwd=None):
    buf = io.StringIO()
    old = os.getcwd()
    try:
        if cwd:
            os.chdir(cwd)
        with redirect_stdout(buf):
            rc = module.main(argv)
    finally:
        os.chdir(old)
    return rc, json.loads(buf.getvalue().strip().splitlines()[-1])


@pytest.fixture
def epr_home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    cfg = {"data_root": str(tmp_path / "data"), "git": {"allow_file_protocol": True}}
    (home / "config.json").write_text(json.dumps(cfg), encoding="utf-8")
    monkeypatch.setenv("EXPERT_PR_REVIEW_HOME", str(home))
    monkeypatch.setenv("NUGET_PACKAGES", str(tmp_path / "nuget"))  # never the real package cache
    return home


@pytest.fixture
def fixture_repo(tmp_path):
    """upstream (bare, with refs/pull/1/head) + clone checked out on 'feature'."""
    upstream = tmp_path / "upstream.git"
    git("init", "--bare", "-q", str(upstream))
    clone = tmp_path / "clone"
    git("init", "-q", str(clone))
    write(clone / "src" / "calc.py", "def div(a, b):\n    return a / b\n")
    write(clone / "secret-area" / "hidden.py", "X = 1\n")
    write(clone / "README.md", "# demo\n")
    git("add", "-A", cwd=clone)
    git("commit", "-q", "-m", "base", cwd=clone)
    git("remote", "add", "origin", str(upstream), cwd=clone)
    git("push", "-q", "origin", "main", cwd=clone)
    git("checkout", "-q", "-b", "feature", cwd=clone)
    write(clone / "src" / "calc.py", "def div(a, b):\n    if b == 0:\n        return 0\n    return a / b\n")
    write(clone / "secret-area" / "hidden.py", "X = 2\n")
    git("mv", "README.md", "README.rst", cwd=clone)
    git("add", "-A", cwd=clone)
    git("commit", "-q", "-m", "feature", cwd=clone)
    git("push", "-q", "origin", "feature:refs/pull/1/head", cwd=clone)
    git("fetch", "-q", "origin", cwd=clone)
    git("remote", "set-head", "origin", "main", cwd=clone)
    return {"upstream": upstream, "clone": clone, "head": git("rev-parse", "HEAD", cwd=clone),
            "base": git("rev-parse", "main", cwd=clone)}


def write_transcript(folder: Path, agent_id: str, label: str, run_id: str, reads: list[str], failed_reads=()):
    """Two messages; the first spans several lines that repeat its usage, as Claude Code writes them."""
    def use(i, p):
        return {"type": "tool_use", "id": f"t{i}", "name": "Read", "input": {"file_path": p}}

    def asst(mid, out, block):
        return {"type": "assistant", "timestamp": "2026-01-01T00:00:05Z", "effort": "medium",
                "message": {"id": mid, "model": "claude-x", "content": [block],
                            "usage": {"input_tokens": 5, "output_tokens": out, "cache_read_input_tokens": 50,
                                      "cache_creation_input_tokens": 5 if mid == "m1" else 0, "service_tier": "x"}}}
    paths = [*reads, *failed_reads]
    recs = [{"type": "user", "timestamp": "2025-12-31T23:00:00Z", "message": {"content": "relayed user request"}},
            {"type": "user", "timestamp": "2026-01-01T00:00:00Z", "message": {"content": f"Run: {run_id}."}}]
    recs += [asst("m1", 30, use(i, p)) for i, p in enumerate(paths)]
    recs += [{"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": f"t{i}",
                                                       "is_error": i >= len(reads)}]}} for i in range(len(paths))]
    recs.append({**asst("m2", 40, {"type": "text", "text": "done"}), "timestamp": "2026-01-01T00:00:10.5Z"})
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"agent-{agent_id}.jsonl").write_text("\n".join(json.dumps(r) for r in recs) + "\n{half", encoding="utf-8")
    (folder / f"agent-{agent_id}.meta.json").write_text(
        json.dumps({"agentType": "pr-expert-reviewer", "description": label, "model": "sonnet"}), encoding="utf-8")
