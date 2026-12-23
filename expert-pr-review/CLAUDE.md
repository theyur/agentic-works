# expert-pr-review

Source repo for the `expert-pr-review` Claude Code skill and its agents. Design: `SPEC.md` (wins over the brief
`../../adaptive-pr-review-idea.md`). Session hand-over: `HANDOVER.md`.
Paths and commands here are relative to this folder, not to the repo root.

## Rules

- Helper scripts: Python, **standard library only**. `python` is not on PATH; run with
  `uv run --no-project --no-config --offline --script <file>`.
- Tests: `uv run --no-project --no-config --offline --python 3.14 --with pytest pytest -q --tb=short -p no:cacheprovider tests`
  (also pass on `--python 3.11`; pytest is the only third-party package, test-time only). Tests isolate config and
  data via `EXPERT_PR_REVIEW_HOME`.
- Layout: `src/skill/` → `~/.claude/skills/expert-pr-review/`, `src/agents/*.md` → `~/.claude/agents/`, copied by
  `install.py` (`uv run --no-project --no-config --offline --script install.py`). Edit in `src/`, then reinstall.
- All machine files are JSON, not YAML.
- Never write into a reviewed repo or the caller's checkout. Every write goes to the data root or a temp dir.
- Every git call against a reviewed repo: `-c core.hooksPath=<empty dir> -c core.fsmonitor=false
  -c protocol.file.allow=never`; LFS/filters off when materialising trees.
- Nothing is ever posted to a PR or pushed anywhere by the skill.
- Install target is `~/.claude` (method: open point O-1 in `SPEC.md`).
