# expert-pr-review

An experimental Claude Code skill that reviews a GitHub pull request or committed changes on a local branch. A planner selects specialist reviewers, a judge reconciles their findings, and the skill saves a local Markdown report. There is no published release.

## Install from source

Use Claude Code with the Workflow tool, custom agents and hooks. Install Git and uv, and make Python 3.11 or newer available to uv before running the offline commands. For GitHub reviews, configure Git access and authenticate the GitHub CLI (`gh`) for PR metadata and check status.

From the `expert-pr-review` directory, preview the destinations first.

```sh
uv run --no-project --no-config --offline --script install.py --dry-run
uv run --no-project --no-config --offline --script install.py
```

The second command replaces `~/.claude/skills/expert-pr-review` and overwrites matching `pr-expert-*.md` files in `~/.claude/agents`. Back up local customizations first. Run it again after updating the source. Use `--dest <temporary-directory>` for inspection only. Runtime hooks expect the default Claude home.

## Start a review

In a new Claude Code turn in the target repository, choose one command. Each review uses model calls and can incur charges.

```text
/expert-pr-review 142
/expert-pr-review --local --base origin/master --economy
```

Replace the example number or base with your own. A GitHub PR URL also works. Local mode compares committed HEAD with the merge base and omits uncommitted changes. See [invocation options](SPEC.md#2-invocation).

## Data and limits

- The skill reads the review target without changing its checkout, pushing commits or posting PR comments. It writes snapshots, caches and reports locally. Follow the report path returned at completion.
- The default data directory is `~/.claude/expert-pr-review`. Set `EXPERT_PR_REVIEW_HOME` to isolate configuration and data. A configured `data_root` overrides the data location.
- Review agents process source and diffs through the configured models. Check your data-sharing permissions before running. Offline Python helpers do not make the entire review offline.
- Reviewers can miss issues or cite incorrect lines. Check the reported coverage and limitations. Dependency context is limited to available documentation, including cached NuGet XML files. Run the project's tests separately.

## Development

Use Node.js 24 for the workflow tests, pytest for the Python suite and a writable temporary directory that supports Git ownership checks. Install test dependencies before offline runs. See [local instructions](CLAUDE.md), [design](SPEC.md) and [change history](CHANGELOG.md).

### Run the CI checks locally

From this directory with Node 24 on PATH, provision the test environment once and then run the checks offline. Repeat with Python 3.14. The checks use a temporary install destination and scripted agents.

```sh
uv run --no-project --no-config --python 3.11 --with-requirements ci/requirements.txt python -c "import pytest, jsonschema"
uv run --no-project --no-config --offline --python 3.11 --with-requirements ci/requirements.txt python ci/check.py
```

### Advisory coverage and analysis

[Reviewer analysis](../.github/workflows/analysis-expert-pr-review.yml) runs independently of CI Gate. On reviewer changes it uses Ubuntu, Python 3.14 and Node 24 to run the tests and save a seven-day coverage XML artifact. The measurement checks every Python file in the runtime scripts plus the installer. JavaScript workflow tests run with scripted agents. They do not produce LCOV.

PRs, including fork and Dependabot PRs, run without Sonar credentials. A separate scanner job runs only after coverage succeeds on a push to protected master or a manual run on master in this repository. It checks out that same revision, downloads only that run’s XML and runs no test or installer commands. The [analysis settings](sonar-project.properties) separate tests from runtime sources and exclude other tools.

For initial setup, bind one SonarQube Cloud project to this repository and disable automatic analysis for that project. Set repository Actions variables `SONAR_ORGANIZATION` and `SONAR_PROJECT_KEY` and the Actions secret `SONAR_TOKEN`. Missing configuration produces a warning and skips scanning. Confirm plan support before adding another project.

After merge, compare the Sonar analysis revision with the master SHA, inspect Python coverage import logs for unresolved files and check the project file list. Review findings with the owner before proposing thresholds. A successful CI Gate alone gives no evidence of a completed scan.
