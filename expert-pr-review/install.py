# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Copy the skill and agent definitions from src/ into ~/.claude (or --dest).

uv run --no-project --no-config --offline --script install.py [--dest <dir>] [--dry-run]
The skill folder is replaced as a whole; agent files are overwritten one by one. The data root is never touched.
"""
from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parent / "src"
SKILL = "expert-pr-review"
IGNORE = shutil.ignore_patterns("__pycache__", "*.pyc", ".pytest_cache")


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dest", default=str(Path.home() / ".claude"))
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    dest = Path(a.dest).resolve()
    skill_dst = dest / "skills" / SKILL
    agents = sorted((SRC / "agents").glob("*.md"))
    print(f"skill  {SRC / 'skill'} -> {skill_dst}")
    for f in agents:
        print(f"agent  {f.name} -> {dest / 'agents' / f.name}")
    if a.dry_run:
        return 0
    if skill_dst.exists():
        shutil.rmtree(skill_dst)
    shutil.copytree(SRC / "skill", skill_dst, ignore=IGNORE)
    (dest / "agents").mkdir(parents=True, exist_ok=True)
    for f in agents:
        shutil.copy2(f, dest / "agents" / f.name)
    print("installed")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
