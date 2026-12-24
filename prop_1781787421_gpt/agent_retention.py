#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""agent-retention: let an AI agent define and enforce its own data retention rules.

A single-file, dependency-free, cross-platform (Windows / macOS / Linux) tool.
The agent writes a JSON policy describing how long each kind of data it owns
may live; this tool plans and enforces that policy and keeps a tamper-evident,
hash-chained audit log of everything it removed.

Two kinds of rules:

* ``files``   - files under the data root matched by glob patterns. Limits:
                ``max_age``, ``max_count``, ``max_total_size``, with a
                ``keep_min`` floor. Action: ``delete`` or ``archive``.
* ``records`` - individual lines of a JSON Lines file (e.g. an agent memory or
                conversation log), pruned by a timestamp field (``max_age``)
                and/or a record cap (``max_records``). The file is rewritten
                atomically.

Usage (see README.md for full details)::

    python agent_retention.py init   policy.json
    python agent_retention.py validate policy.json
    python agent_retention.py plan     policy.json [--json]
    python agent_retention.py enforce  policy.json --yes [--json]
    python agent_retention.py verify-audit policy.json

It can also be imported: ``load_policy``, ``build_plan``, ``enforce``,
``verify_audit_log``.
"""
from __future__ import annotations

import argparse
import datetime as _dt
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

__version__ = "1.0.0"

POLICY_VERSION = 1
DEFAULT_AUDIT_LOG = ".retention/audit.jsonl"
GENESIS_HASH = "0" * 64

EXIT_OK = 0
EXIT_ERRORS = 1
EXIT_BAD_POLICY = 2
EXIT_AUDIT_TAMPERED = 3


class PolicyError(ValueError):
    """Raised when a retention policy is malformed."""


# --------------------------------------------------------------------------
# Parsing helpers
# --------------------------------------------------------------------------

_DURATION_UNITS = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}
_SIZE_UNITS = {"": 1, "b": 1, "kb": 1024, "mb": 1024 ** 2, "gb": 1024 ** 3, "tb": 1024 ** 4}


def parse_duration(value: Any) -> float:
    """Parse ``"30d"``, ``"12h"``, ``"90m"``, ``"45s"``, ``"2w"`` or a number of seconds."""
    if isinstance(value, bool):
        raise PolicyError(f"invalid duration: {value!r}")
    if isinstance(value, (int, float)):
        if value < 0:
            raise PolicyError(f"duration must be >= 0: {value!r}")
        return float(value)
    if not isinstance(value, str):
        raise PolicyError(f"invalid duration: {value!r}")
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*([smhdw])\s*", value.lower())
    if not m:
        raise PolicyError(f"invalid duration {value!r} (use e.g. 30d, 12h, 90m, 45s, 2w)")
    return float(m.group(1)) * _DURATION_UNITS[m.group(2)]


def parse_size(value: Any) -> int:
    """Parse ``"500MB"``, ``"2GB"``, ``"10KB"`` (binary units, 1KB = 1024 B) or an int of bytes."""
    if isinstance(value, bool):
        raise PolicyError(f"invalid size: {value!r}")
    if isinstance(value, int):
        if value < 0:
            raise PolicyError(f"size must be >= 0: {value!r}")
        return value
    if not isinstance(value, str):
        raise PolicyError(f"invalid size: {value!r}")
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*([kmgt]?b?)\s*", value.lower())
    if not m:
        raise PolicyError(f"invalid size {value!r} (use e.g. 500MB, 2GB, 1024)")
    unit = m.group(2)
    if unit and not unit.endswith("b"):
        unit += "b"
    return int(float(m.group(1)) * _SIZE_UNITS[unit])


def glob_to_regex(pattern: str) -> "re.Pattern[str]":
    """Translate a glob over POSIX-style relative paths into a regex.

    ``**`` matches any number of directories, ``*`` anything except ``/``,
    ``?`` one character except ``/``. Matching is case-sensitive on every OS
    so a policy behaves the same everywhere.
    """
    pattern = pattern.replace("\\", "/").lstrip("/")
    if pattern.startswith("./"):
        pattern = pattern[2:]
    out = []
    i = 0
    while i < len(pattern):
        c = pattern[i]
        if pattern.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif pattern.startswith("**", i):
            out.append(".*")
            i += 2
        elif c == "*":
            out.append("[^/]*")
            i += 1
        elif c == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(c))
            i += 1
    return re.compile("".join(out) + r"\Z")


def parse_timestamp(value: Any) -> Optional[float]:
    """Return epoch seconds for an ISO-8601 string or a number (seconds, or ms if huge)."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        v = float(value)
        return v / 1000.0 if v > 1e11 else v  # treat 13-digit values as milliseconds
    if isinstance(value, str):
        s = value.strip()
        if s.endswith("Z") or s.endswith("z"):
            s = s[:-1] + "+00:00"
        try:
            d = _dt.datetime.fromisoformat(s)
        except ValueError:
            return None
        if d.tzinfo is None:
            d = d.replace(tzinfo=_dt.timezone.utc)  # naive timestamps are taken as UTC
        return d.timestamp()
    return None


def _iso(ts: float) -> str:
    return _dt.datetime.fromtimestamp(ts, tz=_dt.timezone.utc).isoformat().replace("+00:00", "Z")


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


# --------------------------------------------------------------------------
# Policy model
# --------------------------------------------------------------------------

@dataclass
class Rule:
    name: str
    type: str  # "files" | "records"
    action: str = "delete"  # files: "delete" | "archive"
    include: List[str] = field(default_factory=list)
    exclude: List[str] = field(default_factory=list)
    max_age: Optional[float] = None
    max_count: Optional[int] = None
    max_total_size: Optional[int] = None
    keep_min: int = 0
    file: Optional[str] = None  # records rules
    timestamp_field: Optional[str] = None
    max_records: Optional[int] = None
    _include_re: List["re.Pattern[str]"] = field(default_factory=list, repr=False)
    _exclude_re: List["re.Pattern[str]"] = field(default_factory=list, repr=False)

    def matches(self, rel: str) -> bool:
        return any(r.match(rel) for r in self._include_re) and not any(
            r.match(rel) for r in self._exclude_re
        )


@dataclass
class Policy:
    agent_id: str
    root: Path
    rules: List[Rule]
    protect: List[str]
    audit_log: Path
    archive_dir: Optional[Path]
    source: Optional[Path]
    digest: str
    _protect_re: List["re.Pattern[str]"] = field(default_factory=list, repr=False)

    def is_protected(self, rel: str) -> bool:
        return any(r.match(rel) for r in self._protect_re)


_RULE_KEYS = {
    "files": {"name", "type", "action", "include", "exclude", "max_age", "max_count",
              "max_total_size", "keep_min", "description"},
    "records": {"name", "type", "file", "timestamp_field", "max_age", "max_records", "description"},
}
_POLICY_KEYS = {"version", "agent_id", "root", "rules", "protect", "audit_log", "archive_dir",
                "description"}


def _nonneg_int(value: Any, what: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise PolicyError(f"{what} must be a non-negative integer, got {value!r}")
    return value


def _str_list(value: Any, what: str) -> List[str]:
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list) or not all(isinstance(v, str) and v for v in value):
        raise PolicyError(f"{what} must be a list of non-empty strings")
    return list(value)


def _inside(base: Path, p: Path) -> bool:
    try:
        p.relative_to(base)
        return True
    except ValueError:
        return False


def policy_from_dict(data: Dict[str, Any], base_dir: Path, source: Optional[Path] = None,
                     root_override: Optional[Path] = None) -> Policy:
    """Validate a policy mapping and return a :class:`Policy`. Raises :class:`PolicyError`."""
    if not isinstance(data, dict):
        raise PolicyError("policy must be a JSON object")
    unknown = set(data) - _POLICY_KEYS
    if unknown:
        raise PolicyError(f"unknown policy keys: {sorted(unknown)}")
    if data.get("version", POLICY_VERSION) != POLICY_VERSION:
        raise PolicyError(f"unsupported policy version {data.get('version')!r}; expected {POLICY_VERSION}")
    agent_id = data.get("agent_id")
    if not isinstance(agent_id, str) or not agent_id.strip():
        raise PolicyError("agent_id is required (the agent that owns this policy)")

    if root_override is not None:
        root = Path(root_override)
    else:
        if not isinstance(data.get("root"), str) or not data["root"]:
            raise PolicyError("root is required (the directory whose data this policy governs)")
        root = Path(data["root"])
        if not root.is_absolute():
            root = base_dir / root
    root = root.resolve()
    if root.parent == root:
        raise PolicyError(f"refusing to use a filesystem root as data root: {root}")

    audit_rel = data.get("audit_log", DEFAULT_AUDIT_LOG)
    if not isinstance(audit_rel, str) or not audit_rel:
        raise PolicyError("audit_log must be a non-empty string")
    audit_log = Path(audit_rel)
    audit_log = (audit_log if audit_log.is_absolute() else root / audit_log).resolve()

    archive_dir = None
    if data.get("archive_dir") is not None:
        if not isinstance(data["archive_dir"], str) or not data["archive_dir"]:
            raise PolicyError("archive_dir must be a non-empty string")
        archive_dir = Path(data["archive_dir"])
        archive_dir = (archive_dir if archive_dir.is_absolute() else root / archive_dir).resolve()
        if archive_dir == root:
            raise PolicyError("archive_dir cannot be the data root itself")

    protect = _str_list(data.get("protect", []), "protect")

    raw_rules = data.get("rules")
    if not isinstance(raw_rules, list) or not raw_rules:
        raise PolicyError("rules must be a non-empty list")
    rules: List[Rule] = []
    names = set()
    for i, r in enumerate(raw_rules):
        where = f"rules[{i}]"
        if not isinstance(r, dict):
            raise PolicyError(f"{where} must be an object")
        rtype = r.get("type", "files")
        if rtype not in _RULE_KEYS:
            raise PolicyError(f"{where}.type must be 'files' or 'records'")
        unknown = set(r) - _RULE_KEYS[rtype]
        if unknown:
            raise PolicyError(f"{where} has unknown keys for a {rtype} rule: {sorted(unknown)}")
        name = r.get("name")
        if not isinstance(name, str) or not name:
            raise PolicyError(f"{where}.name is required")
        if name in names:
            raise PolicyError(f"duplicate rule name {name!r}")
        names.add(name)
        where = f"rule {name!r}"
        rule = Rule(name=name, type=rtype)
        if r.get("max_age") is not None:
            rule.max_age = parse_duration(r["max_age"])
        if rtype == "files":
            rule.action = r.get("action", "delete")
            if rule.action not in ("delete", "archive"):
                raise PolicyError(f"{where}: action must be 'delete' or 'archive'")
            if rule.action == "archive" and archive_dir is None:
                raise PolicyError(f"{where}: action 'archive' needs a top-level archive_dir")
            rule.include = _str_list(r.get("include", []), f"{where}.include")
            if not rule.include:
                raise PolicyError(f"{where}: include must list at least one glob")
            rule.exclude = _str_list(r.get("exclude", []), f"{where}.exclude")
            if r.get("max_count") is not None:
                rule.max_count = _nonneg_int(r["max_count"], f"{where}.max_count")
            if r.get("max_total_size") is not None:
                rule.max_total_size = parse_size(r["max_total_size"])
            rule.keep_min = _nonneg_int(r.get("keep_min", 0), f"{where}.keep_min")
            if rule.max_age is None and rule.max_count is None and rule.max_total_size is None:
                raise PolicyError(f"{where}: set at least one of max_age, max_count, max_total_size")
            rule._include_re = [glob_to_regex(p) for p in rule.include]
            rule._exclude_re = [glob_to_regex(p) for p in rule.exclude]
        else:
            if not isinstance(r.get("file"), str) or not r["file"]:
                raise PolicyError(f"{where}: file is required for a records rule")
            target = (root / r["file"]).resolve()
            if not _inside(root, target) or target == root:
                raise PolicyError(f"{where}: file must be inside the data root")
            if target == audit_log or (source is not None and target == source.resolve()):
                raise PolicyError(f"{where}: file cannot be the audit log or the policy itself")
            rule.file = r["file"]
            if r.get("max_records") is not None:
                rule.max_records = _nonneg_int(r["max_records"], f"{where}.max_records")
            if rule.max_age is not None:
                tf = r.get("timestamp_field")
                if not isinstance(tf, str) or not tf:
                    raise PolicyError(f"{where}: timestamp_field is required when max_age is set")
                rule.timestamp_field = tf
            if rule.max_age is None and rule.max_records is None:
                raise PolicyError(f"{where}: set at least one of max_age, max_records")
        rules.append(rule)

    digest = hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    pol = Policy(agent_id=agent_id.strip(), root=root, rules=rules, protect=protect,
                 audit_log=audit_log, archive_dir=archive_dir,
                 source=source.resolve() if source else None, digest=digest)
    pol._protect_re = [glob_to_regex(p) for p in protect]
    return pol


def load_policy(path: os.PathLike, root_override: Optional[os.PathLike] = None) -> Policy:
    """Load and validate a policy JSON file. A relative ``root`` is resolved against its folder."""
    p = Path(path)
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise PolicyError(f"policy file not found: {p}")
    except json.JSONDecodeError as e:
        raise PolicyError(f"policy is not valid JSON: {e}")
    return policy_from_dict(data, p.resolve().parent, source=p,
                            root_override=Path(root_override) if root_override else None)


# --------------------------------------------------------------------------
# Planning
# --------------------------------------------------------------------------

@dataclass
class FileAction:
    rule: str
    action: str
    path: str  # POSIX-style path relative to root
    size: int
    mtime: float
    reasons: List[str]


@dataclass
class RecordAction:
    rule: str
    path: str
    total: int
    remove: int
    kept_unparsed: int
    reasons: Dict[str, int]
    keep_lines: List[str] = field(default_factory=list, repr=False)


@dataclass
class Plan:
    policy: Policy
    now: float
    files: List[FileAction]
    records: List[RecordAction]
    warnings: List[str]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "agent_id": self.policy.agent_id,
            "root": str(self.policy.root),
            "policy_sha256": self.policy.digest,
            "now": _iso(self.now),
            "files": [
                {"rule": a.rule, "action": a.action, "path": a.path, "size": a.size,
                 "mtime": _iso(a.mtime), "reasons": a.reasons} for a in self.files
            ],
            "records": [
                {"rule": r.rule, "path": r.path, "total": r.total, "remove": r.remove,
                 "kept_unparsed": r.kept_unparsed, "reasons": r.reasons} for r in self.records
            ],
            "summary": {
                "files": len(self.files),
                "bytes": sum(a.size for a in self.files),
                "records": sum(r.remove for r in self.records),
            },
            "warnings": self.warnings,
        }


def _system_paths(policy: Policy) -> List[Path]:
    """Paths the tool never touches as file candidates: its own policy, log and archive."""
    out = [policy.audit_log, policy.audit_log.parent]
    if policy.source:
        out.append(policy.source)
    if policy.archive_dir:
        out.append(policy.archive_dir)
    return out


def _scan(policy: Policy, warnings: List[str]) -> List[Tuple[str, Path, os.stat_result]]:
    """Walk the root without following symlinks; return (relpath, abspath, stat) of regular files."""
    system = _system_paths(policy)
    record_files = {(policy.root / r.file).resolve() for r in policy.rules if r.type == "records"}
    found = []
    for dirpath, dirnames, filenames in os.walk(policy.root, followlinks=False):
        d = Path(dirpath)
        keep_dirs = []
        for dn in dirnames:
            full = d / dn
            if full.is_symlink():
                continue  # never descend through links (could point outside root)
            if full.resolve() in (policy.audit_log.parent, policy.archive_dir):
                continue
            keep_dirs.append(dn)
        dirnames[:] = sorted(keep_dirs)
        for fn in sorted(filenames):
            full = d / fn
            try:
                st = full.lstat()
            except OSError as e:
                warnings.append(f"cannot stat {full}: {e}")
                continue
            if full.is_symlink() or not full.is_file():
                continue
            resolved = full.resolve()
            if not _inside(policy.root, resolved) or resolved in system or resolved in record_files:
                continue
            rel = resolved.relative_to(policy.root).as_posix()
            found.append((rel, resolved, st))
    return found


def _plan_file_rule(rule: Rule, items: List[Tuple[str, Path, os.stat_result]], now: float
                    ) -> List[FileAction]:
    items = sorted(items, key=lambda t: (-t[2].st_mtime, t[0]))  # newest first, stable
    reasons: Dict[str, List[str]] = {}
    total = 0
    for idx, (rel, _p, st) in enumerate(items):
        why = []
        age = now - st.st_mtime
        if rule.max_age is not None and age > rule.max_age:
            why.append(f"age {age / 86400:.1f}d > max_age")
        if rule.max_count is not None and idx >= rule.max_count:
            why.append(f"beyond newest {rule.max_count} (max_count)")
        total += st.st_size
        if rule.max_total_size is not None and total > rule.max_total_size:
            why.append("over max_total_size")
        if why and idx >= rule.keep_min:
            reasons[rel] = why
    return [FileAction(rule.name, rule.action, rel, st.st_size, st.st_mtime, reasons[rel])
            for rel, _p, st in items if rel in reasons]


def _plan_records_rule(rule: Rule, policy: Policy, now: float, warnings: List[str]
                       ) -> Optional[RecordAction]:
    path = (policy.root / rule.file).resolve()
    if path.is_symlink() or not path.is_file():
        if not path.exists():
            return None
        warnings.append(f"rule {rule.name!r}: {rule.file} is not a regular file; skipped")
        return None
    with open(path, "r", encoding="utf-8", newline="") as f:
        content = f.read()
    # Split on "\n" only (str.splitlines would also split on U+2028 etc. inside JSON strings).
    parts = content.split("\n")
    lines = [p + "\n" for p in parts[:-1]] + ([parts[-1]] if parts[-1] else [])
    # (line, timestamp or None, parsed_ok)
    rows: List[Tuple[str, Optional[float], bool]] = []
    for line in lines:
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            rows.append((line, None, False))
            continue
        ts = None
        if rule.timestamp_field is not None and isinstance(obj, dict):
            ts = parse_timestamp(obj.get(rule.timestamp_field))
        rows.append((line, ts, rule.timestamp_field is None or ts is not None))
    drop = [False] * len(rows)
    counts = {"max_age": 0, "max_records": 0}
    if rule.max_age is not None:
        for i, (_l, ts, _ok) in enumerate(rows):
            if ts is not None and now - ts > rule.max_age:
                drop[i] = True
                counts["max_age"] += 1
    if rule.max_records is not None:
        # Keep the newest max_records surviving records; file order = chronological order.
        surviving = [i for i in range(len(rows)) if not drop[i]]
        excess = len(surviving) - rule.max_records
        for i in surviving[:max(0, excess)]:
            drop[i] = True
            counts["max_records"] += 1
    unparsed = sum(1 for i, (_l, _ts, ok) in enumerate(rows) if not ok and not drop[i])
    if unparsed:
        warnings.append(f"rule {rule.name!r}: kept {unparsed} line(s) with no readable timestamp")
    keep = [rows[i][0] for i in range(len(rows)) if not drop[i]]
    keep = [l if l.endswith(("\n", "\r")) else l + "\n" for l in keep]
    removed = sum(drop)
    if removed == 0:
        return None
    return RecordAction(rule.name, path.relative_to(policy.root).as_posix(), len(rows), removed,
                        unparsed, {k: v for k, v in counts.items() if v}, keep)


def build_plan(policy: Policy, now: Optional[float] = None) -> Plan:
    """Compute what the policy would remove, without changing anything.

    Each file is governed by the *first* files-rule whose include/exclude globs
    match it (firewall-style ordering). Files matching a top-level ``protect``
    glob are never touched.
    """
    now = time.time() if now is None else now
    warnings: List[str] = []
    if not policy.root.is_dir():
        raise PolicyError(f"data root does not exist or is not a directory: {policy.root}")
    files = _scan(policy, warnings)
    buckets: Dict[str, List[Tuple[str, Path, os.stat_result]]] = {r.name: [] for r in policy.rules}
    for item in files:
        rel = item[0]
        if policy.is_protected(rel):
            continue
        for rule in policy.rules:
            if rule.type == "files" and rule.matches(rel):
                buckets[rule.name].append(item)
                break
    file_actions: List[FileAction] = []
    record_actions: List[RecordAction] = []
    for rule in policy.rules:
        if rule.type == "files":
            file_actions.extend(_plan_file_rule(rule, buckets[rule.name], now))
        else:
            rel = (policy.root / rule.file).resolve().relative_to(policy.root).as_posix()
            if policy.is_protected(rel):
                warnings.append(f"rule {rule.name!r}: {rule.file} is protected; skipped")
                continue
            ra = _plan_records_rule(rule, policy, now, warnings)
            if ra:
                record_actions.append(ra)
    return Plan(policy, now, file_actions, record_actions, warnings)


# --------------------------------------------------------------------------
# Audit log (hash-chained JSON Lines)
# --------------------------------------------------------------------------

def _entry_hash(entry: Dict[str, Any]) -> str:
    body = {k: v for k, v in entry.items() if k != "hash"}
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


class AuditLog:
    def __init__(self, path: Path):
        self.path = path
        self.prev = GENESIS_HASH
        if path.exists():
            last = None
            with open(path, "r", encoding="utf-8") as f:
                for line in f:
                    if line.strip():
                        last = line
            if last is not None:
                self.prev = json.loads(last)["hash"]

    def append(self, entry: Dict[str, Any]) -> Dict[str, Any]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        entry = dict(entry, prev=self.prev)
        entry["hash"] = _entry_hash(entry)
        with open(self.path, "a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(entry, sort_keys=True) + "\n")
            f.flush()
            os.fsync(f.fileno())
        self.prev = entry["hash"]
        return entry


def verify_audit_log(path: os.PathLike) -> Tuple[bool, int, str]:
    """Check the hash chain. Returns (ok, entries_checked, message)."""
    p = Path(path)
    if not p.exists():
        return True, 0, "no audit log yet"
    prev = GENESIS_HASH
    n = 0
    with open(p, "r", encoding="utf-8") as f:
        for lineno, line in enumerate(f, 1):
            if not line.strip():
                continue
            try:
                e = json.loads(line)
            except json.JSONDecodeError:
                return False, n, f"line {lineno}: not valid JSON"
            if e.get("prev") != prev:
                return False, n, f"line {lineno}: chain broken (prev hash mismatch)"
            if e.get("hash") != _entry_hash(e):
                return False, n, f"line {lineno}: entry was modified (hash mismatch)"
            prev = e["hash"]
            n += 1
    return True, n, f"{n} entries verified"


# --------------------------------------------------------------------------
# Enforcement
# --------------------------------------------------------------------------

@dataclass
class Result:
    done: List[Dict[str, Any]]
    errors: List[str]
    warnings: List[str]

    def to_dict(self) -> Dict[str, Any]:
        return {"done": self.done, "errors": self.errors, "warnings": self.warnings}


def _atomic_write_lines(path: Path, lines: List[str]) -> None:
    fd, tmp = tempfile.mkstemp(prefix=".retention-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.writelines(lines)
            f.flush()
            os.fsync(f.fileno())
        shutil.copymode(str(path), tmp)
        os.replace(tmp, str(path))
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _remove_empty_dirs(start: Path, root: Path) -> None:
    d = start
    while d != root and _inside(root, d):
        try:
            d.rmdir()
        except OSError:
            return
        d = d.parent


def enforce(policy: Policy, plan: Optional[Plan] = None, now: Optional[float] = None,
            prune_empty_dirs: bool = True) -> Result:
    """Apply a plan (computed now if not given). Every change is written to the audit log.

    Before each change the file is re-checked: if it was modified after
    planning it is left alone and reported as an error, so a stale plan can't
    destroy fresh data.
    """
    plan = plan or build_plan(policy, now)
    log = AuditLog(policy.audit_log)
    done: List[Dict[str, Any]] = []
    errors: List[str] = []
    base = {"agent_id": policy.agent_id, "policy_sha256": policy.digest}

    for a in plan.files:
        full = (policy.root / a.path)
        try:
            if full.is_symlink() or not _inside(policy.root, full.resolve()):
                raise OSError("path is a symlink or escapes the data root")
            st = full.stat()
            if st.st_mtime != a.mtime or st.st_size != a.size:
                raise OSError("file changed since the plan was made")
            digest = _sha256_file(full)
            entry = dict(base, ts=_iso(time.time()), rule=a.rule, action=a.action, path=a.path,
                         size=a.size, sha256=digest, reasons=a.reasons)
            if a.action == "archive":
                dest = policy.archive_dir / a.path
                dest.parent.mkdir(parents=True, exist_ok=True)
                if dest.exists():
                    dest = dest.with_name(f"{dest.name}.{int(time.time())}")
                shutil.move(str(full), str(dest))
                entry["archived_to"] = dest.relative_to(policy.archive_dir).as_posix()
            else:
                full.unlink()
            done.append(log.append(entry))
            if prune_empty_dirs:
                _remove_empty_dirs(full.parent, policy.root)
        except OSError as e:
            errors.append(f"{a.path}: {e}")

    for r in plan.records:
        full = policy.root / r.path
        try:
            if full.is_symlink():
                raise OSError("records file is a symlink")
            before = _sha256_file(full)
            # Re-plan this file right before writing so appends since planning aren't lost.
            rule = next(x for x in policy.rules if x.name == r.rule)
            fresh = _plan_records_rule(rule, policy, plan.now, [])
            if fresh is None:
                continue
            _atomic_write_lines(full, fresh.keep_lines)
            entry = dict(base, ts=_iso(time.time()), rule=r.rule, action="prune_records",
                         path=r.path, records_removed=fresh.remove, records_total=fresh.total,
                         sha256_before=before, sha256_after=_sha256_file(full),
                         reasons=fresh.reasons)
            done.append(log.append(entry))
        except OSError as e:
            errors.append(f"{r.path}: {e}")

    return Result(done, errors, list(plan.warnings))


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

EXAMPLE_POLICY = {
    "version": 1,
    "agent_id": "agent-example-001",
    "description": "Retention rules this agent sets for its own working data.",
    "root": "./agent-data",
    "audit_log": ".retention/audit.jsonl",
    "archive_dir": ".retention/archive",
    "protect": ["identity/**", "**/*.keep"],
    "rules": [
        {"name": "scratch", "type": "files", "include": ["scratch/**"],
         "max_age": "1d", "action": "delete"},
        {"name": "transcripts", "type": "files", "include": ["transcripts/*.json"],
         "max_age": "30d", "max_count": 500, "keep_min": 10, "action": "archive"},
        {"name": "cache", "type": "files", "include": ["cache/**"], "exclude": ["cache/index.json"],
         "max_total_size": "200MB", "action": "delete"},
        {"name": "memory", "type": "records", "file": "memory/events.jsonl",
         "timestamp_field": "ts", "max_age": "90d", "max_records": 10000},
    ],
}


def _human(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.0f}{unit}" if unit == "B" else f"{n:.1f}{unit}"
        n /= 1024.0
    return f"{n:.1f}TB"


def _print_plan(plan: Plan) -> None:
    d = plan.to_dict()
    print(f"agent: {d['agent_id']}   root: {d['root']}")
    if not plan.files and not plan.records:
        print("nothing to do: all data is within policy")
    for a in plan.files:
        print(f"  {a.action:8} {a.path}  ({_human(a.size)}; {a.rule}: {', '.join(a.reasons)})")
    for r in plan.records:
        print(f"  prune    {r.path}  ({r.remove}/{r.total} records; {r.rule})")
    s = d["summary"]
    print(f"total: {s['files']} file(s), {_human(s['bytes'])}, {s['records']} record(s)")
    for w in plan.warnings:
        print(f"warning: {w}", file=sys.stderr)


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="agent-retention",
                                 description="Define and enforce an AI agent's own data retention policy.")
    ap.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("init", help="write an example policy to edit")
    p.add_argument("policy")
    p.add_argument("--force", action="store_true", help="overwrite an existing file")

    for name, hlp in (("validate", "check a policy for errors"),
                      ("plan", "show what would be removed (changes nothing)"),
                      ("enforce", "apply the policy and write the audit log"),
                      ("verify-audit", "check the audit log's hash chain")):
        p = sub.add_parser(name, help=hlp)
        p.add_argument("policy")
        p.add_argument("--root", help="override the policy's root directory")
        p.add_argument("--json", action="store_true", help="machine-readable output")
        if name in ("plan", "enforce"):
            p.add_argument("--now", help="evaluate ages as of this ISO-8601 time (testing/replay)")
        if name == "enforce":
            p.add_argument("--yes", action="store_true", help="required: confirm changes")

    args = ap.parse_args(argv)

    if args.cmd == "init":
        target = Path(args.policy)
        if target.exists() and not args.force:
            print(f"error: {target} exists (use --force)", file=sys.stderr)
            return EXIT_ERRORS
        target.write_text(json.dumps(EXAMPLE_POLICY, indent=2) + "\n", encoding="utf-8")
        print(f"wrote {target}; edit agent_id, root and rules, then run: validate {target}")
        return EXIT_OK

    try:
        policy = load_policy(args.policy, args.root)
    except PolicyError as e:
        if getattr(args, "json", False):
            print(json.dumps({"ok": False, "error": str(e)}))
        else:
            print(f"policy error: {e}", file=sys.stderr)
        return EXIT_BAD_POLICY

    if args.cmd == "validate":
        info = {"ok": True, "agent_id": policy.agent_id, "root": str(policy.root),
                "rules": [r.name for r in policy.rules], "policy_sha256": policy.digest}
        if not policy.root.is_dir():
            info["warning"] = "root directory does not exist yet"
        if args.json:
            print(json.dumps(info))
        else:
            print(f"ok: {len(policy.rules)} rule(s) for agent {policy.agent_id} on {policy.root}")
            if "warning" in info:
                print(f"warning: {info['warning']}", file=sys.stderr)
        return EXIT_OK

    if args.cmd == "verify-audit":
        ok, n, msg = verify_audit_log(policy.audit_log)
        if args.json:
            print(json.dumps({"ok": ok, "entries": n, "message": msg}))
        else:
            print(("ok: " if ok else "TAMPERED: ") + msg)
        return EXIT_OK if ok else EXIT_AUDIT_TAMPERED

    now = None
    if args.now:
        now = parse_timestamp(args.now)
        if now is None:
            print(f"error: bad --now value {args.now!r}", file=sys.stderr)
            return EXIT_ERRORS
    try:
        plan = build_plan(policy, now)
    except PolicyError as e:
        print(json.dumps({"ok": False, "error": str(e)}) if args.json else f"error: {e}",
              file=sys.stdout if args.json else sys.stderr)
        return EXIT_ERRORS

    if args.cmd == "plan":
        if args.json:
            print(json.dumps(plan.to_dict(), indent=2))
        else:
            _print_plan(plan)
        return EXIT_OK

    # enforce
    if not args.yes:
        if not args.json:
            _print_plan(plan)
            print("dry run only: re-run with --yes to apply", file=sys.stderr)
        else:
            print(json.dumps(dict(plan.to_dict(), applied=False)))
        return EXIT_OK
    ok, _n, msg = verify_audit_log(policy.audit_log)
    if not ok:
        print(f"error: audit log failed verification ({msg}); refusing to append", file=sys.stderr)
        return EXIT_AUDIT_TAMPERED
    result = enforce(policy, plan)
    if args.json:
        print(json.dumps(dict(result.to_dict(), applied=True), indent=2))
    else:
        for e in result.done:
            print(f"  {e['action']:13} {e['path']}")
        print(f"applied {len(result.done)} change(s); audit log: {policy.audit_log}")
        for w in result.warnings:
            print(f"warning: {w}", file=sys.stderr)
        for err in result.errors:
            print(f"error: {err}", file=sys.stderr)
    return EXIT_ERRORS if result.errors else EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
