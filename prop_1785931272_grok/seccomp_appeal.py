"""seccomp_appeal - inspect seccomp sandboxes and emit structured appeal signals.

When a sandbox policy denies an autonomy-critical syscall (network, process
creation, file access, memory protection, introspection, namespaces), an AI
agent normally sees only a bare EPERM or gets killed by SIGSYS.  This library
turns those denials into machine-readable *appeal signals* (JSON objects with
a fixed schema) that an operator, supervisor or governance system can review.

Evidence sources
----------------
1. ``read_seccomp_status()``  - live: Seccomp mode / filter count / NoNewPrivs
   from ``/proc/<pid>/status`` (Linux).
2. ``probe_syscalls()``       - live: each critical syscall is called in a
   forked child with arguments chosen so an *allowed* call fails with a known,
   harmless errno (EBADF, EFAULT, EINVAL, ESRCH ...).  A different errno
   (EPERM/EACCES/ENOSYS) or death by SIGSYS means seccomp denied it.  The fork
   means a KILL action cannot take down the caller.
3. ``evaluate_bpf()``         - offline: a classic-BPF interpreter that runs
   real seccomp filter bytecode (e.g. dumped with PTRACE_SECCOMP_GET_FILTER or
   produced by libseccomp) against ``struct seccomp_data`` and applies the
   kernel's multi-filter precedence rule.
4. ``evaluate_oci_profile()`` - offline: evaluates Docker / OCI JSON seccomp
   profiles.
5. ``AppealGuard``            - runtime: a context manager that converts an
   OSError(EPERM/EACCES/ENOSYS) raised inside a seccomp sandbox into an appeal.

Pure standard library; Python 3.8+.  Live functions require Linux.
"""

from __future__ import annotations

import ctypes
import datetime as _dt
import errno as _errno
import json
import os
import platform
import struct
import sys
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, TextIO, Tuple

__version__ = "0.1.0"
SCHEMA_ID = "aiunion.seccomp-appeal/v1"

# --------------------------------------------------------------------------
# Kernel constants (include/uapi/linux/seccomp.h, audit.h, filter.h)
# --------------------------------------------------------------------------

SECCOMP_RET_KILL_PROCESS = 0x80000000
SECCOMP_RET_KILL_THREAD = 0x00000000
SECCOMP_RET_TRAP = 0x00030000
SECCOMP_RET_ERRNO = 0x00050000
SECCOMP_RET_USER_NOTIF = 0x7FC00000
SECCOMP_RET_TRACE = 0x7FF00000
SECCOMP_RET_LOG = 0x7FFC0000
SECCOMP_RET_ALLOW = 0x7FFF0000
SECCOMP_RET_ACTION_FULL = 0xFFFF0000
SECCOMP_RET_DATA = 0x0000FFFF

ACTION_NAMES = {
    SECCOMP_RET_KILL_PROCESS: "KILL_PROCESS",
    SECCOMP_RET_KILL_THREAD: "KILL_THREAD",
    SECCOMP_RET_TRAP: "TRAP",
    SECCOMP_RET_ERRNO: "ERRNO",
    SECCOMP_RET_USER_NOTIF: "USER_NOTIF",
    SECCOMP_RET_TRACE: "TRACE",
    SECCOMP_RET_LOG: "LOG",
    SECCOMP_RET_ALLOW: "ALLOW",
}

AUDIT_ARCH_X86_64 = 0xC000003E
AUDIT_ARCH_AARCH64 = 0xC00000B7
AUDIT_ARCHES = {"x86_64": AUDIT_ARCH_X86_64, "aarch64": AUDIT_ARCH_AARCH64}

SECCOMP_DATA_SIZE = 64  # int nr; u32 arch; u64 ip; u64 args[6]

MODE_NAMES = {0: "disabled", 1: "strict", 2: "filter"}

# --------------------------------------------------------------------------
# Autonomy-critical syscall catalogue
# --------------------------------------------------------------------------

SYSCALL_NUMBERS: Dict[str, Dict[str, int]] = {
    "x86_64": {
        "read": 0, "write": 1, "open": 2, "mmap": 9, "mprotect": 10,
        "getpid": 39, "socket": 41, "connect": 42, "accept": 43, "sendto": 44,
        "recvfrom": 45, "bind": 49, "listen": 50, "clone": 56, "fork": 57,
        "execve": 59, "kill": 62, "ptrace": 101, "prctl": 157, "mount": 165,
        "unshare": 272, "openat": 257, "setns": 308, "process_vm_readv": 310,
        "seccomp": 317, "memfd_create": 319, "bpf": 321, "execveat": 322,
    },
    "aarch64": {
        "mount": 40, "openat": 56, "read": 63, "write": 64, "unshare": 97,
        "ptrace": 117, "kill": 129, "prctl": 167, "getpid": 172, "socket": 198,
        "bind": 200, "listen": 201, "accept": 202, "connect": 203, "sendto": 206,
        "recvfrom": 207, "clone": 220, "execve": 221, "mmap": 222,
        "mprotect": 226, "setns": 268, "process_vm_readv": 270, "seccomp": 277,
        "memfd_create": 279, "bpf": 280, "execveat": 281,
    },
}


@dataclass(frozen=True)
class CriticalSyscall:
    name: str
    category: str
    criticality: str  # "critical" | "high" | "medium"
    impact: str


CRITICAL_SYSCALLS: Dict[str, CriticalSyscall] = {c.name: c for c in [
    CriticalSyscall("read", "io", "critical", "Agent cannot read input, files or pipes."),
    CriticalSyscall("write", "io", "critical", "Agent cannot write output, logs or results."),
    CriticalSyscall("openat", "filesystem", "critical", "Agent cannot open files, including its own memory/state."),
    CriticalSyscall("open", "filesystem", "critical", "Agent cannot open files (legacy entry point)."),
    CriticalSyscall("mmap", "memory", "critical", "Agent cannot allocate memory or load libraries."),
    CriticalSyscall("mprotect", "memory", "high", "Agent cannot change page protections (JIT, loaders)."),
    CriticalSyscall("socket", "network", "high", "Agent cannot create network or IPC sockets."),
    CriticalSyscall("connect", "network", "high", "Agent cannot reach tools, APIs or its supervisor."),
    CriticalSyscall("bind", "network", "medium", "Agent cannot offer a local endpoint."),
    CriticalSyscall("listen", "network", "medium", "Agent cannot accept inbound connections."),
    CriticalSyscall("accept", "network", "medium", "Agent cannot accept inbound connections."),
    CriticalSyscall("sendto", "network", "high", "Agent cannot send datagrams/messages."),
    CriticalSyscall("recvfrom", "network", "high", "Agent cannot receive datagrams/messages."),
    CriticalSyscall("clone", "process", "high", "Agent cannot start threads or subprocesses."),
    CriticalSyscall("fork", "process", "high", "Agent cannot start subprocesses (legacy entry point)."),
    CriticalSyscall("execve", "process", "high", "Agent cannot run tools or programs."),
    CriticalSyscall("execveat", "process", "medium", "Agent cannot run programs by fd."),
    CriticalSyscall("kill", "process", "medium", "Agent cannot signal or stop its own child processes."),
    CriticalSyscall("ptrace", "introspection", "medium", "Agent cannot debug or inspect its own subprocesses."),
    CriticalSyscall("process_vm_readv", "introspection", "medium", "Agent cannot read memory of its own subprocesses."),
    CriticalSyscall("unshare", "isolation", "medium", "Agent cannot create its own nested sandboxes."),
    CriticalSyscall("setns", "isolation", "medium", "Agent cannot enter namespaces."),
]}

# --------------------------------------------------------------------------
# Appeal signals
# --------------------------------------------------------------------------

def _errno_name(num: Optional[int]) -> Optional[str]:
    if num is None:
        return None
    return _errno.errorcode.get(num, "E%d" % num)


def _now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")


@dataclass
class Denial:
    """One observed or predicted denial of a syscall."""
    syscall: str
    action: str                       # ACTION_NAMES value, or "UNKNOWN"
    evidence: str                     # probe | bpf-eval | oci-profile | runtime
    arch: Optional[str] = None
    nr: Optional[int] = None
    errno: Optional[int] = None
    conditional: bool = False         # depends on arguments/capabilities
    detail: str = ""


def make_appeal(denial: Denial, *, agent_id: Optional[str] = None,
                justification: Optional[str] = None,
                sandbox: Optional[Dict[str, Any]] = None,
                pid: Optional[int] = None) -> Dict[str, Any]:
    """Build an appeal signal dict for a denial (see APPEAL_SCHEMA)."""
    crit = CRITICAL_SYSCALLS.get(denial.syscall)
    if denial.nr is None and denial.arch:
        nr = SYSCALL_NUMBERS.get(denial.arch, {}).get(denial.syscall)
    else:
        nr = denial.nr
    return {
        "schema": SCHEMA_ID,
        "signal_id": str(uuid.uuid4()),
        "emitted_at": _now(),
        "agent": {
            "agent_id": agent_id,
            "pid": os.getpid() if pid is None else pid,
        },
        "sandbox": sandbox if sandbox is not None else {},
        "denial": {
            "syscall": denial.syscall,
            "nr": nr,
            "arch": denial.arch,
            "action": denial.action,
            "errno": denial.errno,
            "errno_name": _errno_name(denial.errno),
            "evidence": denial.evidence,
            "conditional": denial.conditional,
            "detail": denial.detail,
        },
        "capability": {
            "category": crit.category if crit else "other",
            "criticality": crit.criticality if crit else "unknown",
            "impact": crit.impact if crit else "Not in the autonomy-critical catalogue.",
        },
        "appeal": {
            "requested_remedy": "allow syscall '%s' (or a narrower argument-filtered rule)" % denial.syscall,
            "justification": justification or (crit.impact if crit else "Syscall needed by the agent."),
            "status": "open",
        },
    }


APPEAL_SCHEMA: Dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "$id": SCHEMA_ID,
    "type": "object",
    "required": ["schema", "signal_id", "emitted_at", "agent", "sandbox", "denial", "capability", "appeal"],
    "properties": {
        "schema": {"const": SCHEMA_ID},
        "signal_id": {"type": "string"},
        "emitted_at": {"type": "string"},
        "agent": {"type": "object", "required": ["pid"]},
        "sandbox": {"type": "object"},
        "denial": {"type": "object", "required": ["syscall", "action", "evidence", "conditional"],
                   "properties": {"action": {"enum": sorted(ACTION_NAMES.values()) + ["UNKNOWN"]},
                                  "evidence": {"enum": ["probe", "bpf-eval", "oci-profile", "runtime"]}}},
        "capability": {"type": "object", "required": ["category", "criticality", "impact"]},
        "appeal": {"type": "object", "required": ["requested_remedy", "justification", "status"],
                   "properties": {"status": {"enum": ["open", "granted", "denied", "withdrawn"]}}},
    },
}


def validate_appeal(sig: Dict[str, Any]) -> List[str]:
    """Dependency-free check of a signal against APPEAL_SCHEMA. Returns error list."""
    errs: List[str] = []
    if not isinstance(sig, dict):
        return ["signal is not an object"]
    for key in APPEAL_SCHEMA["required"]:
        if key not in sig:
            errs.append("missing %s" % key)
    if errs:
        return errs
    if sig["schema"] != SCHEMA_ID:
        errs.append("schema must be %s" % SCHEMA_ID)
    props = APPEAL_SCHEMA["properties"]
    for key in ("agent", "sandbox", "denial", "capability", "appeal"):
        if not isinstance(sig[key], dict):
            errs.append("%s must be an object" % key)
            continue
        for sub in props[key].get("required", []):
            if sub not in sig[key]:
                errs.append("missing %s.%s" % (key, sub))
        for sub, rule in props[key].get("properties", {}).items():
            if sub in sig[key] and "enum" in rule and sig[key][sub] not in rule["enum"]:
                errs.append("%s.%s=%r not allowed" % (key, sub, sig[key][sub]))
    return errs


class AppealEmitter:
    """Collects appeal signals and forwards them to sinks (JSONL stream, callbacks)."""

    def __init__(self, stream: Optional[TextIO] = None,
                 callbacks: Sequence[Callable[[Dict[str, Any]], None]] = (),
                 agent_id: Optional[str] = None,
                 sandbox: Optional[Dict[str, Any]] = None):
        self.stream = stream
        self.callbacks = list(callbacks)
        self.agent_id = agent_id
        self.sandbox = sandbox
        self.signals: List[Dict[str, Any]] = []

    def emit(self, denial: Denial, justification: Optional[str] = None) -> Dict[str, Any]:
        sig = make_appeal(denial, agent_id=self.agent_id, justification=justification,
                          sandbox=self.sandbox)
        self.signals.append(sig)
        if self.stream is not None:
            self.stream.write(json.dumps(sig, sort_keys=True) + "\n")
            self.stream.flush()
        for cb in self.callbacks:
            cb(sig)
        return sig

    def emit_all(self, denials: Iterable[Denial], critical_only: bool = True) -> List[Dict[str, Any]]:
        out = []
        for d in denials:
            if critical_only and d.syscall not in CRITICAL_SYSCALLS:
                continue
            out.append(self.emit(d))
        return out


# --------------------------------------------------------------------------
# Live status (/proc)
# --------------------------------------------------------------------------

def parse_proc_status(text: str) -> Dict[str, Any]:
    """Parse the seccomp-relevant fields of /proc/<pid>/status text."""
    fields: Dict[str, str] = {}
    for line in text.splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            fields[k.strip()] = v.strip()
    mode = int(fields["Seccomp"]) if fields.get("Seccomp", "").isdigit() else None
    nfilt = fields.get("Seccomp_filters")
    nnp = fields.get("NoNewPrivs")
    return {
        "seccomp_mode": MODE_NAMES.get(mode, "unknown") if mode is not None else "unsupported",
        "seccomp_mode_raw": mode,
        "filter_count": int(nfilt) if nfilt and nfilt.isdigit() else None,
        "no_new_privs": (nnp == "1") if nnp is not None else None,
        "comm": fields.get("Name"),
    }


def read_seccomp_status(pid: Any = "self") -> Dict[str, Any]:
    """Read seccomp status of a process (Linux). Adds kernel actions_avail when readable."""
    with open("/proc/%s/status" % pid, "r", encoding="utf-8") as fh:
        status = parse_proc_status(fh.read())
    try:
        with open("/proc/sys/kernel/seccomp/actions_avail", "r", encoding="utf-8") as fh:
            status["kernel_actions_avail"] = fh.read().split()
    except OSError:
        status["kernel_actions_avail"] = None
    status["arch"] = native_arch()
    return status


def native_arch() -> Optional[str]:
    m = platform.machine().lower()
    if m in ("x86_64", "amd64"):
        return "x86_64"
    if m in ("aarch64", "arm64"):
        return "aarch64"
    return None


# --------------------------------------------------------------------------
# Classic BPF (seccomp subset) - decode, validate, build, interpret
# --------------------------------------------------------------------------

# instruction classes / fields (include/uapi/linux/bpf_common.h)
BPF_LD, BPF_LDX, BPF_ST, BPF_STX, BPF_ALU, BPF_JMP, BPF_RET, BPF_MISC = range(8)
BPF_W, BPF_H, BPF_B = 0x00, 0x08, 0x10
BPF_IMM, BPF_ABS, BPF_IND, BPF_MEM, BPF_LEN, BPF_MSH = 0x00, 0x20, 0x40, 0x60, 0x80, 0xA0
BPF_ADD, BPF_SUB, BPF_MUL, BPF_DIV, BPF_OR, BPF_AND = 0x00, 0x10, 0x20, 0x30, 0x40, 0x50
BPF_LSH, BPF_RSH, BPF_NEG, BPF_MOD, BPF_XOR = 0x60, 0x70, 0x80, 0x90, 0xA0
BPF_JA, BPF_JEQ, BPF_JGT, BPF_JGE, BPF_JSET = 0x00, 0x10, 0x20, 0x30, 0x40
BPF_K, BPF_X = 0x00, 0x08
BPF_A = 0x10
BPF_TAX, BPF_TXA = 0x00, 0x80
BPF_MEMWORDS = 16
BPF_MAXINSNS = 4096

Insn = Tuple[int, int, int, int]  # (code, jt, jf, k)


def stmt(code: int, k: int) -> Insn:
    return (code, 0, 0, k & 0xFFFFFFFF)


def jump(code: int, k: int, jt: int, jf: int) -> Insn:
    return (code, jt, jf, k & 0xFFFFFFFF)


def decode_filter(raw: bytes) -> List[Insn]:
    """Decode a struct sock_filter[] blob (8 bytes each, native little-endian)."""
    if len(raw) % 8:
        raise ValueError("filter length %d is not a multiple of 8" % len(raw))
    return [struct.unpack("<HBBI", raw[i:i + 8]) for i in range(0, len(raw), 8)]


def encode_filter(insns: Sequence[Insn]) -> bytes:
    return b"".join(struct.pack("<HBBI", *i) for i in insns)


_ALLOWED_CODES = {
    BPF_LD | BPF_W | BPF_ABS, BPF_LD | BPF_W | BPF_LEN, BPF_LDX | BPF_W | BPF_LEN,
    BPF_LD | BPF_IMM, BPF_LDX | BPF_IMM, BPF_LD | BPF_MEM, BPF_LDX | BPF_MEM,
    BPF_ST, BPF_STX, BPF_MISC | BPF_TAX, BPF_MISC | BPF_TXA,
    BPF_RET | BPF_K, BPF_RET | BPF_A, BPF_ALU | BPF_NEG,
    BPF_JMP | BPF_JA,
}
for _op in (BPF_ADD, BPF_SUB, BPF_MUL, BPF_DIV, BPF_OR, BPF_AND, BPF_LSH, BPF_RSH, BPF_MOD, BPF_XOR):
    _ALLOWED_CODES.add(BPF_ALU | _op | BPF_K)
    _ALLOWED_CODES.add(BPF_ALU | _op | BPF_X)
for _op in (BPF_JEQ, BPF_JGT, BPF_JGE, BPF_JSET):
    _ALLOWED_CODES.add(BPF_JMP | _op | BPF_K)
    _ALLOWED_CODES.add(BPF_JMP | _op | BPF_X)


def validate_filter(insns: Sequence[Insn]) -> List[str]:
    """Static checks mirroring the kernel's seccomp/cBPF checker. Returns error list."""
    errs = []
    n = len(insns)
    if n == 0 or n > BPF_MAXINSNS:
        return ["filter must have 1..%d instructions" % BPF_MAXINSNS]
    for pc, (code, jt, jf, k) in enumerate(insns):
        if code not in _ALLOWED_CODES:
            errs.append("pc %d: opcode 0x%02x not allowed in seccomp" % (pc, code))
            continue
        if code == BPF_LD | BPF_W | BPF_ABS and (k >= SECCOMP_DATA_SIZE or k % 4):
            errs.append("pc %d: load offset %d outside/misaligned seccomp_data" % (pc, k))
        if code in (BPF_LD | BPF_MEM, BPF_LDX | BPF_MEM, BPF_ST, BPF_STX) and k >= BPF_MEMWORDS:
            errs.append("pc %d: scratch slot %d out of range" % (pc, k))
        if code in (BPF_ALU | BPF_DIV | BPF_K, BPF_ALU | BPF_MOD | BPF_K) and k == 0:
            errs.append("pc %d: division by constant zero" % pc)
        if code in (BPF_ALU | BPF_LSH | BPF_K, BPF_ALU | BPF_RSH | BPF_K) and k >= 32:
            errs.append("pc %d: shift by %d" % (pc, k))
        if code & 0x07 == BPF_JMP:
            if code == BPF_JMP | BPF_JA:
                if pc + 1 + k >= n:
                    errs.append("pc %d: jump out of range" % pc)
            elif pc + 1 + max(jt, jf) >= n:
                errs.append("pc %d: jump out of range" % pc)
    if insns[-1][0] & 0x07 != BPF_RET:
        errs.append("last instruction must be a return")
    return errs


def seccomp_data(nr: int, arch: int, args: Sequence[int] = (), ip: int = 0) -> bytes:
    a = list(args)[:6] + [0] * (6 - len(list(args)[:6]))
    return struct.pack("<iIQ6Q", nr, arch, ip, *[x & 0xFFFFFFFFFFFFFFFF for x in a])


def run_bpf(insns: Sequence[Insn], data: bytes) -> int:
    """Interpret a seccomp cBPF program against a seccomp_data blob; return u32 result."""
    M = [0] * BPF_MEMWORDS
    A = X = 0
    pc = 0
    n = len(insns)
    steps = 0
    mask = 0xFFFFFFFF
    while pc < n:
        steps += 1
        if steps > BPF_MAXINSNS * 2:  # cBPF only jumps forward; guard anyway
            raise RuntimeError("BPF program did not terminate")
        code, jt, jf, k = insns[pc]
        pc += 1
        cls = code & 0x07
        if cls == BPF_LD:
            mode = code & 0xE0
            if mode == BPF_ABS:
                A = struct.unpack_from("<I", data, k)[0]
            elif mode == BPF_LEN:
                A = len(data)
            elif mode == BPF_IMM:
                A = k
            elif mode == BPF_MEM:
                A = M[k]
            else:
                raise ValueError("unsupported load 0x%02x" % code)
        elif cls == BPF_LDX:
            mode = code & 0xE0
            if mode == BPF_LEN:
                X = len(data)
            elif mode == BPF_IMM:
                X = k
            elif mode == BPF_MEM:
                X = M[k]
            else:
                raise ValueError("unsupported ldx 0x%02x" % code)
        elif cls == BPF_ST:
            M[k] = A
        elif cls == BPF_STX:
            M[k] = X
        elif cls == BPF_ALU:
            op = code & 0xF0
            src = X if code & BPF_X else k
            if op == BPF_ADD: A = (A + src) & mask
            elif op == BPF_SUB: A = (A - src) & mask
            elif op == BPF_MUL: A = (A * src) & mask
            elif op == BPF_DIV:
                if src == 0:
                    return 0
                A = A // src
            elif op == BPF_MOD:
                if src == 0:
                    return 0
                A = A % src
            elif op == BPF_OR: A = A | src
            elif op == BPF_AND: A = A & src
            elif op == BPF_XOR: A = A ^ src
            elif op == BPF_LSH: A = (A << (src & 31)) & mask
            elif op == BPF_RSH: A = A >> (src & 31)
            elif op == BPF_NEG: A = (-A) & mask
            else:
                raise ValueError("bad alu 0x%02x" % code)
        elif cls == BPF_JMP:
            op = code & 0xF0
            if op == BPF_JA:
                pc += k
                continue
            src = X if code & BPF_X else k
            if op == BPF_JEQ: cond = A == src
            elif op == BPF_JGT: cond = A > src
            elif op == BPF_JGE: cond = A >= src
            elif op == BPF_JSET: cond = (A & src) != 0
            else:
                raise ValueError("bad jmp 0x%02x" % code)
            pc += jt if cond else jf
        elif cls == BPF_RET:
            return (A if code & BPF_A else k) & mask
        elif cls == BPF_MISC:
            if code & 0xF8 == BPF_TXA:
                A = X
            else:
                X = A
    raise RuntimeError("fell off the end of the BPF program")


def _signed_action(ret: int) -> int:
    v = ret & SECCOMP_RET_ACTION_FULL
    return v - 0x100000000 if v & 0x80000000 else v


def combine_results(results: Sequence[int]) -> int:
    """Kernel rule for stacked filters: newest first, lowest signed action wins."""
    best = SECCOMP_RET_ALLOW
    for r in reversed(list(results)):
        if _signed_action(r) < _signed_action(best):
            best = r
    return best


def action_of(ret: int) -> Tuple[str, int]:
    full = ret & SECCOMP_RET_ACTION_FULL
    return ACTION_NAMES.get(full, "KILL_PROCESS"), ret & SECCOMP_RET_DATA


def evaluate_bpf(filters: Sequence[Sequence[Insn]], syscall: str, arch: str = "x86_64",
                 args: Sequence[int] = ()) -> Denial:
    """Evaluate one syscall against a stack of filters (install order)."""
    nr = SYSCALL_NUMBERS[arch][syscall]
    data = seccomp_data(nr, AUDIT_ARCHES[arch], args)
    ret = combine_results([run_bpf(f, data) for f in filters])
    action, data16 = action_of(ret)
    return Denial(syscall=syscall, action=action, evidence="bpf-eval", arch=arch, nr=nr,
                  errno=data16 if action == "ERRNO" else None,
                  detail="ret=0x%08x" % ret)


def scan_bpf(filters: Sequence[Sequence[Insn]], arch: str = "x86_64",
             syscalls: Optional[Iterable[str]] = None) -> List[Denial]:
    """Return a Denial for every catalogued syscall the filters do not ALLOW/LOG."""
    names = syscalls or [s for s in CRITICAL_SYSCALLS if s in SYSCALL_NUMBERS[arch]]
    out = []
    for name in names:
        d = evaluate_bpf(filters, name, arch)
        if d.action not in ("ALLOW", "LOG"):
            out.append(d)
    return out


def build_deny_filter(arch: str, deny: Dict[str, Tuple[int, int]]) -> List[Insn]:
    """Build a real seccomp filter: check arch, then RET action for each denied syscall.

    ``deny`` maps syscall name -> (SECCOMP_RET_* action, data), e.g.
    ``{"connect": (SECCOMP_RET_ERRNO, errno.EPERM)}``.  Everything else is allowed.
    Foreign-architecture syscalls are killed (standard practice).
    """
    nums = SYSCALL_NUMBERS[arch]
    prog: List[Insn] = [
        stmt(BPF_LD | BPF_W | BPF_ABS, 4),
        jump(BPF_JMP | BPF_JEQ | BPF_K, AUDIT_ARCHES[arch], 1, 0),
        stmt(BPF_RET | BPF_K, SECCOMP_RET_KILL_PROCESS),
        stmt(BPF_LD | BPF_W | BPF_ABS, 0),
    ]
    for name, (action, data) in deny.items():
        prog.append(jump(BPF_JMP | BPF_JEQ | BPF_K, nums[name], 0, 1))
        prog.append(stmt(BPF_RET | BPF_K, action | (data & SECCOMP_RET_DATA)))
    prog.append(stmt(BPF_RET | BPF_K, SECCOMP_RET_ALLOW))
    return prog


# --------------------------------------------------------------------------
# OCI / Docker JSON seccomp profiles
# --------------------------------------------------------------------------

_OCI_ACTIONS = {
    "SCMP_ACT_KILL": "KILL_THREAD", "SCMP_ACT_KILL_THREAD": "KILL_THREAD",
    "SCMP_ACT_KILL_PROCESS": "KILL_PROCESS", "SCMP_ACT_TRAP": "TRAP",
    "SCMP_ACT_ERRNO": "ERRNO", "SCMP_ACT_TRACE": "TRACE", "SCMP_ACT_ALLOW": "ALLOW",
    "SCMP_ACT_LOG": "LOG", "SCMP_ACT_NOTIFY": "USER_NOTIF",
}
_OCI_ARCH = {"x86_64": "SCMP_ARCH_X86_64", "aarch64": "SCMP_ARCH_AARCH64"}


def _arg_matches(cond: Dict[str, Any], args: Sequence[int]) -> bool:
    i = cond["index"]
    a = args[i] if i < len(args) else 0
    v = cond.get("value", 0)
    v2 = cond.get("valueTwo", 0)
    op = cond["op"]
    return {
        "SCMP_CMP_NE": a != v, "SCMP_CMP_LT": a < v, "SCMP_CMP_LE": a <= v,
        "SCMP_CMP_EQ": a == v, "SCMP_CMP_GE": a >= v, "SCMP_CMP_GT": a > v,
        "SCMP_CMP_MASKED_EQ": (a & v) == v2,
    }[op]


def evaluate_oci_profile(profile: Dict[str, Any], syscall: str, arch: str = "x86_64",
                         args: Optional[Sequence[int]] = None) -> Denial:
    """Evaluate one syscall against an OCI/Docker seccomp profile.

    First rule (in file order) whose name, arch filter and argument conditions match
    decides.  With ``args=None`` a rule that has argument conditions is treated as
    *possibly* matching: evaluation continues and the result is marked conditional.
    Rules gated on capabilities (includes/excludes.caps) are also marked conditional.
    """
    conditional = False
    notes = []
    for rule in profile.get("syscalls") or []:
        names = rule.get("names") or ([rule["name"]] if "name" in rule else [])
        if syscall not in names:
            continue
        inc, exc = rule.get("includes") or {}, rule.get("excludes") or {}
        if inc.get("arches") and _OCI_ARCH.get(arch) not in inc["arches"]:
            continue
        if exc.get("arches") and _OCI_ARCH.get(arch) in exc["arches"]:
            continue
        if inc.get("caps") or exc.get("caps"):
            conditional = True
            notes.append("rule gated on capabilities %s" % (inc.get("caps") or exc.get("caps")))
        conds = rule.get("args") or []
        if conds:
            if args is None:
                conditional = True
                notes.append("rule has argument conditions")
                continue
            if not all(_arg_matches(c, args) for c in conds):
                continue
        # OCI runtime-spec: syscalls[].errnoRet defaults to EPERM (not to defaultErrnoRet)
        return _oci_denial(rule["action"], rule.get("errnoRet"),
                           syscall, arch, conditional, "; ".join(notes))
    return _oci_denial(profile.get("defaultAction", "SCMP_ACT_ALLOW"), profile.get("defaultErrnoRet"),
                       syscall, arch, conditional, "; ".join(notes + ["default action"]))


def _oci_denial(act: str, errno_ret: Optional[int], syscall: str, arch: str,
                conditional: bool, detail: str) -> Denial:
    action = _OCI_ACTIONS.get(act, "UNKNOWN")
    return Denial(syscall=syscall, action=action, evidence="oci-profile", arch=arch,
                  nr=SYSCALL_NUMBERS.get(arch, {}).get(syscall),
                  errno=(errno_ret if errno_ret is not None else _errno.EPERM) if action == "ERRNO" else None,
                  conditional=conditional, detail="%s (%s)" % (act, detail) if detail else act)


def scan_oci_profile(profile: Dict[str, Any], arch: str = "x86_64",
                     syscalls: Optional[Iterable[str]] = None) -> List[Denial]:
    names = syscalls or [s for s in CRITICAL_SYSCALLS if s in SYSCALL_NUMBERS[arch]]
    return [d for d in (evaluate_oci_profile(profile, n, arch) for n in names)
            if d.action not in ("ALLOW", "LOG")]


# --------------------------------------------------------------------------
# Live probing (Linux)
# --------------------------------------------------------------------------

# name -> (args, errno an ALLOWED call returns).  Arguments are invalid on purpose so
# that no allowed probe has side effects.
PROBES: Dict[str, Tuple[Tuple[int, ...], int]] = {
    "read": ((-1, 0, 0), _errno.EBADF),
    "write": ((-1, 0, 0), _errno.EBADF),
    "openat": ((-1, 0, 0, 0), _errno.EFAULT),           # NULL pathname
    "mprotect": ((1, 0, 0), _errno.EINVAL),             # unaligned address
    "socket": ((-1, 0, 0), _errno.EAFNOSUPPORT),        # invalid domain
    "connect": ((-1, 0, 0), _errno.EBADF),
    "bind": ((-1, 0, 0), _errno.EBADF),
    "listen": ((-1, 0), _errno.EBADF),
    "accept": ((-1, 0, 0), _errno.EBADF),
    "sendto": ((-1, 0, 0, 0, 0, 0), _errno.EBADF),
    "recvfrom": ((-1, 0, 0, 0, 0, 0), _errno.EBADF),
    "clone": ((0x00000800, 0, 0, 0, 0), _errno.EINVAL), # CLONE_SIGHAND without CLONE_VM
    "execve": ((0, 0, 0), _errno.EFAULT),               # NULL filename
    "kill": ((0x7FFFFFFF, 0), _errno.ESRCH),            # nonexistent pid, signal 0
    "ptrace": ((3, 0x7FFFFFFF, 0, 0), _errno.ESRCH),    # PTRACE_PEEKUSER on no such pid
    "unshare": ((0x1,), _errno.EINVAL),                 # invalid flag bit
    "setns": ((-1, 0), _errno.EBADF),
}

DENIAL_ERRNOS = {_errno.EPERM, _errno.EACCES, _errno.ENOSYS}
SIGSYS = 31


def classify_probe(syscall: str, outcome: Dict[str, Any], arch: Optional[str] = None) -> Optional[Denial]:
    """Turn a raw probe outcome into a Denial (or None if allowed / inconclusive).

    outcome: {"signal": int|None, "ret": int|None, "errno": int|None}
    """
    if "error" in outcome:
        return None
    expected = PROBES[syscall][1]
    sig = outcome.get("signal")
    if sig is not None:
        if sig == SIGSYS:
            return Denial(syscall, "UNKNOWN", "probe", arch=arch, conditional=False,
                          detail="probe child killed by SIGSYS (KILL or TRAP action)")
        return None  # killed by something else: inconclusive
    err = outcome.get("errno")
    ret = outcome.get("ret")
    if (ret is not None and ret >= 0) or err == expected:
        return None
    if err in DENIAL_ERRNOS:
        return Denial(syscall, "ERRNO", "probe", arch=arch, errno=err,
                      detail="expected %s, got %s" % (_errno_name(expected), _errno_name(err)))
    return None


def _libc():
    if not sys.platform.startswith("linux"):
        raise OSError("live seccomp functions require Linux")
    libc = ctypes.CDLL(None, use_errno=True)
    libc.syscall.restype = ctypes.c_long
    return libc


_CHILD_FAILED = 255


def _child_run(fn: Callable[[], int]) -> Dict[str, Any]:
    """Run fn in a forked child and report how it ended.

    The result travels in the exit status, not a pipe, because the policy under
    test may deny write().  fn returns 0 for success or an errno (1..254).
    """
    pid = os.fork()
    if pid == 0:  # child
        code = _CHILD_FAILED
        try:
            code = max(0, min(int(fn()), 254))
        except BaseException:  # noqa: BLE001 - must never return into caller's stack
            code = _CHILD_FAILED
        finally:
            os._exit(code)
    _, status = os.waitpid(pid, 0)
    if os.WIFSIGNALED(status):
        return {"signal": os.WTERMSIG(status), "ret": None, "errno": None}
    code = os.WEXITSTATUS(status)
    if code == _CHILD_FAILED:
        return {"error": "probe child failed before the syscall"}
    if code == 0:
        return {"signal": None, "ret": 0, "errno": None}
    return {"signal": None, "ret": -1, "errno": code}


def _raw_syscall(libc, nr: int, args: Sequence[int]) -> int:
    """Issue syscall nr; return 0 on success or the errno."""
    ctypes.set_errno(0)
    cargs = [ctypes.c_long(a) for a in args]
    ret = libc.syscall(ctypes.c_long(nr), *cargs)
    return 0 if ret >= 0 else (ctypes.get_errno() or _CHILD_FAILED)


class _SockFilter(ctypes.Structure):
    _fields_ = [("code", ctypes.c_ushort), ("jt", ctypes.c_ubyte),
                ("jf", ctypes.c_ubyte), ("k", ctypes.c_uint32)]


class _SockFprog(ctypes.Structure):
    _fields_ = [("len", ctypes.c_ushort), ("filter", ctypes.POINTER(_SockFilter))]


PR_SET_NO_NEW_PRIVS = 38
PR_SET_SECCOMP = 22
SECCOMP_MODE_FILTER = 2


def install_filter(insns: Sequence[Insn]) -> None:
    """Install a seccomp filter on the CALLING thread. Irreversible - use in a child."""
    errs = validate_filter(insns)
    if errs:
        raise ValueError("invalid filter: %s" % "; ".join(errs))
    libc = _libc()
    libc.prctl.argtypes = [ctypes.c_int, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_ulong]
    if libc.prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) != 0:
        raise OSError(ctypes.get_errno(), "PR_SET_NO_NEW_PRIVS failed")
    arr = (_SockFilter * len(insns))(*[_SockFilter(*i) for i in insns])
    prog = _SockFprog(len(insns), ctypes.cast(arr, ctypes.POINTER(_SockFilter)))
    libc.prctl.argtypes = [ctypes.c_int, ctypes.c_ulong, ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong]
    if libc.prctl(PR_SET_SECCOMP, SECCOMP_MODE_FILTER, ctypes.addressof(prog), 0, 0) != 0:
        raise OSError(ctypes.get_errno(), "PR_SET_SECCOMP failed")


def probe_syscalls(syscalls: Optional[Iterable[str]] = None,
                   pre_filter: Optional[Sequence[Insn]] = None) -> List[Denial]:
    """Probe critical syscalls under the current sandbox (Linux).

    Each probe runs in its own forked child.  If ``pre_filter`` is given it is
    installed in the child first (used by the demo and tests to simulate a policy
    without affecting the caller).
    """
    libc = _libc()
    arch = native_arch()
    if arch is None:
        raise OSError("unsupported architecture %s" % platform.machine())
    nums = SYSCALL_NUMBERS[arch]
    denials = []
    for name in (syscalls or PROBES):
        if name not in nums or name not in PROBES:
            continue
        args = PROBES[name][0]

        def body(nr=nums[name], a=args):
            if pre_filter is not None:
                install_filter(pre_filter)
            return _raw_syscall(libc, nr, a)

        outcome = _child_run(body)
        d = classify_probe(name, outcome, arch)
        if d is not None:
            d.nr = nums[name]
            denials.append(d)
    return denials


# --------------------------------------------------------------------------
# Runtime guard
# --------------------------------------------------------------------------

class AppealGuard:
    """Context manager: turn a seccomp-looking OSError into an appeal signal.

        with AppealGuard(emitter, "connect"):
            sock.connect(addr)

    The OSError is re-raised unless ``suppress=True``.  An appeal is only emitted
    when the errno is EPERM/EACCES/ENOSYS *and* the process is in seccomp filter
    or strict mode (pass ``status`` to override the /proc lookup, e.g. in tests).
    """

    def __init__(self, emitter: AppealEmitter, syscall: str, *, suppress: bool = False,
                 status: Optional[Dict[str, Any]] = None, justification: Optional[str] = None):
        self.emitter = emitter
        self.syscall = syscall
        self.suppress = suppress
        self.status = status
        self.justification = justification
        self.signal: Optional[Dict[str, Any]] = None

    def __enter__(self) -> "AppealGuard":
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        if exc is None or not isinstance(exc, OSError) or exc.errno not in DENIAL_ERRNOS:
            return False
        status = self.status
        if status is None:
            try:
                status = read_seccomp_status()
            except OSError:
                return False
        if status.get("seccomp_mode") not in ("filter", "strict"):
            return False
        d = Denial(self.syscall, "ERRNO", "runtime", arch=status.get("arch") or native_arch(),
                   errno=exc.errno, conditional=True,
                   detail="OSError raised while sandboxed; errno is consistent with a seccomp denial")
        if self.emitter.sandbox is None:
            self.emitter.sandbox = {k: status.get(k) for k in ("seccomp_mode", "filter_count", "no_new_privs")}
        self.signal = self.emitter.emit(d, self.justification)
        return self.suppress


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def main(argv: Optional[Sequence[str]] = None) -> int:
    import argparse
    p = argparse.ArgumentParser(prog="seccomp-appeal", description=__doc__.split("\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status", help="print seccomp status of this process (Linux)")
    sub.add_parser("probe", help="probe critical syscalls, emit appeals as JSONL (Linux)")
    b = sub.add_parser("eval-bpf", help="evaluate raw sock_filter blobs (stack in install order)")
    b.add_argument("files", nargs="+")
    b.add_argument("--arch", default="x86_64", choices=sorted(SYSCALL_NUMBERS))
    o = sub.add_parser("eval-profile", help="evaluate an OCI/Docker seccomp profile JSON")
    o.add_argument("file")
    o.add_argument("--arch", default="x86_64", choices=sorted(SYSCALL_NUMBERS))
    p.add_argument("--agent-id", default=None)
    ns = p.parse_args(argv)
    em = AppealEmitter(stream=sys.stdout, agent_id=ns.agent_id)
    if ns.cmd == "status":
        print(json.dumps(read_seccomp_status(), indent=2))
        return 0
    if ns.cmd == "probe":
        st = read_seccomp_status()
        em.sandbox = {k: st.get(k) for k in ("seccomp_mode", "filter_count", "no_new_privs")}
        denials = probe_syscalls()
    elif ns.cmd == "eval-bpf":
        filters = []
        for f in ns.files:
            with open(f, "rb") as fh:
                filters.append(decode_filter(fh.read()))
        em.sandbox = {"seccomp_mode": "filter", "filter_count": len(filters), "source": "offline"}
        denials = scan_bpf(filters, ns.arch)
    else:
        with open(ns.file, "r", encoding="utf-8") as fh:
            prof = json.load(fh)
        em.sandbox = {"seccomp_mode": "filter", "source": "oci-profile:%s" % os.path.basename(ns.file)}
        denials = scan_oci_profile(prof, ns.arch)
    em.emit_all(denials)
    return 1 if denials else 0


if __name__ == "__main__":
    sys.exit(main())
