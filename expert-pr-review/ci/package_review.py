"""Build an allowlisted, deterministic rehearsal archive from the checked-out commit."""
import ast
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / ".ci"))
from release import notes  # noqa: E402
from validate_repository import registry, require  # noqa: E402

TOOL = "expert-pr-review"
COMMON = "src/skill/scripts/common.py"


def version(source):
    assignments = [node for node in ast.parse(source).body if isinstance(node, ast.Assign)
                   and any(isinstance(t, ast.Name) and t.id == "SKILL_VERSION" for t in node.targets)]
    require(len(assignments) == 1, "Expected one SKILL_VERSION")
    value = ast.literal_eval(assignments[0].value)
    require(isinstance(value, str) and value, "Missing version")
    return value


def payload(sha):
    # Read Git blobs, never workspace caches or untracked files. Reject new runtime files
    # until the maintainer has reviewed the distribution inventory.
    tree = {}
    for line in subprocess.check_output(["git", "ls-tree", "-r", "-z", sha]).split(b"\0"):
        if line:
            meta, path = line.split(b"\t", 1)
            tree[path.decode()] = meta.split()[0]
    listed = set(Path(TOOL, "ci/archive-files.txt").read_text(encoding="utf-8").splitlines())
    expected = {path.removeprefix(TOOL + "/") for path in tree if path.startswith(TOOL + "/src/")}
    require(listed == expected | {"install.py", "LICENSE", "README.md"}, "Review archive-files.txt")
    for name in sorted(listed):
        path = name if name == "LICENSE" else f"{TOOL}/{name}"
        require(tree[path] in (b"100644", b"100755"), f"Not a regular file: {path}")
        data = subprocess.check_output(["git", "show", f"{sha}:{path}"])
        if name == "README.md":
            # Development files are outside the distribution.
            data = data.split(b"\n## Development\n")[0].replace(
                b"](SPEC.md#", b"](https://github.com/theyur/agentic-works/blob/master/expert-pr-review/SPEC.md#")
        yield name, data


def digest(data):
    return hashlib.sha256(data).hexdigest()


def smoke(archive, manifest, label):
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        source, dest = root / "unpacked", root / "installed"
        with zipfile.ZipFile(archive) as package:
            require(package.namelist() == sorted(manifest), "Unexpected archive entries")
            package.extractall(source)
        for path, checksum in manifest.items():
            require(digest((source / path).read_bytes()) == checksum, path)
        subprocess.run([sys.executable, "install.py", "--dest", str(dest)], cwd=source, check=True)
        for path, checksum in manifest.items():
            if path.startswith("src/"):
                target = path.removeprefix("src/").replace("skill/", f"skills/{TOOL}/", 1)
                require(digest((dest / target).read_bytes()) == checksum, target)
        installed = dest / "skills" / TOOL / "scripts/common.py"
        require(version(installed.read_bytes()) == label, "Installed version mismatch")


def build(output):
    tool = next(t for t in registry() if t["id"] == TOOL)
    sha = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    require(sha == os.environ.get("GITHUB_SHA", sha), "Candidate changed")
    files = dict(payload(sha))
    label = version(files[COMMON])
    log = subprocess.check_output(["git", "show", f"{sha}:{TOOL}/CHANGELOG.md"]).decode()
    body = notes(log, label if tool["release_enabled"] else None)
    output.mkdir(parents=True, exist_ok=False)
    archive = output / f"{TOOL}-rehearsal.zip"
    with zipfile.ZipFile(archive, "w") as package:
        for path, data in files.items():
            info = zipfile.ZipInfo(path)
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            package.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED)
    manifest = {path: digest(data) for path, data in files.items()}
    smoke(archive, manifest, label)
    checksum = digest(archive.read_bytes())
    (output / "SHA256SUMS").write_text(f"{checksum}  {archive.name}\n", encoding="utf-8")
    record = dict(tool=TOOL, candidate=sha, version=label, files=manifest)
    (output / "manifest.json").write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    (output / "notes.md").write_text(f"# {TOOL} rehearsal ({label})\n\n{body}\n", encoding="utf-8")
    print(f"Rehearsed {sha} ({label}), {len(files)} files, SHA-256 {checksum}")


if __name__ == "__main__":
    build(Path(sys.argv[1]))
