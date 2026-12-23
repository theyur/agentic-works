"""Run from expert-pr-review with coverage.py and pytest installed."""
import os
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path


def verify_report(report):
    root = ET.parse(report).getroot()
    expected = {path.as_posix() for path in Path("src/skill/scripts").rglob("*.py")}
    expected.add("install.py")
    actual = {node.attrib["filename"] for node in root.findall(".//class")}
    if actual != expected:
        raise ValueError(f"Coverage paths differ from reviewer sources: {actual ^ expected}")
    covered = int(root.attrib["lines-covered"])
    total = int(root.attrib["lines-valid"])
    if not 0 < covered <= total:
        raise ValueError("Missing or invalid coverage counts")
    print(f"Validated {len(actual)} Python files, {covered}/{total} lines covered")


def run(tmp):
    if not shutil.which("node"):
        raise RuntimeError("Node is required for the reviewer workflow tests")
    os.environ.update(EXPERT_PR_REVIEW_HOME=str(tmp / "home"), GIT_CONFIG_NOSYSTEM="1",
                      GIT_CONFIG_GLOBAL=str(tmp / "gitconfig"), PYTHONDONTWRITEBYTECODE="1",
                      COVERAGE_FILE=str(tmp / ".coverage"), COVERAGE_RCFILE="ci/coverage.ini")
    command = [sys.executable, "-m", "coverage"]
    subprocess.run([*command, "run", "-m", "pytest", "-q", "-rs", "--tb=short",
                    "-p", "no:cacheprovider", "tests"], check=True)
    subprocess.run([*command, "xml", "-o", "coverage.xml"], check=True)
    verify_report("coverage.xml")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as directory:
        run(Path(directory))
