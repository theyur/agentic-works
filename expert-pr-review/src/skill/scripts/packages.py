"""Copy the XML docs of referenced NuGet packages from the local cache into the run workspace.

Reviewers cannot see the code of a package. Its XML docs often state what decides a finding: default timeouts, what a
return value means, what happens to a rejected message. Only files already on this machine are used: nothing is
restored, downloaded, built or run. Project files are untrusted, so IDs and versions must not lead out of the cache.
"""
from __future__ import annotations

import os
import re
import shutil
import xml.etree.ElementTree as ET
from pathlib import Path

import common as c

PROJECT_SUFFIXES = (".csproj", ".fsproj", ".vbproj", ".props", ".targets")
REFERENCE_TAGS = ("PackageReference", "GlobalPackageReference", "PackageVersion")
ID = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,99}")
VERSION = re.compile(r"\[?([0-9]{1,9}(?:\.[0-9]{1,9}){0,3}(?:-[A-Za-z0-9.-]+)?)\]?(?:\+[A-Za-z0-9.-]+)?")
MAX_PROJECT_BYTES = 2_000_000
MAX_DOC_BYTES = 10_000_000
MAX_TOTAL_BYTES = 80_000_000


def cache_root() -> Path:
    override = os.environ.get("NUGET_PACKAGES")
    return Path(override) if override else Path.home() / ".nuget" / "packages"


def _local(name) -> str:
    """Tag or attribute name without its XML namespace; comments have no string tag."""
    return name.rpartition("}")[2] if isinstance(name, str) else ""


def _parse(f: Path) -> ET.Element | None:
    try:
        if f.stat().st_size > MAX_PROJECT_BYTES:
            return None
        raw = f.read_bytes()
        if b"<!DOCTYPE" in raw or b"<!ENTITY" in raw:
            return None
        return ET.fromstring(raw)
    except (OSError, ET.ParseError, ValueError, LookupError):
        return None


def references(head_dir: Path) -> tuple[dict[str, dict], set[str]]:
    """({lower-case ID: {id, versions}}, target frameworks) from all project and props files."""
    used: dict[str, dict] = {}
    central: dict[str, set[str]] = {}
    frameworks: set[str] = set()
    for dirpath, _, names in os.walk(head_dir):
        for name in names:
            if not name.lower().endswith(PROJECT_SUFFIXES):
                continue
            tree = _parse(Path(dirpath) / name)
            for el in tree.iter() if tree is not None else []:
                tag = _local(el.tag)
                if tag in ("TargetFramework", "TargetFrameworks"):
                    frameworks |= {x.strip().lower() for x in (el.text or "").split(";") if x.strip()}
                if tag not in REFERENCE_TAGS:
                    continue
                values = {_local(child.tag): child.text or "" for child in el} | dict(el.attrib)
                version = (values.get("VersionOverride") or values.get("Version") or "").strip()
                for pid in (values.get("Include") or values.get("Update") or "").split(";"):
                    pid = pid.strip()
                    if not ID.fullmatch(pid) or ".." in pid:
                        continue
                    if tag == "PackageVersion":
                        central.setdefault(pid.lower(), set()).add(version)
                    else:
                        used.setdefault(pid.lower(), {"id": pid, "versions": set()})["versions"].add(version)
    for key, ref in used.items():
        if "" in ref["versions"]:
            ref["versions"] |= central.get(key, set())
            ref["versions"].discard("")
    return used, frameworks


def package_dir(cache: Path, pid: str, version: str) -> Path | None:
    """Folder of exactly this version; NuGet stores 1.0 as 1.0.0 and 1.0.0.0 as 1.0.0."""
    m = VERSION.fullmatch(version)
    if not m:
        return None
    core, dash, pre = m[1].partition("-")
    nums = [str(int(x)) for x in core.split(".")]
    nums += ["0"] * (3 - len(nums))
    if len(nums) == 4 and nums[3] == "0":
        nums.pop()
    for v in dict.fromkeys((".".join(nums) + dash + pre, m[1])):
        try:
            d = c.ensure_inside(cache, cache / pid.lower() / v.lower())
        except c.EprError:
            continue
        if d.is_dir():
            return d
    return None


def _net(name: str) -> tuple[int, int] | None:
    m = re.match(r"net(\d+)\.(\d+)", name)
    return (int(m[1]), int(m[2])) if m else None


def doc_files(pkg: Path, frameworks: set[str]) -> list[Path]:
    """XML docs of one framework folder: the newest netX.Y the project can use, else netstandard, else any."""
    wanted = max((v for x in frameworks if (v := _net(x))), default=(999, 0))

    def rank(d: Path) -> tuple:
        name = d.name.lower()
        v = _net(name)
        if v:
            return (3, v) if v <= wanted else (1, (-v[0], -v[1]))
        m = re.match(r"netstandard(\d+)\.(\d+)", name)
        return (2, (int(m[1]), int(m[2]))) if m else (0, (0, 0))

    for kind in ("lib", "ref"):
        base = pkg / kind
        dirs = [d for d in base.iterdir() if d.is_dir()] if base.is_dir() else []
        for d in sorted(dirs, key=lambda d: (rank(d), d.name), reverse=True):
            files = sorted(f for f in d.glob("*.xml") if f.is_file() and not f.is_symlink())
            if files:
                return files
    return []


def collect(head_dir: Path, dest: Path) -> dict | None:
    """Copy the docs to dest/<id>/<version>/. None if the repository references no NuGet package."""
    used, frameworks = references(head_dir)
    if not used:
        return None
    cache = cache_root()
    out = {"dir": c.posix(dest), "with_docs": [], "no_docs": [], "not_in_cache": []}
    total = 0
    for key in sorted(used):
        for version in sorted(used[key]["versions"]) or ["(version unknown)"]:
            # These names go into prompts, so free text from a project file stays out.
            name = f"{used[key]['id']} {version[:60] if VERSION.fullmatch(version) else '(version unknown)'}"
            pkg = package_dir(cache, key, version)
            if not pkg:
                out["not_in_cache"].append(name)
                continue
            copied = []
            for f in doc_files(pkg, frameworks):
                size = f.stat().st_size
                if size > MAX_DOC_BYTES or total + size > MAX_TOTAL_BYTES:
                    continue
                target = c.ensure_inside(dest, dest / key / pkg.name / f.name)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(f, target)
                total += size
                copied.append(target.relative_to(dest.resolve()).as_posix())
            if copied:
                out["with_docs"].append({"package": name, "files": copied})
            else:
                out["no_docs"].append(name)
    return out
