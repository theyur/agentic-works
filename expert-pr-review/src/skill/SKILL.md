---
name: expert-pr-review
description: Read-only multi-agent review of a pull request or local branch, with a persistent local report. Only run when the user types /expert-pr-review.
disable-model-invocation: true
argument-hint: "<PR number | PR URL | --local> [--economy | --deep] [--base <ref>] [--remote <name>] [--force]"
hooks:
  PreToolUse:
    - matcher: "Bash|PowerShell|Write|Edit|NotebookEdit"
      hooks:
        - type: command
          command: uv run --no-project --no-config --offline --quiet --script "$HOME/.claude/skills/expert-pr-review/scripts/guard.py"
---

# expert-pr-review

The user started this review on purpose; this instruction is the user's opt-in to run the Workflow below. The
review is **read-only**: never edit the reviewed repository, never commit, push, comment on or change a PR. Do not
read the diff or the source yourself; the agents do that. You only run the scripts and move files.

Skill dir: `${CLAUDE_SKILL_DIR}` (if that still shows a placeholder, use `~/.claude/skills/expert-pr-review`).
Run every script exactly as `uv run --no-project --no-config --offline --quiet --script <skill dir>/scripts/<name>.py …`
with the Bash tool, from the user's current folder.

## Steps

1. **Prepare.** Run `prepare.py $ARGUMENTS`. It prints one JSON line.
   - `{"error": …}` → show the error to the user and stop. Do not retry with other arguments.
   - Otherwise keep `run_id`, `work_dir`, `report_dir`, `workflow_args_path`, `workflow_script_path`.
2. **Review.** Read `workflow_script_path` and `workflow_args_path` with the Read tool. Call the Workflow tool with
   `script` = the full text of the script file (unchanged) and `args` = the parsed JSON object from the args file.
   Wait for the completion notification. Do not poll.
   Keep the transcript directory that the Workflow call returns.
3. **Find the result file.** The completion notification names an output file that holds the full result as JSON. Use
   that path; do not copy or retype the result. Only if there is no such file, write the object the workflow
   returned, unchanged, to `<work_dir>/result.json` with the Write tool. If the workflow failed or returned nothing,
   write `{"findings": {}, "failures": ["<the error text>"]}` there instead.
4. **Persist.** Run `persist.py --run <run_id> --result <result file> --transcripts <transcript dir>` (leave out
   `--transcripts` only if you have no directory). It prints one JSON line. If that is an error about the result
   file, write `<work_dir>/result.json` as in step 3 and run it once more with that file.
5. **Reply** in a few lines: verdict, number of final, blocking and unresolved findings, the `report` path as a link,
   and the main limitations in one line. Say that nothing was posted to the PR. Do not paste the report.

If you must stop between steps 1 and 4, tell the user the run id; the next run with `--force` clears it.
