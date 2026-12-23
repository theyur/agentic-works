"""Shared helpers for expert-pr-review scripts. Standard library only."""
from __future__ import annotations

import datetime as _dt
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

SKILL_VERSION = "0.7.0-m6"
SCHEMA_VERSION = 1
SKILL_DIR = Path(__file__).resolve().parent.parent

WINDOWS_RESERVED = {
    "con", "prn", "aux", "nul",
    *(f"com{i}" for i in range(1, 10)),
    *(f"lpt{i}" for i in range(1, 10)),
}


class EprError(Exception):
    """A user-facing error: printed as {error} and the run stops."""


# ---------------------------------------------------------------- home, config

def home_dir() -> Path:
    """Fixed folder for user config and the guard marker. Tests override with EXPERT_PR_REVIEW_HOME."""
    override = os.environ.get("EXPERT_PR_REVIEW_HOME")
    if override:
        return Path(override).resolve()
    return (Path.home() / ".claude" / "expert-pr-review").resolve()


def marker_path() -> Path:
    return home_dir() / "active-run.json"


def deep_merge(base: dict, over: dict) -> dict:
    out = dict(base)
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def load_config() -> dict:
    cfg = json.loads((SKILL_DIR / "config.default.json").read_text(encoding="utf-8"))
    user = home_dir() / "config.json"
    if user.is_file():
        try:
            cfg = deep_merge(cfg, json.loads(user.read_text(encoding="utf-8")))
        except json.JSONDecodeError as e:
            raise EprError(f"invalid JSON in {user}: {e}") from e
    return cfg


def config_hash(cfg: dict) -> str:
    return hashlib.sha256(json.dumps(cfg, sort_keys=True).encode()).hexdigest()[:12]


def data_root(cfg: dict) -> Path:
    raw = cfg.get("data_root")
    if not raw:
        return home_dir()
    return Path(os.path.expandvars(os.path.expanduser(raw))).resolve()


def repo_config(cfg: dict, identity: str) -> dict:
    return (cfg.get("repos") or {}).get(identity, {})


# ---------------------------------------------------------------- paths, slugs

def glob_to_regex(pattern: str, flags: int = 0) -> re.Pattern:
    pat = pattern.replace("\\", "/").lstrip("/")
    if pat.endswith("/"):
        pat += "**"
    out, i = "", 0
    while i < len(pat):
        if pat.startswith("**/", i):
            out += "(?:.*/)?"
            i += 3
        elif pat.startswith("**", i):
            out += ".*"
            i += 2
        elif pat[i] == "*":
            out += "[^/]*"
            i += 1
        elif pat[i] == "?":
            out += "[^/]"
            i += 1
        else:
            out += re.escape(pat[i])
            i += 1
    return re.compile(out + r"(?:/.*)?\Z", flags)


def safe_segment(text: str, max_len: int = 60) -> str:
    if text in ("", ".", ".."):
        raise EprError(f"unsafe path segment: {text!r}")
    s = re.sub(r"[^A-Za-z0-9._-]", "-", text)
    s = s.strip(" .") or "-"
    if s in (".", ".."):
        raise EprError(f"unsafe path segment: {text!r}")
    if s.split(".")[0].lower() in WINDOWS_RESERVED:
        s = s + "_"
    if len(s) > max_len:
        h = hashlib.sha256(text.encode()).hexdigest()[:8]
        s = s[:max_len] + "-" + h
    return s


def ensure_inside(root: Path, path: Path) -> Path:
    root_r = root.resolve()
    p = path.resolve()
    if p != root_r and root_r not in p.parents:
        raise EprError(f"path escapes data root: {p}")
    return p


def posix(p: Path) -> str:
    return Path(p).resolve().as_posix()


def utc_now() -> _dt.datetime:
    return _dt.datetime.now(_dt.timezone.utc)


def iso(ts: _dt.datetime) -> str:
    return ts.strftime("%Y-%m-%dT%H:%M:%SZ")


def new_run_id(parent: Path, head_sha: str, now: _dt.datetime | None = None) -> str:
    stamp = (now or utc_now()).strftime("%Y%m%dT%H%M%SZ")
    for n in range(1, 100):
        rid = f"{stamp}-{head_sha[:7]}-{n:02d}"
        if not (parent / rid).exists():
            return rid
    raise EprError("no free run id")


def write_json(path: Path, data, *, atomic: bool = True) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    if not atomic:
        path.write_text(text, encoding="utf-8")
        return
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def read_json(path: Path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def rmtree(path: Path) -> None:
    def onerror(func, p, _exc):  # read-only files from git on Windows
        os.chmod(p, 0o700)
        func(p)
    if Path(path).exists():
        shutil.rmtree(path, onexc=onerror) if sys.version_info >= (3, 12) else shutil.rmtree(path, onerror=onerror)


# ---------------------------------------------------------------- repo identity

_SCP = re.compile(r"^(?:(?P<user>[^@/]+)@)?(?P<host>[^:/]+):(?P<path>[^/].*)$")


def identity_from_url(url: str) -> tuple[str, str, str] | None:
    """(host, owner, repo) in lower case, or None when the URL is not a host/owner/repo remote."""
    url = url.strip()
    if not url:
        return None
    if "://" in url:
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https", "ssh", "git"):
            return None
        host = (parts.hostname or "").lower()
        path = parts.path
    else:
        if re.match(r"^[A-Za-z]:[\\/]", url) or url.startswith(("/", ".", "\\")):
            return None  # local path
        m = _SCP.match(url)
        if not m:
            return None
        host, path = m.group("host").lower(), m.group("path")
    segs = [s for s in path.strip("/").split("/") if s]
    if not host or len(segs) < 2:
        return None
    owner, repo = segs[-2].lower(), segs[-1].lower()
    if repo.endswith(".git"):
        repo = repo[:-4]
    if not owner or not repo:
        return None
    return host, owner, repo


def local_identity(toplevel: Path) -> tuple[str, str, str]:
    h = hashlib.sha256(str(toplevel.resolve()).lower().encode()).hexdigest()[:8]
    return "local", safe_segment(toplevel.name.lower()), h


def identity_str(ident: tuple[str, str, str]) -> str:
    host, owner, repo = ident
    if host == "local":
        return f"local/{owner}-{repo}"
    return f"{host}/{owner}/{repo}"


def identity_dir(root: Path, ident: tuple[str, str, str]) -> Path:
    host, owner, repo = ident
    if host == "local":
        return root / "local" / safe_segment(f"{owner}-{repo}")
    return root / safe_segment(host) / safe_segment(owner) / safe_segment(repo)


_PR_URL = re.compile(r"^https?://(?P<host>[^/]+)/(?P<owner>[^/]+)/(?P<repo>[^/]+)/pull/(?P<n>\d+)(?:[/?#].*)?$")


def parse_pr_url(url: str) -> tuple[tuple[str, str, str], int] | None:
    m = _PR_URL.match(url.strip())
    if not m:
        return None
    repo = m.group("repo")
    if repo.lower().endswith(".git"):
        repo = repo[:-4]
    return (m.group("host").lower(), m.group("owner").lower(), repo.lower()), int(m.group("n"))


# ---------------------------------------------------------------- git

class Git:
    """Runs git with hooks, fsmonitor and (by default) local transports off."""

    def __init__(self, hooks_dir: Path, allow_file_protocol: bool = False):
        hooks_dir.mkdir(parents=True, exist_ok=True)
        self.base = [
            "git",
            "-c", f"core.hooksPath={hooks_dir.as_posix()}",
            "-c", "core.fsmonitor=false",
            "-c", f"protocol.file.allow={'always' if allow_file_protocol else 'never'}",
        ]

    def run(self, args, *, cwd=None, env_extra=None, isolated=False, check=True, binary=False, stdin=None):
        env = dict(os.environ)
        env["GIT_TERMINAL_PROMPT"] = "0"
        env.pop("GIT_DIR", None)
        env.pop("GIT_WORK_TREE", None)
        env.pop("GIT_INDEX_FILE", None)
        if isolated:  # no global/system config: no user-defined filter/diff drivers
            env["GIT_CONFIG_NOSYSTEM"] = "1"
            env["GIT_CONFIG_GLOBAL"] = os.devnull
        if env_extra:
            env.update(env_extra)
        p = subprocess.run(self.base + list(args), cwd=cwd, env=env, capture_output=True, input=stdin,
                           text=not binary, encoding=None if binary else "utf-8",
                           errors=None if binary else "replace")
        if check and p.returncode != 0:
            err = p.stderr if not binary else p.stderr.decode("utf-8", "replace")
            raise EprError(f"git {' '.join(str(a) for a in args[:3])} failed: {err.strip()[:500]}")
        return p


# ---------------------------------------------------------------- tiny JSON-schema validator

_TYPES = {
    "object": dict, "array": list, "string": str, "boolean": bool,
    "integer": int, "number": (int, float), "null": type(None),
}


def validate(value, schema: dict, path: str = "$") -> list[str]:
    """Subset of JSON Schema: type, enum, required, properties, additionalProperties(false), items, minimum."""
    errs: list[str] = []
    t = schema.get("type")
    if t is not None:
        types = t if isinstance(t, list) else [t]
        ok = False
        for name in types:
            py = _TYPES[name]
            if name in ("integer", "number") and isinstance(value, bool):
                continue
            if isinstance(value, py):
                ok = True
                break
        if not ok:
            return [f"{path}: expected {t}, got {type(value).__name__}"]
    if "enum" in schema and value not in schema["enum"]:
        errs.append(f"{path}: {value!r} not in {schema['enum']}")
    if isinstance(value, dict):
        props = schema.get("properties", {})
        for k in schema.get("required", []):
            if k not in value:
                errs.append(f"{path}: missing '{k}'")
        for k, v in value.items():
            if k in props:
                errs.extend(validate(v, props[k], f"{path}.{k}"))
            elif schema.get("additionalProperties") is False:
                errs.append(f"{path}: unexpected '{k}'")
    if isinstance(value, list) and "items" in schema:
        for i, item in enumerate(value):
            errs.extend(validate(item, schema["items"], f"{path}[{i}]"))
    if isinstance(value, (int, float)) and not isinstance(value, bool) and "minimum" in schema:
        if value < schema["minimum"]:
            errs.append(f"{path}: {value} < {schema['minimum']}")
    return errs


def load_schema(name: str) -> dict:
    return read_json(SKILL_DIR / "schemas" / f"{name}.schema.json")


def emit(obj) -> None:
    # ASCII only: a piped stdout on Windows is cp1252 and fails on e.g. an arrow.
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()
