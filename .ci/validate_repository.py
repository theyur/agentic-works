"""Check the tracked repository layout and the explicit Actions wiring."""
import json
import os
import re
import subprocess
from pathlib import Path

ROOT_FILES = {".gitignore", "README.md", "LICENSE", "CONTRIBUTING.md", "SECURITY.md",
              "AGENTS.md", "CLAUDE.md"}
FIELDS = {"id", "directory", "ci", "release", "maturity", "release_enabled"}
WORKFLOWS = Path(".github/workflows")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def unique(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, f"Duplicate key {key}")
        result[key] = value
    return result


def registry(raw=None):
    data = json.loads(Path(".ci/tools.json").read_bytes() if raw is None else raw,
                      object_pairs_hook=unique)
    require(isinstance(data, dict) and set(data) == {"tools"}, "Expected a tools registry")
    tools = data["tools"]
    require(isinstance(tools, list) and tools, "Expected a non-empty tools list")
    seen = set()
    for tool in tools:
        require(isinstance(tool, dict) and set(tool) == FIELDS, "Invalid registry fields")
        name = tool["id"]
        require(isinstance(name, str) and re.fullmatch("[a-z][a-z0-9]*(-[a-z0-9]+)*", name)
                and name == tool["directory"] and name not in seen, "Invalid or duplicate tool ID/path")
        seen.add(name)
        for kind in ("ci", "release"):
            require(tool[kind] == f"{kind}-{name}.yml", f"Invalid {kind} filename for {name}")
        require(type(tool["release_enabled"]) is bool, "release_enabled must be boolean")
        require(isinstance(tool["maturity"], str) and tool["maturity"].strip(), "Missing maturity")
    return tools


def tool_job(name):
    return "tool_" + name.replace("-", "_")


def wiring(tools):
    # Keep this block literal so adding a tool requires an explicit local workflow call.
    jobs = []
    blocks = []
    for tool in tools:
        job = tool_job(tool["id"])
        jobs.append(job)
        blocks.append(f"""  {job}:
    needs: detect
    if: fromJSON(needs.detect.outputs.selection).{job}
    uses: ./.github/workflows/{tool['ci']}""")
    blocks.append(f"""  gate:
    name: CI Gate
    needs: [detect, validate, {', '.join(jobs)}]
    if: always()""")
    return "\n\n".join(blocks)


def release_wiring(tools):
    blocks = []
    for tool in tools:
        job = tool_job(tool["id"])
        blocks.append(f"""  {job}:
    needs: route
    if: fromJSON(needs.route.outputs.selection).{job}
    uses: ./.github/workflows/{tool['release']}""")
    return "\n\n".join(blocks)


def validate(tools, files):
    roots = {tool["directory"] for tool in tools} | {".ci", ".github"}
    for path in files:
        root, sep, _ = path.partition("/")
        require(root in (roots if sep else ROOT_FILES), f"Unregistered path: {path}")
    required = ROOT_FILES | {".ci/tools.json", ".github/workflows/ci.yml", ".github/workflows/release.yml"}
    for tool in tools:
        required.update(tool["directory"] + "/" + doc for doc in ("README.md", "CHANGELOG.md"))
        for key in ("ci", "release"):
            required.add((WORKFLOWS / tool[key]).as_posix())
    require(not required - files, f"Missing files: {required - files}")
    for tool in tools:
        for key in ("ci", "release"):
            workflow = (WORKFLOWS / tool[key]).read_text(encoding="utf-8")
            require("\n  workflow_call:\n" in workflow, f"Not reusable: {tool[key]}")
    release = (WORKFLOWS / "release.yml").read_text(encoding="utf-8")
    require(release.endswith("\n" + release_wiring(tools) + "\n"), "Invalid release routing")
    ci = (WORKFLOWS / "ci.yml").read_text(encoding="utf-8")
    require("    uses: ./.github/workflows/release.yml\n" in ci, "Missing rehearsal")
    require("\n" + wiring(tools) + "\n" in ci, "Tool calls or CI Gate dependencies differ from registry")
    require(re.findall(r"^  (tool_\w+):", ci, re.M) == [tool_job(t["id"]) for t in tools],
            "Unexpected tool jobs")


if __name__ == "__main__":
    tracked = subprocess.check_output(["git", "ls-files", "-z"]).split(b"\0")
    validate(registry(), {os.fsdecode(path) for path in tracked if path})
