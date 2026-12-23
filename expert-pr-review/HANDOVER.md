# Maintainer notes for expert-pr-review

The reviewer is experimental. See the [design](SPEC.md), [installation guide](README.md) and [test commands](CLAUDE.md).
The internal M6 evaluation is still open. Before release, check whether reviewers read the relevant call sites,
verify citations against source lines and compare findings with a baseline on sanitized cases.
Keep real review reports and pilot notes outside the repository.

## Runtime observations

These observations apply to Claude Code 2.1.346 on Windows. Recheck them after runtime upgrades.

| Fact | Consequence |
|---|---|
| A skill instruction can start the Workflow tool with no permission prompt | Start reviews only on explicit user request |
| Workflow `scriptPath` outside the working dir / added dirs is refused | Skill reads its `.js` and passes it inline as `script` |
| `agent({agentType, schema, model, effort})` works with a user-level custom agent | One reviewer agent + role cards |
| `omitClaudeMd: true` removes all CLAUDE.md from the agent; tools limited to `Read, Grep, Glob` (+ `StructuredOutput`) | Keep review agents limited to read tools |
| Agents can read files outside the working dir (e.g. under `~/.claude/…`) without a prompt | Snapshot and role cards can live in the data root / skill dir |
| Agent files created mid-session are picked up without restart | Fast iteration |
| Skill-frontmatter `PreToolUse` hook fires and can deny; it **stays active after the skill ends** | Guard must be marker-gated (E-12) |
| `PreToolUse` hooks in an agent's frontmatter fire for workflow agents too (not documented; probed) | `read_guard.py` can block reads outside the snapshot |
| A changed agent file is loaded at the next turn, not within the same turn | After `install.py`, start the review in a new turn or session |
| `${CLAUDE_SKILL_DIR}` is substituted in the skill body | Use it for script paths |
| Per agent: `<transcript dir>/agent-<id>.meta.json` (agentType, requested model, label, phase) and `agent-<id>.jsonl` (actual `message.model`, `message.usage`) | Stats from files; one message spans several lines → **dedup by `message.id`** |
| Actual effort **is** recorded: `effort` on each assistant line (corrected in M3) | `statistics.json` has requested and actual effort |
| The completion notification names an output file: `{summary, result, …}` as JSON | `persist.py` reads it directly; the parent does not retype the result |
