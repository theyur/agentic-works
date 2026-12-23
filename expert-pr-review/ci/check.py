"""Run from the tool root using the isolated CI dependencies."""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

from jsonschema import Draft202012Validator

SKILL = Path("src/skill")


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def check_sources():
    for path in Path("src").rglob("*.json"):
        data = json.loads(path.read_bytes())
        if path.name.endswith(".schema.json"):
            Draft202012Validator.check_schema(data)
    workflow = (SKILL / "workflow/review.workflow.js").read_text(encoding="utf-8")
    agents = set(re.findall(r"""agentType:\s*['"]([^'"]+)['"]""", workflow))
    require(agents == {p.stem for p in Path("src/agents").glob("*.md")} and agents, "Agent mismatch")
    for agent in agents:
        body = Path("src/agents", agent + ".md").read_text(encoding="utf-8")
        require(f"name: {agent}" in body.splitlines(), agent)
    schemas = set(re.findall(r"A\.schemas\.(\w+)", workflow))
    require(schemas and {s + ".schema.json" for s in schemas} ==
            {p.name for p in (SKILL / "schemas").glob("*.json")}, "Schema mismatch")
    refs = SKILL / "references"
    routing = json.loads((refs / "routing.json").read_bytes())
    roles = set(routing["catalogue"])
    require(roles == {p.stem for p in (refs / "roles").glob("*.md")} and roles, "Role mismatch")
    require(all(rule["role"] in roles for rule in routing["rules"]), "Unknown routing role")
    for path in [*Path(".").glob("*.md"), *Path("src").rglob("*.md")]:
        text = path.read_text(encoding="utf-8")
        require(text.strip() and text.count("```") % 2 == 0, f"Empty or unbalanced Markdown: {path}")
        for target in re.findall(r"\]\(([^)#]+)(?:#[^)]*)?\)", text):
            if "://" not in target:
                require((path.parent / target).exists(), f"Broken link in {path}: {target}")


def install(dest):
    command = [sys.executable, "install.py", "--dest", str(dest)]
    subprocess.run([*command, "--dry-run"], check=True)
    require(not dest.exists(), "Dry run wrote files")
    other = dest / "agents/other.md"
    other.parent.mkdir(parents=True)
    other.write_text("keep", encoding="utf-8")
    for _ in range(2):
        subprocess.run(command, check=True)
        require(other.read_bytes() == b"keep", "Unrelated agent overwritten")
        for source in Path("src").rglob("*"):
            if not source.is_file() or "__pycache__" in source.parts:
                continue
            target = (dest / "skills/expert-pr-review" / source.relative_to(SKILL)
                      if source.is_relative_to(SKILL) else dest / source.relative_to("src"))
            require(target.read_bytes() == source.read_bytes(), f"Installation mismatch: {target}")


def verify(tmp):
    os.environ.update(EXPERT_PR_REVIEW_HOME=str(tmp / "home"), GIT_CONFIG_NOSYSTEM="1",
                      GIT_CONFIG_GLOBAL=str(tmp / "gitconfig"), PYTHONDONTWRITEBYTECODE="1")
    require(shutil.which("node"), "Node is required")
    subprocess.run(["ruff", "check", "--isolated", "--no-cache", "--select", "E9,F", "."], check=True)
    check_sources()
    report = tmp / "tests.xml"
    subprocess.run([sys.executable, "-m", "pytest", "-q", "-rs", "-p", "no:cacheprovider",
                    "--tb=short", f"--junitxml={report}", "tests"], check=True)
    cases = ET.parse(report).findall(".//testcase")
    for module in ("test_workflow", "test_chain"):
        ran = [c for c in cases if c.get("classname", "").split(".")[-1] == module]
        require(ran and all(c.find("skipped") is None for c in ran), f"Missing or skipped {module}")
    install(tmp / "install")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as directory:
        verify(Path(directory))
