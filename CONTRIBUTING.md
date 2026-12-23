# Contributing to Agentic Works

Anyone can [open an issue](https://github.com/theyur/agentic-works/issues). Include the tool name, environment, expected result, actual result and a minimal synthetic example. Remove private code, paths and review data. Follow the [security policy](SECURITY.md) for sensitive reports.

Only repository collaborators can open pull requests during early development.

## Shared policy for maintainers and coding agents

- Start each change on a branch from updated `master`. Use a clean linked worktree if the main checkout has local changes. Preserve unrelated work.
- Read the affected tool’s README and local instructions. Keep its dependencies, version, tests, packaging and changelog inside its directory. Put GitHub Actions workflows directly in `.github/workflows/`.
- Use synthetic fixtures. Keep credentials, private pilot notes, machine-specific paths, reports and caches out of commits and logs. Never run paid model evaluations without the owner's budget approval.
- Run the affected tool’s documented checks. Report results, skips and limitations in the PR. Update documentation and the tool’s Unreleased section for user-visible changes.
- The owner reviews and merges PRs, controls access and approves publication. Keep unreleased tools disabled.

## Register a tool

1. Choose a unique lowercase, hyphen-separated ID and matching root directory. Reserve dot-prefixed directories for infrastructure.
2. Add a README covering prerequisites, commands and limitations, a CHANGELOG with an Unreleased section, and tests using synthetic data.
3. Add one entry to [the registry](.ci/tools.json) and one row to [the catalog](README.md). Use the directory name for both `id` and `directory`. Record maturity and set `release_enabled` to `false`. The `ci` and `release` fields are workflow filenames, never commands.
4. Use `ci-<id>.yml` and `release-<id>.yml`. Wire the tool into change detection, explicit workflow calls, CI Gate dependencies and release routing. Test tool-only changes, shared changes, renames and skipped jobs.

Every tool needs both reusable workflows, even when publication is disabled. The repository router uses Python. Each tool job chooses its own runtime.

### Example second tool

For a tool named `shell-demo`, add a registry row with directory `shell-demo`, maturity `experimental`, workflows `ci-shell-demo.yml` and `release-shell-demo.yml`, and `release_enabled` set to false. Put shell-only checks and packaging in its own reusable workflows. Neither job needs Python or Node.

Add `tool_shell_demo` to the explicit calls in both routers in registry order and to the CI Gate dependencies. Follow `wiring` and `release_wiring` in [the validator](.ci/validate_repository.py). Test a shell-only change, a move between tools and a manual selection. The [disposable fixture](.ci/test_release.py) exercises both routers without registering a permanent example.

### Rehearse a release

For PRs, CI passes the selected jobs to [Release rehearsal](.github/workflows/release.yml) after CI Gate succeeds. Check the packaging result separately before merging. For a manual rehearsal, choose that workflow in Actions, select the branch and enter the exact tool ID. Manual runs repeat the tool checks. Neither route can publish or create a tag.

For the reviewer, update [the archive inventory](expert-pr-review/ci/archive-files.txt) when adding or retiring runtime files. From a clean committed checkout, run `python expert-pr-review/ci/package_review.py <new-output-directory>` with Python 3.11 or newer. The output includes a ZIP, SHA256SUMS, notes and a manifest recording the candidate commit and file hashes. Compare the manifest’s `files` mapping across builds because squash merging changes the commit ID.

The installed `common.py` supplies the reviewer version. Keep internal pilot labels until the owner selects a public version. Disabled rehearsals use `## [Unreleased]`. Enabled candidates require `## [X.Y.Z] - YYYY-MM-DD` matching the version. Each tool maintains its own changelog.

Publication checks currently run only against synthetic evidence. A future publisher must gather fresh tag, ancestry, master CI and existing-release evidence, compare the rebuilt files with the owner-approved manifest and recheck the tag immediately before publishing. No publish job exists in this phase.

## Retire a tool

Disable publication first. Document the reason and migration path in the tool changelog. In the removal PR, update the catalog, registry, workflow calls, dependencies and routing together. Compare both registry revisions and test deletion and cross-tool moves. Preserve published tags and releases.

## Check a change

Run these from the root after staging new files. Validation reads the Git index for the file list and the working tree for content. Use a temporary drive with Git ownership support for the synthetic history tests.

```sh
uv run --no-project --no-config --offline --python 3.11 python .ci/validate_repository.py
uv run --no-project --no-config --offline --python 3.11 python -m unittest discover -s .ci -v
```

Repository CI compares each PR head to its merge base and tests the integrated revision. Pushes to master use the before and after commits. Manual runs select everything. A root README change alone skips tool jobs. Tool files and tool workflows select their owners. Shared changes run every tool. Missing history fails detection.

Keep tool jobs in registry order. The wiring function in [the validator](.ci/validate_repository.py) defines the exact job block, including the CI Gate dependencies. A selected tool must succeed and an unselected tool must be skipped. For retirement, remove the directory and its CI workflow together with the registry entry. The detector compares the old registry and reports retired IDs.

## Security and review

Dependabot checks GitHub Actions weekly. Review the upstream release and commit before accepting a pin update. Keep the full SHA and version comment together. If a bot cannot open a PR, investigate the update log and keep collaborator restrictions in place.

Use GitHub CodeQL default setup for Python, JavaScript/TypeScript and GitHub Actions. Avoid adding another CodeQL workflow. Check the Security tab for open alerts and use the [security policy](SECURITY.md) for private reports.

Wait for deterministic checks before requesting any manual Copilot review. Keep paid model evaluations out of CI. For each significant finding, link a fix and its verification or record the evidence and owner decision supporting dismissal or deferral. Review the baseline before considering a new required check. Only CI Gate is required by the repository ruleset.
