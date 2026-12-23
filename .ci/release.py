"""Select rehearsals and evaluate publication evidence without publishing."""
import datetime
import json
import os
import re
import subprocess
from pathlib import Path

from validate_repository import registry, require, tool_job, unique


def select(tools, requested, verified):
    ids = {tool["id"] for tool in tools}
    if requested:
        require(not verified and requested in ids, "Unknown tool or ambiguous request")
        return {tool_job(name): name == requested for name in sorted(ids)}
    flags = json.loads(verified, object_pairs_hook=unique)
    require(isinstance(flags, dict) and set(flags) == {tool_job(name) for name in ids}
            and all(type(v) is bool for v in flags.values()), "Invalid verified selection")
    return flags


NUMBER = r"(?:0|[1-9][0-9]*)"
VERSION = rf"{NUMBER}\.{NUMBER}\.{NUMBER}"


def notes(changelog, version):
    heading = "Unreleased" if version is None else version
    sections = re.split(r"^## ", changelog, flags=re.M)[1:]
    matches = [s for s in sections if s.startswith(f"[{heading}]")]
    require(len(matches) == 1, f"Expected one changelog section for {heading}")
    title, _, body = matches[0].partition("\n")
    if version is None:
        require(title == "[Unreleased]", "Invalid Unreleased heading")
    else:
        require(re.fullmatch(VERSION, version), "Invalid release version")
        match = re.fullmatch(rf"\[{re.escape(version)}\] - ([0-9]{{4}}-[0-9]{{2}}-[0-9]{{2}})", title)
        require(match, "Expected a dated changelog entry")
        datetime.date.fromisoformat(match[1])
    require(body.strip(), "Empty release notes")
    return body.strip()


def check_publication(tools, *, event, ref, sha, current_tag_sha, on_master, gate,
                      existing_release, version, changelog, approved, rebuilt):
    """Pure policy for fixture tests. M1 has no publication job or write token."""
    require(event == "push" and ref.startswith("refs/tags/"), "Expected a tag push")
    tag = ref.removeprefix("refs/tags/")
    tool = next((t for t in tools if tag == f"{t['id']}/v{version}"), None)
    require(tool and tool["release_enabled"] is True, "Unregistered, disabled or mismatched tag")
    require(re.fullmatch("[0-9a-f]{40}", sha) and sha == current_tag_sha, "Tag changed")
    require(on_master is True and existing_release is False, "Off master or duplicate release")
    require(gate == {"event": "push", "branch": "master", "sha": sha, "name": "CI Gate",
                     "app": "github-actions", "conclusion": "success"}, "Missing master CI evidence")
    require(approved and approved == rebuilt, "Archive manifest mismatch")
    return notes(changelog, version)


if __name__ == "__main__":
    flags = select(registry(), os.environ["REQUESTED"], os.environ["VERIFIED"])
    sha = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    require(sha == os.environ["GITHUB_SHA"], "Wrong candidate revision")
    print(f"Read-only rehearsal of {sha}: {flags}")
    with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as output:
        print("selection=" + json.dumps(flags), file=output)
