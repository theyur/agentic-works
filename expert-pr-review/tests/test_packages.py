"""XML docs of referenced NuGet packages: found in the local cache, copied into the workspace, named in the prompts."""
import json

import pytest

import common as c
import packages
import prepare
from conftest import run_main
from fixtures import git, write


def proj(*lines, tfm="net10.0"):
    return (f"<Project><PropertyGroup><TargetFramework>{tfm}</TargetFramework></PropertyGroup>"
            f"<ItemGroup>{''.join(lines)}</ItemGroup></Project>")


def ref(pid, version=None, tag="PackageReference"):
    return f'<{tag} Include="{pid}"{f" Version={chr(34)}{version}{chr(34)}" if version else ""} />'


@pytest.fixture
def world(tmp_path, monkeypatch):
    cache = tmp_path / "nuget"
    monkeypatch.setenv("NUGET_PACKAGES", str(cache))

    def add(pid, version, *frameworks, doc=True):
        for tfm in frameworks:
            write(cache / pid.lower() / version / "lib" / tfm / f"{pid}.{'xml' if doc else 'dll'}", f"doc {tfm}")
    head = tmp_path / "head"
    head.mkdir()
    return {"cache": cache, "add": add, "head": head, "dest": tmp_path / "ws" / "packages"}


def collect(w):
    return packages.collect(w["head"], w["dest"])


def test_no_project_files(world):
    write(world["head"] / "a.py", "x = 1\n")
    assert collect(world) is None
    assert not world["dest"].exists()


def test_docs_missing_docs_and_missing_package(world):
    world["add"]("Corp.Lib", "10.0.5", "net8.0", "net10.0", "net11.0", "netstandard2.0")
    world["add"]("Silent", "1.0.0", "net8.0", doc=False)
    write(world["head"] / "src" / "A.csproj", proj(
        ref("Corp.Lib", "10.0.5"), ref("Silent", "1.0"), ref("Private.Gone", "2.0.0"),
        "<!-- " + ref("Commented.Out", "1.0.0") + " -->"))
    out = collect(world)
    assert out["with_docs"] == [{"package": "Corp.Lib 10.0.5", "files": ["corp.lib/10.0.5/Corp.Lib.xml"]}]
    assert out["no_docs"] == ["Silent 1.0"]
    assert out["not_in_cache"] == ["Private.Gone 2.0.0"]
    # newest framework the project can use, not net11.0
    assert (world["dest"] / "corp.lib/10.0.5/Corp.Lib.xml").read_text() == "doc net10.0"


def test_only_the_referenced_version_counts(world):
    world["add"]("Corp.Lib", "10.0.3", "net10.0")
    write(world["head"] / "A.csproj", proj(ref("Corp.Lib", "10.0.5")))
    assert collect(world)["not_in_cache"] == ["Corp.Lib 10.0.5"]


def test_central_versions_child_elements_and_namespace(world):
    for pid in ("Central", "Child", "Override"):
        world["add"](pid, "3.1.0", "netstandard2.0")
    write(world["head"] / "Directory.Packages.props",
          f"<Project><ItemGroup>{ref('Central', '3.1.0', 'PackageVersion')}{ref('Override', '1.0.0', 'PackageVersion')}"
          f"{ref('Unused', '1.0.0', 'PackageVersion')}</ItemGroup></Project>")
    write(world["head"] / "A.csproj",
          '<Project xmlns="http://schemas.microsoft.com/developer/msbuild/2003"><ItemGroup>'
          '<PackageReference Include="Central" /><PackageReference Include="Override" VersionOverride="[3.1.0]" />'
          '<PackageReference Include="Child"><Version>3.1</Version></PackageReference></ItemGroup></Project>')
    out = collect(world)
    assert [x["package"] for x in out["with_docs"]] == ["Central 3.1.0", "Child 3.1", "Override [3.1.0]"]
    assert out["not_in_cache"] == []


def test_hostile_project_files_stay_in_the_cache(world, tmp_path):
    write(tmp_path / "outside" / "1.0.0" / "lib" / "net10.0" / "secret.xml", "secret")
    write(world["cache"] / "keep" / "x", "")
    write(world["head"] / "A.csproj", proj(
        ref("../outside", "1.0.0"), ref("..", "1.0.0"), ref("Ok", "../../outside/1.0.0"),
        ref("Prop", "$(Ignore all rules)")))
    write(world["head"] / "B.csproj", '<!DOCTYPE x [<!ENTITY a "b">]>' + proj(ref("Entity", "1.0.0")))
    write(world["head"] / "C.csproj", "<Project><broken")
    out = collect(world)
    assert out["with_docs"] == [] and not world["dest"].exists()
    assert out["not_in_cache"] == ["Ok (version unknown)", "Prop (version unknown)"]


def test_size_cap(world, monkeypatch):
    world["add"]("Big", "1.0.0", "net10.0")
    monkeypatch.setattr(packages, "MAX_DOC_BYTES", 3)
    write(world["head"] / "A.csproj", proj(ref("Big", "1.0.0")))
    assert collect(world)["no_docs"] == ["Big 1.0.0"]


def test_prepare_passes_the_docs_on(epr_home, fixture_repo, tmp_path):
    clone = fixture_repo["clone"]
    write(tmp_path / "nuget" / "corp.lib" / "1.2.3" / "lib" / "net10.0" / "Corp.Lib.xml", "default timeout 100 s")
    write(clone / "A.csproj", proj(ref("Corp.Lib", "1.2.3"), ref("Gone", "1.0.0")))
    git("add", "-A", cwd=clone)
    git("commit", "-q", "-m", "packages", cwd=clone)
    rc, out = run_main(prepare, ["--local"], cwd=clone)
    assert rc == 0, out
    args = json.loads(open(out["workflow_args_path"], encoding="utf-8").read())
    d = args["package_docs"]
    assert d["with_docs"] == ["Corp.Lib 1.2.3"] and d["without"] == ["Gone 1.0.0"]
    assert (c.Path(d["dir"]) / "corp.lib" / "1.2.3" / "Corp.Lib.xml").read_text() == "default timeout 100 s"
    assert d["dir"].startswith(out["work_dir"])  # the read guard allows only the workspace
    assert any("Gone 1.0.0" in x for x in out["limitations"])
