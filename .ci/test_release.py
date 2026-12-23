import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from detect_changes import select as changed
from release import check_publication, select
from validate_repository import ROOT_FILES, registry, release_wiring, validate, wiring

SHA = "a" * 40
GATE = dict(event="push", branch="master", sha=SHA, name="CI Gate",
            app="github-actions", conclusion="success")
LOG = "## [1.2.3] - 2026-12-23\n\n- Fixed example.\n\n## [1.2.2] - 2026-12-01\n- Older."
MANIFEST = {"app.txt": "b" * 64}


def tool(name):
    return dict(id=name, directory=name, maturity="experimental", release_enabled=True,
                ci=f"ci-{name}.yml", release=f"release-{name}.yml")


class Publication(unittest.TestCase):
    def setUp(self):
        self.tools = [tool("sample")]
        self.good = dict(event="push", ref="refs/tags/sample/v1.2.3", sha=SHA, current_tag_sha=SHA,
                         on_master=True, gate=GATE, existing_release=False, version="1.2.3",
                         changelog=LOG, approved=MANIFEST, rebuilt=MANIFEST.copy())

    def test_positive(self):
        self.assertEqual(check_publication(self.tools, **self.good), "- Fixed example.")

    def test_tag_and_metadata(self):
        for tag in ("other/v1.2.3", "sample/v1.2.3/extra", "sample/v1.2.4", "sample/1.2.3",
                    "sample/v1.2.3-rc1", "sample/v01.2.3", "v1.2.3"):
            with self.subTest(tag=tag), self.assertRaises(ValueError):
                check_publication(self.tools, **dict(self.good, ref="refs/tags/" + tag))
        for version in ("1.2", "01.2.3", "1.2.3-rc1"):
            with self.assertRaises(ValueError):
                check_publication(self.tools, **dict(self.good, version=version,
                                  ref="refs/tags/sample/v" + version, changelog=LOG.replace("1.2.3", version)))
        for log in ("", LOG + "\n" + LOG, LOG.replace("12-23", "02-31"), "## [1.2.3]\ntext"):
            with self.subTest(log=log), self.assertRaises(ValueError):
                check_publication(self.tools, **dict(self.good, changelog=log))

    def test_evidence(self):
        for overrides in (dict(event="workflow_dispatch"), dict(current_tag_sha="c" * 40),
                          dict(existing_release=True), dict(on_master=False), dict(rebuilt={}),
                          dict(approved={}), dict(gate=None), dict(gate=dict(GATE, sha="c" * 40)),
                          dict(gate=dict(GATE, conclusion="failure")), dict(gate=dict(GATE, branch="topic")),
                          dict(gate=dict(GATE, event="pull_request")), dict(gate=dict(GATE, app="other"))):
            with self.subTest(overrides=overrides), self.assertRaises(ValueError):
                check_publication(self.tools, **dict(self.good, **overrides))
        self.tools[0]["release_enabled"] = False
        with self.assertRaises(ValueError):
            check_publication(self.tools, **self.good)


class Rehearsal(unittest.TestCase):
    def test_route(self):
        tools = [tool("one"), dict(tool("two"), release_enabled=False)]
        expected = {"tool_one": False, "tool_two": True}
        self.assertEqual(select(tools, "two", ""), expected)
        self.assertEqual(select(tools, "", json.dumps(expected)), expected)
        for args in [("unknown", ""), ("one", "{}"), ("", "{}"), ("", '{"tool_one": true}')]:
            with self.assertRaises(ValueError):
                select(tools, *args)

    def test_independent_shell_tool(self):
        first = registry()[0]
        tools = [first, tool("shell-demo")]
        workflow = """on:
  workflow_call:

jobs:
  check:
    runs-on: ubuntu-latest
    steps:
      - run: echo verified
"""
        start = Path.cwd()
        with tempfile.TemporaryDirectory() as directory:
            try:
                os.chdir(directory)
                root = Path(".github/workflows")
                root.mkdir(parents=True)
                for name in ROOT_FILES:
                    Path(name).touch()
                Path(".ci").mkdir()
                Path(".ci/tools.json").write_text(json.dumps({"tools": tools}))
                for item in tools:
                    folder = Path(item["directory"])
                    folder.mkdir()
                    for doc in ("README.md", "CHANGELOG.md"):
                        (folder / doc).touch()
                    for key in ("ci", "release"):
                        file = root / item[key]
                        if item is first:
                            file.write_bytes((start / file).read_bytes())
                        else:
                            file.write_text(workflow)
                for name, render in (("ci.yml", wiring), ("release.yml", release_wiring)):
                    actual = (start / root / name).read_text(encoding="utf-8")
                    (root / name).write_text(actual.replace(render([first]), render(tools)), encoding="utf-8")
                validate(registry(), {p.as_posix() for p in Path(".").rglob("*") if p.is_file()})
                self.assertEqual(changed(tools, ["shell-demo/README.md"]), {"shell-demo"})
                self.assertTrue(select(tools, "shell-demo", "")["tool_shell_demo"])
                shell = "cmd" if os.name == "nt" else "sh"
                flag = "/c" if os.name == "nt" else "-c"
                command = workflow.split("run: ")[1].strip()
                result = subprocess.check_output([shell, flag, command], text=True)
                self.assertEqual(result.strip(), "verified")
            finally:
                os.chdir(start)
