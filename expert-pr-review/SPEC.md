# expert-pr-review — Design Spec (MVP)

**Status:** Draft for review, 2026-12-15. Supersedes nothing; builds on the idea brief `adaptive-pr-review-idea.md`.
**Runtime verified on:** Claude Code 2.1.346 (Windows), uv 0.11.26, git 2.56, gh 2.103.

The brief stays the source for motivation, role responsibilities (§5), adjudication duties (§6), Spec Kit duties (§7),
report sections (§10) and the experiment plan (§11). This spec defines **only what is decided or changed** and how it is
built. Where they differ, this spec wins.

---

## 1. Decisions

| ID | Decision | Reason |
|---|---|---|
| E-01 | Name: skill `expert-pr-review`; agents `pr-expert-planner`, `pr-expert-reviewer`, `pr-expert-judge`. | Plain words; no clash with `/code-review`, `/review` or `pr-review`. |
| E-02 | General purpose. No company profile. Spec Kit / Spec Kit AC awareness is optional discovery. | User decision. |
| E-03 | Orchestration: the skill calls the **Workflow tool** with the script passed **inline** (`script`), read from the skill folder. | Spike: schema-validated output, per-call model and effort, routing in code. `scriptPath` outside the working dir is refused. |
| E-04 | Three agent definitions; the ten roles are **role cards** (Markdown) read by the one reviewer agent. | Same tool policy for every role; less drift. |
| E-05 | All review agents: `tools: Read, Grep, Glob`, `omitClaudeMd: true`. | Hard read-only; no leak of the caller's CLAUDE.md; ~8× fewer tokens (spike). |
| E-06 | Snapshot: bare mirror per repo + materialise the head tree into a temp run workspace with `read-tree` + `checkout-index` (not `git archive`). | Never touches the user's checkout; runs no hooks; `export-ignore` in a PR cannot hide files. |
| E-07 | Local mode: committed changes only; base = merge-base with the remote default branch; `--base <ref>` overrides. Exact range is reported. | Brief §2 default. |
| E-08 | Helper scripts: Python, standard library only, run as `uv run --no-project --no-config --offline --script`. | Flags ignore the reviewed repo's Python/uv config and never use the network. |
| E-09 | All machine files are **JSON**, not YAML (config, plan, feedback). | No third-party package needed (E-08). |
| E-10 | Token and model statistics come from the workflow transcripts (`agent-*.meta.json`, `agent-*.jsonl`), deduplicated by message id. OTel is optional, not used. | Spike: requested model, actual model and usage are there. |
| E-11 | The final verdict is **computed in code** from adjudicated findings (§7.4); the judge's own verdict is stored next to it. | Consistent, no overclaiming. |
| E-12 | Guard hook is active **only while a run is in progress** (marker file), and denies only listed actions. | Spike: skill hooks stay on after the skill ends; an allowlist would break the user's later work. |
| E-13 | Outside inputs in MVP: PR metadata and CI check status via `gh` only. No SonarQube / Greptile. | Fewer services see review context. |
| E-14 | `disable-model-invocation: true`. Only the user starts a review. | Cost control. |
| E-15 | Per-repo `exclude_paths` in the user config: excluded from snapshot, diff and review; listed as a limitation. | Some repos forbid agents to read some paths (e.g. isolated acceptance-test code). |
| E-16 | The planner does not pick models. It flags a role `hard` (or rule §4.3 does); the mode table (§5.1) maps roles and the judge to model and effort. Changes brief §4 ("suggested model/effort per agent", "selected adjudicator model"). | Cost stays predictable; the planner cannot raise its own budget. |

## 2. Invocation

```text
/expert-pr-review <target> [--economy | --deep] [--base <ref>] [--remote <name>]
  <target> = 142 | https://<host>/<owner>/<repo>/pull/142 | --local
```

| Target | Repo | Head | Base |
|---|---|---|---|
| `142` | URL of `--remote` (default `origin`) of the current folder's repo | `refs/pull/142/head` at fetch time | merge-base of head and the PR base branch |
| URL | from the URL; current folder ignored | same | same |
| `--local` | current folder's repo | `HEAD` commit | merge-base of `HEAD` and `<remote>/HEAD`, or `--base` |

- Uncommitted changes are never reviewed. If any exist in local mode, the report says so.
- A PR that is closed or merged is still reviewed at its head SHA; the report states the PR state. Its base is the
  `baseRefOid` GitHub recorded (the base branch may already contain the head).
- Unresolvable target, missing auth, or fetch failure → stop with a clear message; nothing is written except a
  `failed` run record (§8.3).

## 3. File layout

```text
~/.claude/
  skills/expert-pr-review/
    SKILL.md                      # orchestration steps for the parent session
    README.md                     # install, prerequisites (uv python install 3.12), usage
    config.default.json           # defaults; never edited by the user
    workflow/review.workflow.js   # passed inline to Workflow
    scripts/
      common.py                   # shared helpers (imported; same folder)
      prepare.py                  # target, snapshot, context, run record
      guard.py                    # PreToolUse hook of the skill (parent session)
      read_guard.py               # PreToolUse hook of the review agents (§9)
      persist.py                  # validate, write artifacts, clean up
      packages.py                 # XML docs of referenced NuGet packages from the local cache (§4.2)
      speckit.py                  # Spec Kit discovery, base copies of governing docs (§6)
      adjudicate.py               # candidate/disposition consistency rules, verdict (§7.3, §7.4)
      report.py                   # render review.md
      stats.py                    # transcript usage → statistics.json (called by persist.py)
    references/
      roles/<role>.md             # 10 role cards (brief §5 table + focus rules)
      planner.md                  # planner instructions and routing guidance
      judge.md                    # judge instructions (brief §6)
      speckit.md                  # Spec Kit artifact meanings (brief §7)
      routing.json                # deterministic mandatory triggers (§5.2)
    schemas/*.schema.json         # §7
  agents/
    pr-expert-planner.md
    pr-expert-reviewer.md
    pr-expert-judge.md
  expert-pr-review/               # data root (configurable), separate from definitions
    config.json                   # optional user overrides (merged over defaults)
    active-run.json               # guard marker, exists only during a run
    cache/<host>/<owner>/<repo>.git        # bare mirror, kept
    work/<run-id>/                # run workspace, deleted at the end
    reports/<host>/<owner>/<repo>/<pr-N | local-<branch>>/<run-id>/
```

Source development: a personal git repo (outside every reviewed repo) with `install.py` that copies the skill and agent
files into `~/.claude`. Open point O-1.

## 4. Run flow

```mermaid
flowchart TD
  A[SKILL: uv run prepare.py ARGS] -->|workflow-args.json| B[SKILL: Read review.workflow.js, call Workflow inline]
  B --> P[planner] --> R[JS routing: mandatory ∪ planned, caps]
  R --> V[reviewers in parallel] --> J[judge]
  J --> E{escalation requested and allowed?}
  E -->|yes| V2[one reviewer] --> J2[judge pass 2: new candidates only]
  E -->|no| X[return result]
  J2 --> X
  X --> S[SKILL: Write result.json to run workspace]
  S --> T[SKILL: uv run persist.py] --> U[chat: verdict + report path]
```

### 4.1 Skill steps (SKILL.md)

1. Run `prepare.py "$ARGUMENTS"`. It prints one JSON line: `{run_id, work_dir, report_dir, workflow_args_path}` or
   `{error}`. On error: show it and stop.
2. Read `workflow/review.workflow.js` and the `workflow-args.json`; call Workflow with `script` = file text and
   `args` = the JSON object. The skill text states that this instruction is the user's opt-in.
3. Wait for completion. The completion notification names an output file with the full result (`{result: …}`); use
   it as it is. Fallback: write the returned object to `<work_dir>/result.json` (Write tool). Note the transcript dir
   from the Workflow result.
4. Run `persist.py --run <run_id> --result <result file> --transcripts <dir>`. A result with another `run_id` is
   refused.
5. Reply in chat: verdict, counts, `review.md` path, limitations in one line. Nothing is posted anywhere.

The parent never reads the diff or source itself; it only moves files and calls the scripts.

### 4.2 prepare.py

1. Parse arguments (`shlex`), load config (defaults ⊕ user), resolve target and repo identity (§8.1).
2. Write `active-run.json` `{run_id, session_id?, started_utc, data_root}` (guard on).
3. Mirror: `git init --bare` once; `git fetch --no-tags --prune <url> +refs/pull/N/head:refs/epr/pr-N/head
   +refs/heads/<base>:refs/epr/base/<base>` (local mode: no mirror; use the local repo's object store read-only).
   Every git call: `-c core.hooksPath=<empty dir> -c core.fsmonitor=false -c protocol.file.allow=never`.
4. Pin SHAs: head, base tip, merge-base. All later steps use SHAs only.
5. Materialise head into `work/<run-id>/head/`: temp `GIT_INDEX_FILE`, `read-tree <head>`, `checkout-index -a
   --prefix=…` with filters off: attributes come from the empty tree (`GIT_ATTR_SOURCE`), and every filter in the
   repo's own `.git/config` (git-crypt, LFS) is blanked. Files are the stored bytes: no decryption, no line-ending or
   `ident` rewriting, no `export-ignore`.
   LFS pointer files stay pointers; noted as a limitation if any exist. `exclude_paths` are deleted afterwards.
6. `diff.patch`: `git diff --find-renames <merge-base> <head>` minus `exclude_paths`; `changed.json`: path, status,
   added/removed lines, language (by extension). The same empty attributes apply, so `-diff` in `.gitattributes`
   cannot hide a change, and the format is fixed by options, so `diff.*` settings of the repo do not matter.
7. Base copies of governing docs (§6) that the PR changes → `work/<run-id>/base-docs/`. Governing docs: constitution,
   feature documents, `.feature` files, and `governing_globs` in the config (project rules, ADRs, architecture and
   design docs; a repo can add its own under `repos.<id>.governing_globs`).
8. PR metadata via `gh pr view --repo <host/owner/repo> N --json title,body,author,state,baseRefName,headRefOid,
   closingIssuesReferences,labels`; CI via `gh pr checks` / `gh api repos/…/commits/<head>/check-runs`. Each CI
   result is marked `matches_head: true|false`. Missing gh or auth → `ci: null` + limitation.
   Commit messages of the range (newest 30, shortened) go to `context.json` as `commits`; in local mode they are the
   only place where the author can explain a change.
9. Repo context index (paths only, not content): README, CONTRIBUTING, CLAUDE.md, AGENTS.md, `docs/adr*`,
   `docs/architecture*`, analyzer configs (`.editorconfig`, `Directory.Build.props`, `.eslintrc*`, …).
10. Spec Kit discovery (§6) → candidates with evidence.
11. Package docs (`packages.py`): the XML docs of the NuGet packages named in project and props files, copied from the
    local cache (`NUGET_PACKAGES`, else `~/.nuget/packages`) to `work/<run-id>/packages/<id>/<version>/`. Reviewers and
    judge get the path. Exact referenced version only; nothing is restored, downloaded or run; IDs and versions from the
    repo cannot lead out of the cache. A package missing from the cache is a limitation. Reason: in M6 pilot run 5 most
    serious misses depended on a referenced library. Not covered: transitive packages, versions from MSBuild properties,
    other ecosystems, and behaviour the docs do not mention.
12. Mandatory roles from `routing.json` (§5.2).
13. Write `context.json`, `workflow-args.json`, and the run record (`metadata.json`, status `running`).

### 4.3 Workflow script (review.workflow.js)

- Input `args`: run_id, paths (context, diff, head, base-docs, role cards, references), mode, mode table (§5.1),
  mandatory roles with trigger reasons, role catalogue, schemas.
- **Plan**: `agent(…, {agentType: 'pr-expert-planner', schema: PLAN, model, effort})`. Null → fallback plan =
  mandatory roles + correctness, `planner_failed: true`.
- **Route (JS, deterministic)**: selected = mandatory ∪ planner picks (unknown roles dropped and logged); order by
  mandatory first, then planner priority; trim to the mode cap **without dropping mandatory roles**; record every
  drop with reason; set per-role model/effort from the mode table (`hard: true` only within the mode's hard-role cap).
  If the planner flags no selected role `hard` and the risk is not `low` (or the planner failed), the role with the best
  planner priority becomes hard by rule; `hard_reason` records `planner` or `rule: risk …`. Reason: two M2/M3 runs on
  the same PR got different flags, and the run without one missed a confirmed bug.
- **Review**: `parallel` over selected roles: `agent(prompt(role), {agentType: 'pr-expert-reviewer', schema:
  FINDINGS, model, effort, label: role})`. The prompt names the role card path, focus list and input paths.
  Candidate IDs are prefixed in JS (`COR-001`, `REL-001`, …), not trusted from the model.
  Focus items are numbered; the reviewer reports each one in `focus_results`, and JS counts an item it does not mention as
  open (`not-reported`). The judge gets every item with its note (a reviewer once left a real problem in a note). Open items of **mandatory** roles go to the judge, who must decide on each one
  (`escalation_decision`). `persist.py` lists them as limitations and lowers `full` coverage to `partial`. The status is
  the reviewer's own word, not checked against its tool calls. Reason: in M6 pilot run 1 the reliability role never
  opened the file its focus was about, the judge noted the gap without escalating, and a real bug was missed.
- **Judge**: one call with all candidates inline (JSON) + paths + coverage (which roles ran, failed, were dropped).
  Barrier is required for dedup. Null → status `partial`, candidates kept as `unresolved`. Skipped when no reviewer
  returned a result (verdict `inconclusive`).
- **Escalation**: if `escalation_request` names a catalogue role, `escalations < max_escalations[mode]`: run one
  reviewer for it (role card + the judge's focus text), then judge pass 2 over the new candidates and the pass-1
  dispositions it affects. Otherwise record `escalation: {requested, allowed: false, reason}`. The escalation
  reviewer gets the hard model if the mode's hard-role cap has room left, else the reviewer model. Its IDs are
  `REL-E01`, …. Pass 2 is skipped when there is no new candidate and nothing is `unresolved`.
- **Return** `{run_id, plan, routing, findings: {role: result|null}, judge_status (ok|failed|skipped), adjudication,
  adjudication2?, escalation, focus: {role: [{item, focus, status, note}]}, calls[{label, role, agent_type, model,
  effort}], failures}`.
- `log()` every drop, fallback and null — no silent caps.

### 4.4 persist.py

1. Validate `result.json` against the schemas (small hand-written validator in `common.py`; required keys, enums,
   types). Invalid parts → stored as-is under `invalid/`, run status `partial`. A cited line past the end of its file
   (seen: line numbers of `diff.patch`) is removed and listed as a limitation; the finding stays.
2. Write each artifact (§8.2) atomically (temp file + `os.replace`) into the run dir that prepare created;
   `metadata.json` is written **last**, and its status is the completion signal.
3. Compute the verdict (§7.4); render `review.md` (brief §10 sections).
4. `stats.py`: per agent from transcripts → `statistics.json` (§8.4).
5. Create `feedback/<run-id>.json` template (all final IDs `unassessed`) if absent.
6. Update `latest.json` (write temp + `os.replace`) for status `complete` or `partial`.
7. Delete `work/<run-id>/` and `active-run.json` (guard off). Print `{status, verdict, report}`.

If the skill stops between steps, `active-run.json` expires after `guard.max_run_hours` (default 3) and the next
`prepare.py` marks the orphaned run `failed` and deletes its workspace.

## 5. Modes, routing and budgets

### 5.1 Mode table (defaults in `config.default.json`)

| | economy | standard (default) | deep |
|---|---|---|---|
| Planner | sonnet, low | sonnet, medium | sonnet, medium |
| Max reviewers (mandatory may exceed) | 2 | 4 | 6 |
| Reviewer | sonnet, low | sonnet, medium | sonnet, medium |
| Hard role (planner flag) | — | opus, medium, max 1 | opus, high, max 3 |
| Judge | sonnet, medium | opus, high | `fable` if `allow_fable: true`, else opus, xhigh |
| Escalations | 0 | 1 | 1 |

- Model and effort are always set explicitly per call (never inherited from the session).
- Agent `maxTurns` (frontmatter): planner 15, reviewer 30, judge 40. A capped agent returns a partial result → its
  coverage is marked `truncated`.
- Hard limits: reviewer count, escalation count, `maxTurns`. A token budget is soft (report only); a "+Nk" budget
  typed by the user is honoured as a hard ceiling by the Workflow runtime.
- If mandatory roles exceed the cap, they all run; `routing.cap_exceeded: true` is reported. Economy never skips a
  mandatory role; it only uses cheaper models.

### 5.2 Mandatory triggers (`routing.json`)

Deterministic rules on changed paths and the added/removed lines of the diff. Each rule: `{role, reason,
any_path_glob[], any_path_not_glob[], any_diff_regex[]}`; globs are case-insensitive. A top-level `doc_globs`
list (Markdown, `docs/**`, images, issue/PR templates, changelog) is never matched by diff regexes and always counts
as "not code" for `any_path_not_glob`. Initial set (to tune in the pilot):

| Role | Examples of triggers |
|---|---|
| security | `auth`, `token`, `secret`, `password`, `crypto`, `[Authorize]`, `AllowAnonymous`, CORS, SQL string building, deserialisation of external input |
| reliability | `async`/`await` changes with `CancellationToken`, `lock`, `SemaphoreSlim`, `Channel`, `Task.Run`, retry/backoff, socket/connection lifecycle |
| data-integrity | migrations, `*.sql`, `DbContext`, transactions, `SaveChanges` |
| integration | OpenAPI/proto/Avro/JSON schema files, message contracts, HTTP clients, public API surface |
| operability | `appsettings*.json`, Dockerfile, CI/CD YAML, Helm/Bicep/Terraform, logging/metrics/health code |
| documentation | Spec Kit feature implemented or governing docs changed (§6) |
| correctness | any non-doc code change |

The planner may add roles; it may not remove a mandatory one. Its reasons for omitting plausible roles are recorded.
The documentation trigger is computed in `speckit.py`, not in `routing.json`. All ten role cards exist since M4; if one
is missing, the mandatory role is recorded in `routing.unavailable`, is a limitation, and makes the verdict
`inconclusive`. PR text is not used for triggers (it is untrusted and the planner reads it).

## 6. Spec Kit awareness

- **Detect:** `.specify/` folder, `specs/*/spec.md`, or paths set in user config `repos.<id>.speckit.paths`.
- **Feature candidates** (prepare.py, deterministic), each with evidence and a score: feature dir touched by the diff
  (strong); head branch name equal to or prefixed with a feature dir name (`NNN-slug`), or given as `Feature Branch`
  in `spec.md` (strong); feature dir or number named in PR title/body or linked issue (medium); requirement IDs from
  the diff or PR text that **only one** `spec.md` defines (medium; IDs restart at `FR-001` in every feature); a changed
  `.feature` file linked by number or `ac/features.lock` (medium); branch with the same number but another name (weak).
  A branch and a diff that point to different features give a note. The current local branch is **not** used for PR targets.
- **Required reading:** the documentation role gets a list in code: the Spec Kit guide, constitution, `spec.md` of each
  confirmed feature, and base copy and head version of each changed governing doc. `persist.py` compares it with the
  transcript: unread files are a limitation and in `statistics.json` (`required_unread`), and `full` coverage becomes
  `partial`. Reason: the first M4 run opened none of them although the prompt named them.
- **Planner** confirms 0..n features with `association_confidence`; ambiguous → limitation + question, never a guess.
  Code drops folders that do not exist. If the planner failed, only strong candidates are used.
- The confirmed features and changed governing docs go to documentation, testing, architecture, correctness and the
  judge. Document lists stay in `context.json` (the workflow args pass through the parent session).
- **Artifacts** given to the documentation role (paths in head; base copies when changed): constitution, `spec.md`,
  `plan.md`, `tasks.md`, `contracts/`, `data-model.md`, `acceptance.md`, related `.feature` files, ADRs.
- **Base vs head:** for each changed governing doc, the reviewer gets both versions; a weakened rule used to justify
  the PR's own code is a finding. For a MUST rule of the constitution: `policy-violation`/high (blocking) when nothing
  explains the change, `question` when the PR text, a commit message or the document says what changed and why. For
  other documents: `question` when unexplained, else none. (Was `question` in every case; changed after the
  `weakened-rule` fixture run, where only the unchanged spec made the verdict blocking.)
- Spec Kit is never invoked; no file of the reviewed repo is changed.

## 7. Schemas (summary; full JSON Schema in `schemas/`)

### 7.1 Plan

`summary, risk (low|medium|high|critical), risk_rationale, components[], features[{dir, association_confidence,
evidence[]}], roles[{role, focus[], hard: bool, priority}], omitted[{role, reason}], uncertainties[],
suggested_escalation?`

### 7.2 Reviewer result

`role, inspected[] (paths), coverage (full|partial|truncated), uncertainties[], missing_evidence[],
focus_results[{item, status (done|partly|not-done), note}], candidates[{local_id, category, severity, confidence, location{path, line?, end_line?, snapshot: head|base},
claim, trigger, impact, evidence[{path, line?, note}], assumptions[], pre_existing (no|worsened|exposed),
suggestion}]`

### 7.3 Adjudication

`dispositions[{candidate_id, disposition (accepted|rejected|merged|reclassified|unresolved), reason, merged_into?}],
final_findings[{id, from[] (candidate IDs), category, severity, confidence, location, claim, trigger, impact,
evidence[], recommendation}], coverage_gaps[], escalation_decision, escalation_request?{role, focus, reason}, judge_verdict,
limitations[]`

Consistency rules in code (`adjudicate.py`); each breach is a limitation, nothing is silently accepted or lost:
- A candidate without a disposition, with contradictory ones, kept without a final finding, or merged into a candidate
  that was not kept → `unresolved`.
- A final finding without a known candidate, or whose candidates were all not kept → not counted.
- Final IDs (`F-001`, …) are assigned in code, blocking first, then by severity.
- Pass 2 overrides pass 1 per candidate it names; a pass-1 finding that shares such a candidate is replaced.

### 7.4 Enums and verdict

- **Category:** defect, policy-violation, risk, recommendation, question.
- **Severity:** critical, high, medium, low, info. **Confidence:** high, medium, low. Independent of each other.
- **Blocking finding:** final, category defect or policy-violation, severity critical or high, confidence high or
  medium.
- **Verdict (code):**
  1. `inconclusive` — snapshot partial, judge failed, or a mandatory role failed/truncated.
  2. `changes-recommended` — at least one blocking finding.
  3. `inconclusive` — an `unresolved` candidate would be blocking if it were confirmed.
  4. `no-blocking-findings` — otherwise.
- Never "approved". The report says what was not checked.

## 8. Storage

### 8.1 Identity and slugs

- Repo identity from the remote URL: lower-case host, owner, repo; HTTPS and SSH forms give the same identity;
  credentials and `.git` suffix removed.
- No remote (local only): `local/<folder-name>-<sha256(abs path)[:8]>`.
- Path segments: `[A-Za-z0-9._-]` only, other chars → `-`; Windows reserved names (`CON`, `NUL`, `COM1`…) get a `_`
  suffix; max 60 chars + 8-char hash if cut; `..` rejected. Every write path is resolved and checked to be inside
  the data root.
- Run id: `YYYYMMDDTHHMMSSZ-<head sha7>-NN` (NN = first free number). Run dirs are never overwritten.

### 8.2 Artifacts (per run)

As brief §9, with JSON: `metadata.json`, `review-plan.json`, `routing.json`, `findings/<role>[-esc].json`,
`adjudication.json`, `review.md`, `statistics.json`; plus `latest.json` per PR and `feedback/<run-id>.json`.
Not stored: diffs, source files, transcripts, hidden reasoning, secrets. Findings hold paths, lines and short claims;
no code excerpts longer than one line.

### 8.3 Run status

`running` → `complete` (all planned stages ran) | `partial` (report written, something failed) | `failed`
(no report; only `metadata.json` with the error). `metadata.json` holds skill version, config hash, schema version.

### 8.4 Statistics

Per agent: label, role, agent type, requested model and effort, actual model(s), input / output / cache-read /
cache-write tokens (deduplicated by message id), turns, tool uses, duration; totals; elapsed time from prepare to
persist; counts proposed / accepted / rejected / merged / reclassified / unresolved, unique contribution per role.
Parent-session tokens and cost: `null` (not reliably attributable). Actual effort: from the transcript's `effort`
field (seen in 2.1.346), `null` if absent. Only transcripts that contain the run id are counted.
Per reviewer, `inspected_unverified[]`: paths in its `inspected` list with no matching Read call in its transcript
(M1 pilot: a reviewer claimed files it saw only in the diff).

## 9. Safety

| Risk | Control | Hard or soft |
|---|---|---|
| Agent edits, posts or runs code | Review agents have Read/Grep/Glob only | Hard |
| Parent posts or pushes during a run | `guard.py` while `active-run.json` exists: deny `git push`, `git commit`, `git merge`, `git rebase`, `git reset`, `git checkout`, `git switch`, `git stash`, `git tag`, `gh pr comment/review/merge/close/edit/ready`, `gh issue comment`, `gh api` with `-X/--method` ≠ GET or with `-f/-F/--input`; deny Write/Edit outside the data root | Hard for listed commands; parent may still try others (soft) |
| Repo code runs | No build/test; git hooks off; filters off for snapshot and diff; uv ignores repo config. In local mode one `git status` runs in the user's checkout with the user's own git settings | Hard |
| Prompt injection in PR, docs, CI logs | All repo and PR text is data; role cards and judge say so; agents cannot act anyway | Soft (prompt) + hard (tools) |
| Wrong target | SHAs pinned in prepare; all inputs from the run workspace | Hard |
| Reports leak | Data root under the user profile; no sync; nothing posted | Policy |
| Excluded paths read | Removed from the workspace before agents start | Hard |
| Agent reads outside the snapshot (the checkout, its git data, ignored files) | `read_guard.py` in each agent's frontmatter: Read/Grep/Glob only inside `work/<run-id>/` and the skill folder; a search without a path is denied; fails closed without an active run. `persist.py` lists every outside call from the transcripts (`outside_reads`); one that was not blocked is a limitation | Hard if the hook starts (probed in a workflow on 2.1.345); the transcript check is the second line |

Hook matcher in SKILL.md frontmatter: `Bash|PowerShell|Write|Edit|NotebookEdit`. The guard reads only `tool_name`
and `tool_input` and exits 0 on anything it does not deny. It must not slow normal
work: measured start ~110–250 ms.

## 10. Testing

- **Unit (pytest, run with `uv run --with pytest`)**: slug and path rules, identity from URL forms, run-id
  collision, verdict rules, stats dedup, guard decisions (table of commands), schema validator, config merge.
- **Fixture repos** (scripted with git, in a temp folder): known defect; clean change; Spec Kit drift; constitution
  weakened in the PR; branch name that points to the wrong feature; `export-ignore` attribute; PR body with an
  injection attempt; excluded path.
- **Workflow checks**: planner null, reviewer null, judge null, escalation allowed / refused, cap exceeded with
  mandatory roles.
- **Chain** (`test_chain.py`): every fixture repo goes through the real `prepare.py`, the real workflow script and the
  real `persist.py`; only the agents are scripted. This proves what agents are given and what becomes of their answers,
  not that a model finds the problem. `tests/fixtures.py <folder>` builds the same repos, each with a known right
  answer, for a review with real agents.
- **End-to-end**: one real PR in each of: a repo without Spec Kit, a Spec Kit repo, a URL to a repo not checked out.
  After each run: `git status` of the caller's checkout unchanged; no remote change.

## 11. Implementation order

| # | Milestone | Done when |
|---|---|---|
| M1 | `prepare.py`, `guard.py`, `persist.py` (minimal), one fixed reviewer, no planner/judge | Local and PR targets produce a run dir; checkout unchanged |
| M2 | Planner, routing.json, 3 role cards (correctness, reliability, testing) | Plan and routing recorded; caps and mandatory rule tested |
| M3 | Judge, escalation, verdict, `review.md`, `stats.py` | Full report with dispositions and statistics |
| M4 | Remaining 7 role cards, Spec Kit discovery and base-vs-head | Spec Kit fixtures pass |
| M5 | Fixture and failure tests (§10) | All pass |
| M6 | Pilot on 3–5 real PRs; tune routing and cards | Feedback files filled; go/no-go on further evaluation |

Remove the spike skill and agent (`expert-pr-review-spike`, `pr-expert-spike-reviewer`) at M1.

## 12. Open points

| ID | Point | Proposal |
|---|---|---|
| O-1 | Source repo and install | Personal git repo + `install.py` copy; plugin later (brief §13). |
| O-2 | Fable approval | `allow_fable: false` by default; user turns it on. |
| O-3 | Comparison configs of brief §11 (A–E) | Not in MVP modes; add a hidden `--config <name>` flag after M6 if the pilot is promising. |
| O-4 | Price table for cost | None in MVP; tokens only. |
| O-5 | GitHub Enterprise / non-GitHub hosts | gh `--hostname` for GHE; other hosts: local mode only in MVP. |
