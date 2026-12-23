"""The review agents' read guard: workspace and skill folder only, fails closed."""
import io
import json

import pytest

import common as c
import read_guard
from conftest import run_main

ROOT = c.SKILL_DIR.parent.parent


@pytest.fixture
def ws(epr_home, tmp_path):
    w = tmp_path / "data" / "work" / "r1"
    (w / "head" / "src").mkdir(parents=True)
    c.write_json(c.marker_path(), {"run_id": "r1", "started_utc": c.iso(c.utc_now()), "work_dir": c.posix(w)})
    return w


def ask(tool, cwd, **ti):
    return read_guard.decide({"tool_name": tool, "tool_input": ti, "cwd": str(cwd)}, c.load_config())


def test_allowed_inside(ws, tmp_path):
    w = c.posix(ws)
    assert ask("Read", tmp_path, file_path=f"{w}/head/src/a.cs") is None
    assert ask("Read", tmp_path, file_path=str(ws / "diff.patch")) is None  # backslashes
    assert ask("Read", tmp_path, file_path=c.posix(c.SKILL_DIR / "references" / "judge.md")) is None
    assert ask("Grep", tmp_path, pattern="x", path=f"{w}/head") is None
    assert ask("Grep", tmp_path, pattern="../../etc", path=f"{w}/head") is None  # a regex, not a path
    assert ask("Glob", tmp_path, pattern="**/*.{cs,md}", path=f"{w}/head") is None
    assert ask("Glob", tmp_path, pattern=f"{w}/head/**/*.cs") is None
    assert ask("Grep", ws / "head", pattern="x", path="src") is None  # relative to the cwd


def test_denied_outside(ws, tmp_path):
    w, repo = c.posix(ws), tmp_path / "repo"
    for ti in ({"file_path": str(repo / ".git" / "logs" / "HEAD")}, {"file_path": f"{w}/../r2/secret"}, {},
               {"file_path": f"{w}-other/x"}, {"file_path": "~/.claude/settings.json"}, {"file_path": "README.md"}):
        assert ask("Read", repo, **ti), ti
    assert "outside" in ask("Grep", repo, pattern="x", path=c.posix(repo))
    assert "no path" in ask("Grep", repo, pattern="x")
    assert "no path" in ask("Glob", repo, pattern="**/*.cs")
    for p in ("../**", "head/../../x/*", "a\\..\\..\\*", "{..,head}/**", f"{c.posix(repo)}/**", "C:/**", "/**", "~/*",
              "{C:/x,y}/**"):
        assert ask("Glob", repo, pattern=p, path=f"{w}/head"), p


def test_link_out_of_the_workspace_is_outside(ws, tmp_path):
    target = tmp_path / "private"
    target.mkdir()
    try:
        (ws / "head" / "link").symlink_to(target, target_is_directory=True)
    except OSError:
        pytest.skip("no right to create symlinks")
    assert ask("Read", tmp_path, file_path=c.posix(ws) + "/head/link/x")


def test_fails_closed(ws, tmp_path, monkeypatch):
    assert "not expected" in ask("Bash", tmp_path, command="ls")
    for text in ("", "not json", "[]", json.dumps({"tool_name": "Read", "tool_input": {"file_path": "x\0y"}})):
        monkeypatch.setattr("sys.stdin", io.StringIO(text))

        class Mod:
            main = staticmethod(lambda argv: read_guard.main())
        _, out = run_main(Mod, [])
        assert out["hookSpecificOutput"]["permissionDecision"] == "deny", text
    c.marker_path().unlink()
    assert ask("Read", tmp_path, file_path=c.posix(ws) + "/diff.patch") == "no review run is active"
    c.write_json(c.marker_path(), {"run_id": "r1", "started_utc": "2020-01-01T00:00:00Z", "work_dir": c.posix(ws)})
    assert ask("Read", tmp_path, file_path=c.posix(ws) + "/diff.patch") == "no review run is active"


def test_every_agent_declares_the_guard():
    agents = sorted((ROOT / "src" / "agents").glob("*.md"))
    assert len(agents) == 3
    for f in agents:
        front = f.read_text(encoding="utf-8").split("---")[1]
        assert 'matcher: "Read|Grep|Glob"' in front and "scripts/read_guard.py" in front, f.name
