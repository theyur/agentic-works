# Hand-over — expert-pr-review (2026-12-15)

Start here in the new Claude project. Read in this order:

1. `SPEC.md` (this folder) — the agreed design. It wins over the brief where they differ.
2. `../../adaptive-pr-review-idea.md` — the original brief (motivation, role duties, judge duties, experiment plan).

## State

| Item | State |
|---|---|
| Design | Agreed with the user; `SPEC.md` written, not yet reviewed line by line by the user |
| Implementation | **M1–M4 done**, with real runs on spec-kit-ac (PRs 37 and 29) and peremova (three `--local` runs; in the third the read guard hindered nobody and all 7 required documents were opened). **M5 done** (2026-12-16): fixture repos through the whole chain (`tests/test_chain.py`, `tests/fixtures.py`), 166 tests. Real agents gave the expected answer on all eight fixture repos, including an unexplained weakening of a constitution rule (blocks) and an explained one (question). It exposed faults in snapshot and diff, now fixed: filters from the repo's `.git/config` ran, `.gitattributes` could hide a diff, `diff.noprefix` and unusual file names hid changed lines from the routing rules. Next: **M6** |
| Source repo | This folder in the `agentic-works` git repo (O-1 settled: `install.py` copies `src/` into `~/.claude`) |
| Spike files | Deleted |
| Not yet verified | In a real run: escalation and judge pass 2 (tested with scripted agents only) |
| M6 pilot | Run 1 (vram_monitor PR 7, by URL): 4 true but minor findings, 1 useful; **missed** a real bug in `SamplerService.RunAsync` (settings are never applied when cycles overrun the interval). Run 2 (agentic-engineering-course-exam PR 51): 0 findings, judged right. In both runs reviewers left focus items unread. Tuned in 0.6.0: `focus_results`, `escalation_decision`, planner names the code that uses a changed limit. Run 3 (vram_monitor PR 7 again, 0.6.0): found the bug run 1 missed; 4 of 6 findings useful. One finding cited a `diff.patch` line number as a file line; since 0.6.1 `persist.py` removes lines past the end of a file and says so (a wrong line inside the file still gets through). Run 4 (agentic-engineering-course-public PR 9, 0.6.1): 5 true findings, 2 useful; missed that `check_setup.py` does not look for `.env` in parent folders; a problem was left in a focus note, so since 0.6.2 the judge gets all notes and reviewers are told to raise a candidate. Run 5 (a larger .NET PR, 0.6.2): 34 findings, 19 useful; another review of the same commit that could build and run the code was stronger: of its 40 findings the skill caught 17, partly 6, missed 17, mostly because the behaviour of a referenced package was not visible. Since 0.7.0 `packages.py` gives reviewers and judge the XML docs of referenced NuGet packages from the local cache (174 tests; not yet tried with real agents). Open: go/no-go; the planner did not always name the file that uses a changed limit. Next: the same PR again, then one unseen PR |
| Notes for M6 | reliability fires on `retry`/`timeout` in test files (spec-kit-ac PR 33); many mandatory roles can exceed the cap of 4; findings vary between runs on the same commit; 7 of 8 findings of the third peremova run came from documentation; Sonnet needs a second try for valid structured output in 18 of 44 agents (Opus 0 of 25), about 10 s and 1,600 output tokens each, nothing lost: where the full text is known (4 cases), 3 were a complete result followed by stray characters (`}` twice, `,,0}` once) and 1 was malformed in the middle; checked with 24 trials of the real reviewer prompt. An instruction to write nothing after the last `}` did not stop it (1 of 8, against 2 of 12 without), so it was not added. Leave it: Claude Code checks the JSON before our code sees it, and the retry works; `README.md` from SPEC §3 is missing |
| Known limit | On Windows a repo with a file name Windows cannot store (`aux.py`, `a:b`) stops in `prepare.py` with git's error |

## User decisions (in SPEC §1, listed here for quick context)

- Name `expert-pr-review` (pattern `{descriptor}-pr-review`; plain English for non-native speakers).
- General purpose; Spec Kit / Spec Kit AC awareness for documentation consistency.
- Helper scripts in Python via `uv`, standard library only.
- Workflow-tool orchestration; reviewers read-only; nothing posted to PRs.

## Spike facts (Claude Code 2.1.346, Windows) — verified, not just documented

| Fact | Consequence |
|---|---|
| A skill instruction can start the Workflow tool with no permission prompt | E-03 holds |
| Workflow `scriptPath` outside the working dir / added dirs is refused | Skill reads its `.js` and passes it inline as `script` |
| `agent({agentType, schema, model, effort})` works with a user-level custom agent | One reviewer agent + role cards |
| `omitClaudeMd: true` removes all CLAUDE.md from the agent; tools limited to `Read, Grep, Glob` (+ `StructuredOutput`) | Hard read-only; ~16k vs ~142k cache tokens for the same probe |
| Agents can read files outside the working dir (e.g. under `~/.claude/…`) without a prompt | Snapshot and role cards can live in the data root / skill dir |
| Agent files created mid-session are picked up without restart | Fast iteration |
| Skill-frontmatter `PreToolUse` hook fires and can deny; it **stays active after the skill ends** | Guard must be marker-gated (E-12) |
| `PreToolUse` hooks in an agent's frontmatter fire for workflow agents too (not documented; probed) | `read_guard.py` can block reads outside the snapshot |
| A changed agent file is loaded at the next turn, not within the same turn | After `install.py`, start the review in a new turn or session |
| `${CLAUDE_SKILL_DIR}` is substituted in the skill body | Use it for script paths |
| Per agent: `<transcript dir>/agent-<id>.meta.json` (agentType, requested model, label, phase) and `agent-<id>.jsonl` (actual `message.model`, `message.usage`) | Stats from files; one message spans several lines → **dedup by `message.id`** |
| Actual effort **is** recorded: `effort` on each assistant line (corrected in M3) | `statistics.json` has requested and actual effort |
| The completion notification names an output file: `{summary, result, …}` as JSON | `persist.py` reads it directly; the parent does not retype the result |

## Environment notes

- `python` is not on PATH; uv manages CPython 3.14 and 3.11. Run scripts with
  `uv run --no-project --no-config --offline --script <file>`; start time ~110–250 ms.
- Node 24, pwsh 7.6, git 2.56, gh 2.103 are installed.
- User settings export OTel to `localhost:4317`, but no collector normally runs; do not depend on it.
- Built-in `/code-review` (alias `/review`) and another skill `pr-review` exist; the chosen name avoids both.

## Suggested first steps in the new project

1. `git init` this folder; add a short `CLAUDE.md` (scripts stdlib-only, run via uv flags above; tests with
   `uv run --with pytest`; never write into a reviewed repo).
2. Ask the user to review `SPEC.md`; settle O-1 (install method).
3. Implement M1, then delete the spike files.
