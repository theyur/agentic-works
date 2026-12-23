"""Route tracked paths. Git never interprets a path as a revision."""
import json
import os
import re
import subprocess
from pathlib import Path

from validate_repository import registry, tool_job


def git(*args):
    return subprocess.check_output(["git", *args])


def select(tools, paths):
    owners = {}
    for tool in tools:
        for key in ("ci", "release"):
            owners[".github/workflows/" + tool[key]] = tool["id"]
    ids = {tool["id"] for tool in tools}
    selected = set()
    for path in paths:
        if path == "README.md":
            continue
        root = path.partition("/")[0]
        owner = owners.get(path, root)
        if owner not in ids:
            return ids
        selected.add(owner)
    return selected


def changes(event, payload):
    if event == "workflow_dispatch":
        return None
    if event == "pull_request":
        pr = payload["pull_request"]
        base, head = pr["base"]["sha"], pr["head"]["sha"]
    elif event == "push":
        base, head = payload["before"], payload["after"]
    else:
        raise ValueError("Unexpected event")
    if not all(re.fullmatch("[0-9a-f]{40}", sha) for sha in (base, head)):
        raise ValueError("Invalid commit")
    if base == "0" * 40:
        return None
    if event == "pull_request":
        base = git("merge-base", base, head).decode().strip()
    # Disable rename collapsing: both source and destination must be routed.
    raw = git("diff", "--no-renames", "--name-only", "-z", base, head, "--")
    return base, [os.fsdecode(name) for name in raw.split(b"\0") if name]


def route(tools, comparison):
    ids = {tool["id"] for tool in tools}
    if comparison is None:
        chosen = ids
    else:
        base, paths = comparison
        chosen = select(tools, paths)
        if ".ci/tools.json" in paths:
            old = registry(git("show", base + ":.ci/tools.json"))
            removed = {tool["id"] for tool in old} - ids
            for name in removed:
                if Path(name).exists() or Path(".github/workflows", f"ci-{name}.yml").exists():
                    raise ValueError(f"Incomplete retirement: {name}")
                print("Retired tool:", name)
            chosen = ids
    return {tool_job(name): name in chosen for name in sorted(ids)}


if __name__ == "__main__":
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_bytes())
    flags = route(registry(), changes(os.environ["GITHUB_EVENT_NAME"], event))
    print("Selection:", flags)
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
        print("selection=" + json.dumps(flags), file=output)
