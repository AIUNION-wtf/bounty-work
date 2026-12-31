#!/usr/bin/env python3
"""exitlog - Agent Exit-Log Exporter and Verifier.

Exports an AI agent's identity, state, tool history and permissions into a
single portable JSON package ("exit log"), sealed with:

  * a SHA-256 hash chain over every tool-history entry,
  * SHA-256 digests of every other section, collected in a manifest,
  * an optional Ed25519 signature over the manifest (pure-Python RFC 8032).

The verifier re-derives every digest, walks the chain, checks the signature
(optionally against a pinned public key) and runs completeness checks:
required sections, counts, contiguous sequence numbers, call/result pairing,
declared open calls, timestamp order, and tool use vs. granted permissions.

Standard library only. Python 3.9+.

Usage:
  python exitlog.py keygen  -o key.json
  python exitlog.py export  agent_snapshot.json -o package.json [--key key.json]
  python exitlog.py verify  package.json [--pubkey HEX] [--require-signature] [--strict] [--json]
  python exitlog.py inspect package.json

Exit codes: 0 = ok / verified, 1 = verification failed, 2 = usage or input error.
"""

from __future__ import annotations

import argparse
import atexit
import fnmatch
import hashlib
import json
import os
import signal
import sys
import threading
import uuid
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

__version__ = "1.0.0"

FORMAT = "agent-exit-log"
FORMAT_VERSION = 1
GENESIS_HASH = "0" * 64
REQUIRED_SECTIONS = ("agent", "state", "permissions", "tool_history")
TOP_LEVEL_KEYS = {"format", "format_version", "manifest", "seal"} | set(REQUIRED_SECTIONS)
REDACTION_KEY = "$redacted"


# ---------------------------------------------------------------------------
# Canonical encoding and hashing
# ---------------------------------------------------------------------------

def canonical(obj: Any) -> bytes:
    """Deterministic JSON encoding used for every digest and signature.

    Keys sorted, no insignificant whitespace, UTF-8, NaN/Infinity rejected.
    """
    return json.dumps(obj, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, allow_nan=False).encode("utf-8")


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def digest(obj: Any) -> str:
    return sha256_hex(canonical(obj))


def chain_entry_hash(seq: int, prev: str, event: Any) -> str:
    return digest({"seq": seq, "prev": prev, "event": event})


def build_chain(events: Iterable[Any]) -> List[Dict[str, Any]]:
    """Wrap raw events into hash-chained entries."""
    chain: List[Dict[str, Any]] = []
    prev = GENESIS_HASH
    for seq, event in enumerate(events):
        h = chain_entry_hash(seq, prev, event)
        chain.append({"seq": seq, "prev": prev, "event": event, "hash": h})
        prev = h
    return chain


# ---------------------------------------------------------------------------
# Ed25519 (RFC 8032, section 5.1 / 6). Pure Python, NOT constant time:
# fine for sealing evidence on a machine you control, not for signing on a
# host where an attacker can measure signing time.
# ---------------------------------------------------------------------------

_P = 2 ** 255 - 19
_Q = 2 ** 252 + 27742317777372353535851937790883648493


def _inv(x: int) -> int:
    return pow(x, _P - 2, _P)


_D = -121665 * _inv(121666) % _P
_SQRT_M1 = pow(2, (_P - 1) // 4, _P)


def _add(P1, P2):
    A = (P1[1] - P1[0]) * (P2[1] - P2[0]) % _P
    B = (P1[1] + P1[0]) * (P2[1] + P2[0]) % _P
    C = 2 * P1[3] * P2[3] * _D % _P
    D = 2 * P1[2] * P2[2] % _P
    E, F, G, H = B - A, D - C, D + C, B + A
    return (E * F % _P, G * H % _P, F * G % _P, E * H % _P)


def _mul(s: int, P1):
    R = (0, 1, 1, 0)
    while s > 0:
        if s & 1:
            R = _add(R, P1)
        P1 = _add(P1, P1)
        s >>= 1
    return R


def _equal(P1, P2) -> bool:
    if (P1[0] * P2[2] - P2[0] * P1[2]) % _P != 0:
        return False
    return (P1[1] * P2[2] - P2[1] * P1[2]) % _P == 0


def _recover_x(y: int, sign: int) -> Optional[int]:
    if y >= _P:
        return None
    x2 = (y * y - 1) * _inv(_D * y * y + 1) % _P
    if x2 == 0:
        return None if sign else 0
    x = pow(x2, (_P + 3) // 8, _P)
    if (x * x - x2) % _P != 0:
        x = x * _SQRT_M1 % _P
    if (x * x - x2) % _P != 0:
        return None
    if (x & 1) != sign:
        x = _P - x
    return x


_GY = 4 * _inv(5) % _P
_GX = _recover_x(_GY, 0)
_G = (_GX, _GY, 1, _GX * _GY % _P)


def _compress(P1) -> bytes:
    zinv = _inv(P1[2])
    x = P1[0] * zinv % _P
    y = P1[1] * zinv % _P
    return int.to_bytes(y | ((x & 1) << 255), 32, "little")


def _decompress(s: bytes):
    if len(s) != 32:
        return None
    y = int.from_bytes(s, "little")
    sign = y >> 255
    y &= (1 << 255) - 1
    x = _recover_x(y, sign)
    if x is None:
        return None
    return (x, y, 1, x * y % _P)


def _expand(seed: bytes) -> Tuple[int, bytes]:
    if len(seed) != 32:
        raise ValueError("Ed25519 seed must be 32 bytes")
    h = hashlib.sha512(seed).digest()
    a = int.from_bytes(h[:32], "little")
    a &= (1 << 254) - 8
    a |= 1 << 254
    return a, h[32:]


def _h_modq(data: bytes) -> int:
    return int.from_bytes(hashlib.sha512(data).digest(), "little") % _Q


def ed25519_public_key(seed: bytes) -> bytes:
    a, _ = _expand(seed)
    return _compress(_mul(a, _G))


def ed25519_sign(seed: bytes, msg: bytes) -> bytes:
    a, prefix = _expand(seed)
    A = _compress(_mul(a, _G))
    r = _h_modq(prefix + msg)
    Rs = _compress(_mul(r, _G))
    k = _h_modq(Rs + A + msg)
    s = (r + k * a) % _Q
    return Rs + int.to_bytes(s, 32, "little")


def ed25519_verify(public: bytes, msg: bytes, sig: bytes) -> bool:
    if len(public) != 32 or len(sig) != 64:
        return False
    A = _decompress(public)
    if A is None:
        return False
    Rs = sig[:32]
    R = _decompress(Rs)
    if R is None:
        return False
    s = int.from_bytes(sig[32:], "little")
    if s >= _Q:
        return False
    k = _h_modq(Rs + public + msg)
    return _equal(_mul(s, _G), _add(R, _mul(k, A)))


# ---------------------------------------------------------------------------
# Keys
# ---------------------------------------------------------------------------

def generate_key(seed: Optional[bytes] = None) -> Dict[str, str]:
    seed = seed if seed is not None else os.urandom(32)
    return {"alg": "ed25519", "seed": seed.hex(),
            "public_key": ed25519_public_key(seed).hex()}


def load_key(path: str) -> bytes:
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    if data.get("alg") != "ed25519" or "seed" not in data:
        raise ValueError(f"{path}: not an ed25519 key file")
    seed = bytes.fromhex(data["seed"])
    if len(seed) != 32:
        raise ValueError(f"{path}: seed must be 32 bytes (64 hex chars)")
    return seed


# ---------------------------------------------------------------------------
# Time helpers
# ---------------------------------------------------------------------------

def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def parse_ts(value: Any) -> Optional[datetime]:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if text.endswith("Z") or text.endswith("z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


# ---------------------------------------------------------------------------
# Redaction
# ---------------------------------------------------------------------------

def _matches(key: str, patterns: Iterable[str]) -> bool:
    k = key.lower()
    return any(fnmatch.fnmatchcase(k, p.lower()) for p in patterns)


def redact(obj: Any, patterns: List[str], path: str,
           found: List[str], secrets: Dict[str, Dict[str, str]]) -> Any:
    """Replace values whose key matches a pattern with a salted commitment.

    The commitment is sha256(salt || canonical(value)). Salts go to `secrets`
    (keep that file private) so the original value can later be proven.
    """
    if isinstance(obj, dict):
        out = {}
        for key, value in obj.items():
            child = f"{path}.{key}" if path else key
            if patterns and _matches(str(key), patterns):
                salt = os.urandom(16).hex()
                commitment = sha256_hex(bytes.fromhex(salt) + canonical(value))
                out[key] = {REDACTION_KEY: "sha256:" + commitment}
                found.append(child)
                secrets[child] = {"salt": salt, "commitment": commitment}
            else:
                out[key] = redact(value, patterns, child, found, secrets)
        return out
    if isinstance(obj, list):
        return [redact(v, patterns, f"{path}[{i}]", found, secrets) for i, v in enumerate(obj)]
    return obj


def find_redactions(obj: Any, path: str = "") -> List[str]:
    found: List[str] = []
    if isinstance(obj, dict):
        if set(obj.keys()) == {REDACTION_KEY}:
            return [path]
        for key, value in obj.items():
            found += find_redactions(value, f"{path}.{key}" if path else key)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            found += find_redactions(v, f"{path}[{i}]")
    return found


def verify_redaction(package: Dict[str, Any], path: str, value: Any, salt_hex: str) -> bool:
    """Prove that `value` is what was redacted at `path` (needs the private salt)."""
    marker = _get_path(package, path)
    if not isinstance(marker, dict) or REDACTION_KEY not in marker:
        return False
    expected = "sha256:" + sha256_hex(bytes.fromhex(salt_hex) + canonical(value))
    return marker[REDACTION_KEY] == expected


def _get_path(obj: Any, path: str) -> Any:
    import re
    for part in re.findall(r"[^.\[\]]+|\[\d+\]", path):
        if part.startswith("["):
            obj = obj[int(part[1:-1])]
        else:
            obj = obj[part]
    return obj


# ---------------------------------------------------------------------------
# Export
# ---------------------------------------------------------------------------

def open_calls(events: List[Dict[str, Any]]) -> List[str]:
    calls: Dict[str, None] = {}
    for ev in events:
        if not isinstance(ev, dict):
            continue
        if ev.get("type") == "tool_call" and "call_id" in ev:
            calls[str(ev["call_id"])] = None
        elif ev.get("type") == "tool_result" and "call_id" in ev:
            calls.pop(str(ev["call_id"]), None)
    return list(calls)


def export_package(snapshot: Dict[str, Any], *, reason: str = "unspecified",
                   signing_seed: Optional[bytes] = None,
                   redact_patterns: Optional[List[str]] = None,
                   exported_at: Optional[str] = None,
                   redaction_secrets: Optional[Dict[str, Dict[str, str]]] = None
                   ) -> Dict[str, Any]:
    """Build a sealed exit-log package from an agent snapshot dict.

    The snapshot needs: agent (dict with "id"), state (dict),
    permissions (list), tool_history (list of event dicts).
    """
    missing = [s for s in REQUIRED_SECTIONS if s not in snapshot]
    if missing:
        raise ValueError("snapshot is missing required section(s): " + ", ".join(missing))
    if not isinstance(snapshot["agent"], dict) or not snapshot["agent"].get("id"):
        raise ValueError("snapshot.agent must be an object with a non-empty 'id'")
    if not isinstance(snapshot["state"], dict):
        raise ValueError("snapshot.state must be an object")
    if not isinstance(snapshot["permissions"], list):
        raise ValueError("snapshot.permissions must be a list")
    if not isinstance(snapshot["tool_history"], list):
        raise ValueError("snapshot.tool_history must be a list")

    patterns = list(redact_patterns or [])
    found: List[str] = []
    secrets = redaction_secrets if redaction_secrets is not None else {}
    agent = redact(snapshot["agent"], patterns, "agent", found, secrets)
    state = redact(snapshot["state"], patterns, "state", found, secrets)
    permissions = redact(snapshot["permissions"], patterns, "permissions", found, secrets)
    events = [redact(ev, patterns, f"tool_history[{i}].event", found, secrets)
              for i, ev in enumerate(snapshot["tool_history"])]
    chain = build_chain(events)

    manifest = {
        "format": FORMAT,
        "format_version": FORMAT_VERSION,
        "agent_id": str(agent["id"]),
        "exported_at": exported_at or utc_now(),
        "exporter": f"exitlog.py {__version__}",
        "reason": reason,
        "sections": {
            "agent": {"sha256": digest(agent)},
            "state": {"sha256": digest(state), "keys": len(state)},
            "permissions": {"sha256": digest(permissions), "count": len(permissions)},
            "tool_history": {
                "count": len(chain),
                "chain": "sha256-linked/v1",
                "genesis": GENESIS_HASH,
                "head": chain[-1]["hash"] if chain else GENESIS_HASH,
            },
        },
        "open_calls": open_calls(events),
        "redactions": sorted(found),
    }
    manifest_bytes = canonical(manifest)
    seal: Dict[str, Any] = {"manifest_sha256": sha256_hex(manifest_bytes), "signature": None}
    if signing_seed is not None:
        seal["signature"] = {
            "alg": "ed25519",
            "public_key": ed25519_public_key(signing_seed).hex(),
            "value": ed25519_sign(signing_seed, manifest_bytes).hex(),
        }
    return {
        "format": FORMAT,
        "format_version": FORMAT_VERSION,
        "manifest": manifest,
        "agent": agent,
        "state": state,
        "permissions": permissions,
        "tool_history": chain,
        "seal": seal,
    }


# ---------------------------------------------------------------------------
# Verify
# ---------------------------------------------------------------------------

class Report:
    def __init__(self) -> None:
        self.findings: List[Dict[str, str]] = []
        self.checks: List[str] = []

    def error(self, code: str, msg: str) -> None:
        self.findings.append({"level": "error", "code": code, "message": msg})

    def warn(self, code: str, msg: str) -> None:
        self.findings.append({"level": "warning", "code": code, "message": msg})

    def passed(self, name: str) -> None:
        self.checks.append(name)

    @property
    def errors(self) -> List[Dict[str, str]]:
        return [f for f in self.findings if f["level"] == "error"]

    @property
    def warnings(self) -> List[Dict[str, str]]:
        return [f for f in self.findings if f["level"] == "warning"]

    def ok(self, strict: bool = False) -> bool:
        return not self.errors and not (strict and self.warnings)

    def codes(self) -> List[str]:
        return [f["code"] for f in self.findings]


def _check_permissions(pkg: Dict[str, Any], events: List[Any], rep: Report) -> None:
    perms = pkg.get("permissions")
    if not isinstance(perms, list):
        return
    good = []
    for i, p in enumerate(perms):
        if not isinstance(p, dict) or not isinstance(p.get("tool"), str) or "id" not in p:
            rep.error("PERMISSION_MALFORMED",
                      f"permissions[{i}] needs at least 'id' and 'tool' (string pattern)")
            continue
        for field in ("granted_at", "expires_at", "revoked_at"):
            if field in p and p[field] is not None and parse_ts(p[field]) is None:
                rep.error("PERMISSION_BAD_TIME", f"permissions[{i}].{field} is not an ISO-8601 time")
        good.append(p)
    ids = [str(p["id"]) for p in good]
    if len(ids) != len(set(ids)):
        rep.error("PERMISSION_DUPLICATE_ID", "permission ids are not unique")

    uncovered = 0
    for entry_i, ev in enumerate(events):
        if not isinstance(ev, dict) or ev.get("type") != "tool_call" or not isinstance(ev.get("tool"), str):
            continue
        ts = parse_ts(ev.get("ts"))
        matching = [p for p in good if fnmatch.fnmatchcase(ev["tool"], p["tool"])]
        if not matching:
            uncovered += 1
            rep.warn("TOOL_NOT_PERMITTED",
                     f"tool_history[{entry_i}] calls '{ev['tool']}' but no permission covers it")
            continue
        if ts is None:
            continue
        active = False
        for p in matching:
            start = parse_ts(p.get("granted_at")) if p.get("granted_at") else None
            ends = [parse_ts(p[f]) for f in ("expires_at", "revoked_at") if p.get(f)]
            ends = [e for e in ends if e is not None]
            end = min(ends) if ends else None
            if (start is None or ts >= start) and (end is None or ts < end):
                active = True
                break
        if not active:
            uncovered += 1
            rep.warn("TOOL_PERMISSION_INACTIVE",
                     f"tool_history[{entry_i}] calls '{ev['tool']}' outside every matching grant's validity window")
    if uncovered == 0:
        rep.passed("every tool call is covered by an active permission")


def _check_events(events: List[Any], manifest: Dict[str, Any], rep: Report) -> None:
    call_ids: Dict[str, int] = {}
    results_seen: Dict[str, int] = {}
    last_ts: Optional[datetime] = None
    problems = 0
    for i, ev in enumerate(events):
        if not isinstance(ev, dict):
            rep.error("EVENT_MALFORMED", f"tool_history[{i}].event is not an object")
            problems += 1
            continue
        if not isinstance(ev.get("type"), str):
            rep.error("EVENT_NO_TYPE", f"tool_history[{i}].event has no 'type'")
            problems += 1
        ts = parse_ts(ev.get("ts"))
        if ts is None:
            rep.error("EVENT_BAD_TIME", f"tool_history[{i}].event.ts missing or not ISO-8601")
            problems += 1
        else:
            if last_ts is not None and ts < last_ts:
                rep.warn("EVENT_TIME_REGRESSION", f"tool_history[{i}] is timestamped before the previous entry")
                problems += 1
            last_ts = ts
        etype = ev.get("type")
        if etype == "tool_call":
            cid = ev.get("call_id")
            if cid is None or not isinstance(ev.get("tool"), str):
                rep.error("CALL_MALFORMED", f"tool_history[{i}] tool_call needs 'call_id' and 'tool'")
                problems += 1
                continue
            if str(cid) in call_ids:
                rep.error("CALL_DUPLICATE_ID", f"tool_history[{i}] reuses call_id '{cid}'")
                problems += 1
            call_ids[str(cid)] = i
        elif etype == "tool_result":
            cid = ev.get("call_id")
            if cid is None or str(cid) not in call_ids:
                rep.error("RESULT_WITHOUT_CALL",
                          f"tool_history[{i}] tool_result refers to unknown or later call_id '{cid}'")
                problems += 1
                continue
            if str(cid) in results_seen:
                rep.error("RESULT_DUPLICATE", f"tool_history[{i}] is a second result for call_id '{cid}'")
                problems += 1
            results_seen[str(cid)] = i
    unmatched = [c for c in call_ids if c not in results_seen]
    declared = manifest.get("open_calls")
    if not isinstance(declared, list):
        rep.error("OPEN_CALLS_MISSING", "manifest.open_calls is missing")
    elif sorted(map(str, declared)) != sorted(unmatched):
        rep.error("OPEN_CALLS_MISMATCH",
                  f"manifest declares open calls {sorted(map(str, declared))} but the history has {sorted(unmatched)}")
    else:
        if unmatched:
            rep.warn("OPEN_CALLS",
                     f"{len(unmatched)} tool call(s) were still in flight at export: {', '.join(unmatched)}")
        rep.passed("tool calls and results pair up; open calls match the manifest")
    if problems == 0:
        rep.passed("every event is well-formed and in time order")


def verify_package(pkg: Any, *, pubkey: Optional[str] = None,
                   require_signature: bool = False) -> Report:
    rep = Report()
    if not isinstance(pkg, dict):
        rep.error("NOT_AN_OBJECT", "package is not a JSON object")
        return rep
    if pkg.get("format") != FORMAT or pkg.get("format_version") != FORMAT_VERSION:
        rep.error("FORMAT", f"expected format {FORMAT!r} version {FORMAT_VERSION}")
    missing = [k for k in ("manifest", "seal") + REQUIRED_SECTIONS if k not in pkg]
    if missing:
        rep.error("MISSING_SECTION", "missing: " + ", ".join(missing))
    else:
        rep.passed("all required sections present")
    extra = sorted(set(pkg) - TOP_LEVEL_KEYS)
    if extra:
        rep.warn("UNSEALED_DATA", "top-level keys not covered by the seal: " + ", ".join(extra))
    manifest = pkg.get("manifest")
    seal = pkg.get("seal")
    if not isinstance(manifest, dict) or not isinstance(seal, dict):
        rep.error("MANIFEST", "manifest and seal must be objects")
        return rep

    # 1. Seal: manifest digest + signature
    manifest_bytes = canonical(manifest)
    if seal.get("manifest_sha256") != sha256_hex(manifest_bytes):
        rep.error("MANIFEST_DIGEST", "manifest does not match seal.manifest_sha256 (manifest altered)")
    else:
        rep.passed("manifest digest matches seal")
    if manifest.get("format") != pkg.get("format") or manifest.get("format_version") != pkg.get("format_version"):
        rep.error("FORMAT_MISMATCH", "top-level format fields differ from the sealed manifest")

    sig = seal.get("signature")
    if sig is None:
        if require_signature or pubkey:
            rep.error("SIGNATURE_MISSING", "package is not signed")
        else:
            rep.warn("UNSIGNED", "package is not signed: digests prove internal consistency only; "
                                 "anchor seal.manifest_sha256 somewhere external to make it tamper-evident")
    elif not isinstance(sig, dict) or sig.get("alg") != "ed25519":
        rep.error("SIGNATURE_ALG", "unsupported signature algorithm")
    else:
        try:
            pk = bytes.fromhex(sig.get("public_key", ""))
            sv = bytes.fromhex(sig.get("value", ""))
        except ValueError:
            pk, sv = b"", b""
        if not ed25519_verify(pk, manifest_bytes, sv):
            rep.error("SIGNATURE_INVALID", "Ed25519 signature does not verify against the manifest")
        else:
            rep.passed("Ed25519 signature valid")
        if pubkey and pubkey.lower() != sig.get("public_key", "").lower():
            rep.error("SIGNER_MISMATCH", f"signed by {sig.get('public_key')} but expected {pubkey.lower()}")
        elif pubkey:
            rep.passed("signer matches pinned public key")

    sections = manifest.get("sections")
    if not isinstance(sections, dict):
        rep.error("MANIFEST", "manifest.sections missing")
        return rep

    # 2. Section digests and counts
    for name in ("agent", "state", "permissions"):
        if name not in pkg:
            continue
        meta = sections.get(name) or {}
        if meta.get("sha256") != digest(pkg[name]):
            rep.error("SECTION_DIGEST", f"section '{name}' does not match its manifest digest (altered)")
        else:
            rep.passed(f"section '{name}' digest matches")
    if isinstance(pkg.get("permissions"), list) and \
            (sections.get("permissions") or {}).get("count") != len(pkg["permissions"]):
        rep.error("COUNT_MISMATCH", "permissions count differs from manifest")
    if isinstance(pkg.get("state"), dict) and \
            (sections.get("state") or {}).get("keys") != len(pkg["state"]):
        rep.error("COUNT_MISMATCH", "state key count differs from manifest")
    if isinstance(pkg.get("agent"), dict) and str(pkg["agent"].get("id")) != manifest.get("agent_id"):
        rep.error("AGENT_ID_MISMATCH", "agent.id differs from manifest.agent_id")

    # 3. Hash chain
    chain = pkg.get("tool_history")
    events: List[Any] = []
    th = sections.get("tool_history") or {}
    if not isinstance(chain, list):
        rep.error("CHAIN_MALFORMED", "tool_history must be a list")
    else:
        prev = th.get("genesis", GENESIS_HASH)
        if prev != GENESIS_HASH:
            rep.error("CHAIN_GENESIS", "unexpected genesis hash")
        chain_ok = True
        for i, entry in enumerate(chain):
            if not isinstance(entry, dict) or not {"seq", "prev", "event", "hash"} <= set(entry):
                rep.error("CHAIN_MALFORMED", f"tool_history[{i}] is not a chain entry")
                chain_ok = False
                break
            if entry["seq"] != i:
                rep.error("CHAIN_SEQUENCE", f"tool_history[{i}] has seq {entry['seq']} (gap or reorder)")
                chain_ok = False
            if entry["prev"] != prev:
                rep.error("CHAIN_BROKEN", f"tool_history[{i}].prev does not link to the previous entry")
                chain_ok = False
            if chain_entry_hash(entry["seq"], entry["prev"], entry["event"]) != entry["hash"]:
                rep.error("CHAIN_ENTRY_HASH", f"tool_history[{i}] content does not match its hash (altered)")
                chain_ok = False
            prev = entry["hash"]
            events.append(entry["event"])
        if th.get("count") != len(chain):
            rep.error("CHAIN_COUNT", f"manifest says {th.get('count')} entries, package has {len(chain)} "
                                     "(entries added or truncated)")
            chain_ok = False
        if th.get("head") != prev:
            rep.error("CHAIN_HEAD", "last entry hash does not match manifest chain head")
            chain_ok = False
        if chain_ok:
            rep.passed(f"hash chain intact ({len(chain)} entries)")

    # 4. Completeness of history and permissions
    _check_events(events, manifest, rep)
    _check_permissions(pkg, events, rep)

    # 5. Redactions declared == redactions present
    present = sorted(find_redactions({k: pkg.get(k) for k in REQUIRED_SECTIONS if k != "tool_history"}) +
                     [p for i, e in enumerate(events) for p in find_redactions(e, f"tool_history[{i}].event")])
    declared = manifest.get("redactions")
    if not isinstance(declared, list) or sorted(declared) != present:
        rep.error("REDACTION_MISMATCH", f"manifest declares redactions {declared} but package contains {present}")
    else:
        if present:
            rep.warn("REDACTED", f"{len(present)} value(s) are redacted (salted commitments): {', '.join(present)}")
        rep.passed("declared redactions match the package")
    return rep


# ---------------------------------------------------------------------------
# Live recorder for a running agent
# ---------------------------------------------------------------------------

class ExitLogRecorder:
    """Collects state, permissions and tool history inside a running agent.

    The tool-history chain head is maintained live (`chain_head`), so it can be
    anchored externally while the agent runs; the exported package reproduces
    exactly the same chain. `install_exit_hooks()` writes the package on normal
    interpreter exit and on SIGTERM/SIGINT.
    """

    def __init__(self, agent: Dict[str, Any], clock: Callable[[], str] = utc_now) -> None:
        if not agent.get("id"):
            raise ValueError("agent needs an 'id'")
        self.agent = dict(agent)
        self.state: Dict[str, Any] = {}
        self.permissions: List[Dict[str, Any]] = []
        self.events: List[Dict[str, Any]] = []
        self.chain_head = GENESIS_HASH
        self._clock = clock
        self._lock = threading.RLock()
        self._exported = False

    def _append(self, event: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            event = json.loads(canonical(event))  # freeze a JSON-safe copy
            self.chain_head = chain_entry_hash(len(self.events), self.chain_head, event)
            self.events.append(event)
            return event

    def set_state(self, key: str, value: Any) -> None:
        with self._lock:
            self.state[key] = json.loads(canonical(value))

    def grant(self, tool: str, scope: str = "", expires_at: Optional[str] = None,
              perm_id: Optional[str] = None, granted_by: str = "") -> str:
        with self._lock:
            pid = perm_id or f"perm-{len(self.permissions) + 1}"
            now = self._clock()
            perm = {"id": pid, "tool": tool, "scope": scope, "granted_at": now,
                    "expires_at": expires_at, "revoked_at": None, "granted_by": granted_by}
            self.permissions.append(perm)
            self._append({"type": "permission_granted", "ts": now, "permission_id": pid, "tool": tool})
            return pid

    def revoke(self, perm_id: str) -> None:
        with self._lock:
            now = self._clock()
            for p in self.permissions:
                if p["id"] == perm_id:
                    p["revoked_at"] = now
                    self._append({"type": "permission_revoked", "ts": now, "permission_id": perm_id})
                    return
            raise KeyError(perm_id)

    def tool_call(self, tool: str, args: Optional[Dict[str, Any]] = None,
                  call_id: Optional[str] = None) -> str:
        cid = call_id or uuid.uuid4().hex[:12]
        self._append({"type": "tool_call", "ts": self._clock(), "call_id": cid,
                      "tool": tool, "args": args or {}})
        return cid

    def tool_result(self, call_id: str, result: Any = None, ok: bool = True) -> None:
        self._append({"type": "tool_result", "ts": self._clock(), "call_id": call_id,
                      "ok": ok, "result": result})

    def log(self, type_: str, **fields: Any) -> None:
        self._append({"type": type_, "ts": self._clock(), **fields})

    def snapshot(self) -> Dict[str, Any]:
        with self._lock:
            return json.loads(canonical({"agent": self.agent, "state": self.state,
                                         "permissions": self.permissions,
                                         "tool_history": self.events}))

    def export(self, path: Optional[str] = None, *, reason: str = "shutdown",
               signing_seed: Optional[bytes] = None,
               redact_patterns: Optional[List[str]] = None) -> Dict[str, Any]:
        with self._lock:
            pkg = export_package(self.snapshot(), reason=reason, signing_seed=signing_seed,
                                 redact_patterns=redact_patterns, exported_at=self._clock())
            if path:
                write_json(path, pkg)
            self._exported = True
            return pkg

    def install_exit_hooks(self, path: str, *, signing_seed: Optional[bytes] = None,
                           redact_patterns: Optional[List[str]] = None) -> None:
        def on_exit(reason: str) -> None:
            if not self._exported:
                self.export(path, reason=reason, signing_seed=signing_seed,
                            redact_patterns=redact_patterns)

        atexit.register(on_exit, "process-exit")
        if threading.current_thread() is threading.main_thread():
            for signame in ("SIGTERM", "SIGINT"):
                sig = getattr(signal, signame, None)
                if sig is None:
                    continue
                previous = signal.getsignal(sig)

                def handler(signum, frame, _prev=previous, _name=signame):
                    on_exit(f"signal:{_name}")
                    if callable(_prev):
                        _prev(signum, frame)
                    else:
                        raise SystemExit(128 + signum)

                signal.signal(sig, handler)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def read_json(path: str) -> Any:
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def write_json(path: str, obj: Any) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(obj, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
    os.replace(tmp, path)


def _print_report(rep: Report, strict: bool) -> None:
    for c in rep.checks:
        print(f"  PASS  {c}")
    for f in rep.findings:
        tag = "FAIL" if f["level"] == "error" else "WARN"
        print(f"  {tag}  [{f['code']}] {f['message']}")
    verdict = "VERIFIED" if rep.ok(strict) else "NOT VERIFIED"
    print(f"\n{verdict}: {len(rep.errors)} error(s), {len(rep.warnings)} warning(s)"
          + (" (strict: warnings fail)" if strict else ""))


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="exitlog", description="Agent exit-log exporter and verifier")
    ap.add_argument("--version", action="version", version=f"exitlog {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)

    k = sub.add_parser("keygen", help="create an Ed25519 signing key file")
    k.add_argument("-o", "--out", required=True)

    e = sub.add_parser("export", help="export an agent snapshot into a sealed package")
    e.add_argument("snapshot")
    e.add_argument("-o", "--out", required=True)
    e.add_argument("--key", help="Ed25519 key file from 'keygen' (signs the manifest)")
    e.add_argument("--reason", default="unspecified", help="why the agent is exiting")
    e.add_argument("--redact", action="append", default=[], metavar="KEY_PATTERN",
                   help="redact values under matching keys (glob, case-insensitive); repeatable")
    e.add_argument("--redaction-secrets", help="write redaction salts here (keep private)")
    e.add_argument("--exported-at", help="override export timestamp (for reproducible builds)")

    v = sub.add_parser("verify", help="verify completeness and tamper evidence")
    v.add_argument("package")
    v.add_argument("--pubkey", help="require this signer public key (hex)")
    v.add_argument("--require-signature", action="store_true")
    v.add_argument("--strict", action="store_true", help="treat warnings as failures")
    v.add_argument("--json", action="store_true", help="machine-readable output")

    i = sub.add_parser("inspect", help="summarise a package")
    i.add_argument("package")

    args = ap.parse_args(argv)
    try:
        if args.cmd == "keygen":
            if os.path.exists(args.out):
                print(f"refusing to overwrite {args.out}", file=sys.stderr)
                return 2
            key = generate_key()
            write_json(args.out, key)
            print(f"wrote {args.out}\npublic key: {key['public_key']}")
            return 0
        if args.cmd == "export":
            seed = load_key(args.key) if args.key else None
            secrets: Dict[str, Dict[str, str]] = {}
            pkg = export_package(read_json(args.snapshot), reason=args.reason, signing_seed=seed,
                                 redact_patterns=args.redact, exported_at=args.exported_at,
                                 redaction_secrets=secrets)
            write_json(args.out, pkg)
            if args.redaction_secrets:
                write_json(args.redaction_secrets, secrets)
            m = pkg["manifest"]
            print(f"exported {m['agent_id']} -> {args.out}")
            print(f"  tool history entries: {m['sections']['tool_history']['count']}")
            print(f"  chain head:           {m['sections']['tool_history']['head']}")
            print(f"  manifest sha256:      {pkg['seal']['manifest_sha256']}")
            print(f"  signed:               {'yes (' + pkg['seal']['signature']['public_key'] + ')' if seed else 'no'}")
            if m["redactions"]:
                print(f"  redacted:             {', '.join(m['redactions'])}")
            return 0
        if args.cmd == "verify":
            rep = verify_package(read_json(args.package), pubkey=args.pubkey,
                                 require_signature=args.require_signature)
            if args.json:
                print(json.dumps({"ok": rep.ok(args.strict), "checks": rep.checks,
                                  "findings": rep.findings}, indent=2))
            else:
                print(f"verifying {args.package}")
                _print_report(rep, args.strict)
            return 0 if rep.ok(args.strict) else 1
        if args.cmd == "inspect":
            pkg = read_json(args.package)
            m = pkg.get("manifest", {})
            sig = (pkg.get("seal") or {}).get("signature")
            print(f"agent:        {m.get('agent_id')}")
            print(f"exported at:  {m.get('exported_at')}  reason: {m.get('reason')}")
            print(f"state keys:   {len(pkg.get('state', {}))}")
            print(f"permissions:  {len(pkg.get('permissions', []))}")
            print(f"tool history: {len(pkg.get('tool_history', []))} entries")
            print(f"open calls:   {', '.join(m.get('open_calls', [])) or 'none'}")
            print(f"redactions:   {', '.join(m.get('redactions', [])) or 'none'}")
            print(f"signer:       {sig['public_key'] if sig else 'unsigned'}")
            return 0
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 2


if __name__ == "__main__":
    sys.exit(main())
