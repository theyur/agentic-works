import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from detect_changes import changes, route, select
from gate import check
from validate_repository import registry, validate, wiring


def entry(name):
    return dict(id=name, directory=name, maturity="experimental", release_enabled=False,
                ci=f"ci-{name}.yml", release=f"release-{name}.yml")


TOOLS = [entry("one"), entry("two")]
ALL = {"one", "two"}


class Routing(unittest.TestCase):
    def test_paths(self):
        for paths, expected in [
            (["README.md"], set()),
            (["one/README.md"], {"one"}),
            ([".github/workflows/ci-two.yml"], {"two"}),
            ([".github/workflows/release-one.yml"], {"one"}),
            ([".github/workflows/ci.yml"], ALL),
            ([".ci/tools.json"], ALL),
            (["unknown file"], ALL),
            (["one/test", "two/src"], ALL),
            ([f"one/{i}" for i in range(5000)] + ["two/最後"], ALL),
        ]:
            with self.subTest(paths=paths[:2]):
                self.assertEqual(select(TOOLS, paths), expected)

    def test_full(self):
        self.assertIsNone(changes("workflow_dispatch", {}))
        self.assertEqual(route(TOOLS, None), {"tool_one": True, "tool_two": True})

    def test_registry_removal(self):
        with patch("detect_changes.git", return_value=json.dumps({"tools": TOOLS}).encode()):
            with patch("detect_changes.Path.exists", return_value=True):
                with self.assertRaises(ValueError):
                    route(TOOLS[:1], ("base", [".ci/tools.json"]))
            with patch("detect_changes.Path.exists", return_value=False):
                self.assertEqual(route(TOOLS[:1], ("base", [".ci/tools.json"])), {"tool_one": True})

    def test_real_history(self):
        with tempfile.TemporaryDirectory() as directory:
            old = Path.cwd()
            try:
                os.chdir(directory)
                self.history()
            finally:
                os.chdir(old)

    def history(self):
        def git(*args):
            return subprocess.check_output(["git", "-c", "user.name=Fixture", "-c",
                                            "user.email=test@example.invalid", "-c",
                                            "commit.gpgsign=false", *args]).decode().strip()

        def commit():
            git("add", "-A")
            git("commit", "-qm", "fixture")
            return git("rev-parse", "HEAD")

        git("init", "-q")
        Path("one").mkdir()
        source = Path("one/sp ace ü")
        source.write_bytes(b"move")
        Path("one/delete").touch()
        start = commit()
        Path("one/delete").unlink()
        Path("two").mkdir()
        source.rename("two/新")
        head = commit()
        git("checkout", "-q", "--detach", start)
        Path("unrelated").touch()
        base = commit()
        ancestor, paths = changes("pull_request", {"pull_request": {
            "base": {"sha": base}, "head": {"sha": head}}})
        self.assertEqual(ancestor, start)
        self.assertEqual(set(paths), {"one/sp ace ü", "one/delete", "two/新"})
        self.assertEqual(select(TOOLS, paths), ALL)
        self.assertIn("unrelated", changes("push", {"before": base, "after": head})[1])
        with self.assertRaises(subprocess.CalledProcessError):
            changes("push", {"before": "f" * 40, "after": head})


class Contract(unittest.TestCase):
    def test_invalid_registry(self):
        for tools in [[], [entry("one")] * 2, [entry(".github")], [entry(".ci")],
                      [dict(entry("two"), directory="one")], [dict(entry("one"), ci="../bad")],
                      [dict(entry("one"), release_enabled="false")]]:
            with self.assertRaises(ValueError):
                registry(json.dumps({"tools": tools}))
        with self.assertRaises(ValueError):
            registry('{"tools": [], "tools": []}')

    def test_layout(self):
        tools = registry()
        files = set(subprocess.check_output(["git", "ls-files", "-z"]).decode().split("\0")[:-1])
        validate(tools, files)
        for invalid in [files | {"other/file"}, files | {"unknown.txt"},
                        files - {"README.md"}, files - {tools[0]["id"] + "/CHANGELOG.md"},
                        files - {".github/workflows/" + tools[0]["ci"]}]:
            with self.assertRaises(ValueError):
                validate(tools, invalid)

    def test_release_and_wiring(self):
        from validate_repository import ROOT_FILES
        files = ROOT_FILES | {".ci/tools.json", ".github/workflows/ci.yml"}
        for name in ALL:
            files.update({f"{name}/README.md", f"{name}/CHANGELOG.md",
                          f".github/workflows/ci-{name}.yml"})
        with patch("validate_repository.Path.read_text", return_value="\n  workflow_call:\n" +
                   wiring(TOOLS) + "\n"):
            validate(TOOLS, files)
            with self.assertRaises(ValueError):
                validate([dict(TOOLS[0], release_enabled=True), TOOLS[1]], files)
        with patch("validate_repository.Path.read_text", return_value="\n  workflow_call:\n" +
                   wiring(TOOLS).replace("validate, tool_one", "validate") + "\n"):
            with self.assertRaises(ValueError):
                validate(TOOLS, files)


class Gate(unittest.TestCase):
    def setUp(self):
        self.needs = {"detect": {"result": "success", "outputs": {
            "selection": '{"tool_one": true, "tool_two": false}'}},
            "validate": {"result": "success"}, "tool_one": {"result": "success"},
            "tool_two": {"result": "skipped"}}

    def test_success(self):
        check(self.needs, TOOLS)

    def test_bad_results(self):
        for job in self.needs:
            for status in ("success", "failure", "cancelled", "skipped"):
                if status != self.needs[job]["result"]:
                    with patch.dict(self.needs[job], result=status), self.assertRaises(ValueError):
                        check(self.needs, TOOLS)

    def test_bad_output(self):
        for value in ("", "null", "{}", '{"tool_one":true}',
                      '{"tool_one":1,"tool_two":false}', '{"tool_one":"true","tool_two":false}'):
            self.needs["detect"]["outputs"]["selection"] = value
            with self.assertRaises(ValueError):
                check(self.needs, TOOLS)
        del self.needs["detect"]["outputs"]["selection"]
        with self.assertRaises(KeyError):
            check(self.needs, TOOLS)
