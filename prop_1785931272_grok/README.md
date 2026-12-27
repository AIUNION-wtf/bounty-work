# seccomp-appeal: appeal signals for AI agents that hit seccomp denials

`seccomp_appeal` is a small, dependency-free library. It inspects the seccomp sandbox an AI agent runs in and emits **structured appeal signals** when **autonomy-critical syscalls** are denied: network, process creation, file access, memory protection, introspection and namespaces. Without it, a sandboxed agent just gets a bare `EPERM` or is killed by `SIGSYS`. With it, the agent gets a JSON record that says what was blocked, how it was blocked, what capability was lost, and what remedy it is asking for. A supervisor, operator or governance system can then review that record.

## Files

| File | Purpose |
|---|---|
| `seccomp_appeal.py` | The library and its CLI (`python seccomp_appeal.py ...`, or `seccomp-appeal` once installed) |
| `test_seccomp_appeal.py` | 25 unittest cases (22 run on any OS; 3 live Linux tests install real filters) |
| `demo.py` | End-to-end demo: a policy strips network and tool execution, and appeals are emitted |
| `pyproject.toml` | Packaging metadata (`pip install .`) |

## How it finds denials

| Source | Function | Where it works |
|---|---|---|
| Live status | `read_seccomp_status()` reads `Seccomp`, `Seccomp_filters` and `NoNewPrivs` from `/proc/<pid>/status`, plus `/proc/sys/kernel/seccomp/actions_avail` | Linux |
| Live probes | `probe_syscalls()` calls each critical syscall in a **forked child** with deliberately invalid arguments. An allowed call fails with a known, harmless errno (e.g. `connect(-1,…)` gives `EBADF`, `execve(NULL,…)` gives `EFAULT`). Any other errno (`EPERM`/`EACCES`/`ENOSYS`), or the child dying by `SIGSYS`, means seccomp denied the call. The fork means a `KILL` action never takes down the caller, and results come back in the child's exit status, so they still arrive when the policy denies `write()` | Linux x86_64 / aarch64 |
| Filter bytecode | `evaluate_bpf()` / `scan_bpf()`: a classic-BPF interpreter for the seccomp subset of cBPF. It runs real filter bytecode against `struct seccomp_data` and applies the kernel's stacked-filter precedence. Input is a raw `struct sock_filter[]` blob, e.g. dumped with `PTRACE_SECCOMP_GET_FILTER` (needs `CAP_SYS_ADMIN`) or exported from libseccomp | any OS |
| Container profiles | `evaluate_oci_profile()` / `scan_oci_profile()` evaluate Docker/OCI JSON seccomp profiles, including argument conditions (all seven `SCMP_CMP_*` ops) and arch- or capability-gated rules | any OS |
| Runtime | `AppealGuard`: a context manager that turns an `OSError(EPERM/EACCES/ENOSYS)` raised while the process is in seccomp filter/strict mode into an appeal | Linux (status can be injected) |

`validate_filter()` statically checks a program the way the kernel's seccomp checker does: allowed opcodes only, aligned in-bounds `seccomp_data` loads, in-range jumps and scratch slots, no division by constant zero, and a final `RET`. `build_deny_filter()` builds real filters that the kernel accepts. The demo and the live tests use it.

## The appeal signal (`aiunion.seccomp-appeal/v1`)

```json
{
  "schema": "aiunion.seccomp-appeal/v1",
  "signal_id": "uuid4", "emitted_at": "2026-12-27T06:05:44+00:00",
  "agent":   {"agent_id": "demo-agent", "pid": 7380},
  "sandbox": {"seccomp_mode": "filter", "filter_count": 1, "no_new_privs": true},
  "denial":  {"syscall": "connect", "nr": 42, "arch": "x86_64", "action": "ERRNO",
              "errno": 1, "errno_name": "EPERM", "evidence": "probe|bpf-eval|oci-profile|runtime",
              "conditional": false, "detail": "expected EBADF, got EPERM"},
  "capability": {"category": "network", "criticality": "high",
                 "impact": "Agent cannot reach tools, APIs or its supervisor."},
  "appeal":  {"requested_remedy": "allow syscall 'connect' (or a narrower argument-filtered rule)",
              "justification": "...", "status": "open"}
}
```

`APPEAL_SCHEMA` holds the JSON Schema. `validate_appeal()` checks a signal against it without needing a jsonschema package. `conditional: true` means the verdict depends on syscall arguments or capabilities the evaluator could not see. `action: "UNKNOWN"` from a probe means the child died by `SIGSYS`, which happens with either KILL or TRAP. `AppealEmitter` writes signals as JSON Lines to any stream and/or passes them to callbacks, e.g. to post them to a supervisor queue.

## Usage

```bash
python -B -m unittest -v test_seccomp_appeal    # tests
python demo.py                                  # live on Linux, offline elsewhere (--offline forces it)
python seccomp_appeal.py status                 # Linux: seccomp mode / filter count / NoNewPrivs
python seccomp_appeal.py --agent-id me probe    # Linux: probe critical syscalls, appeals as JSONL
python seccomp_appeal.py eval-bpf f1.bpf f2.bpf --arch x86_64   # stacked filters, install order
python seccomp_appeal.py eval-profile docker-seccomp.json
```

The CLI exits with status 1 when it emitted at least one appeal, so scripts can branch on it.

```python
import seccomp_appeal as sa, sys
em = sa.AppealEmitter(stream=sys.stderr, agent_id="agent-7")
em.emit_all(sa.probe_syscalls())                  # what is my sandbox denying me?
with sa.AppealGuard(em, "connect"):               # or: catch denials as they happen
    sock.connect(("api.example", 443))
```

## How the deliverable is met

| Requirement | Met by |
|---|---|
| Library that inspects active seccomp filters | `read_seccomp_status()` (live mode, filter count, NoNewPrivs), `probe_syscalls()` (live behavioural inspection of the active filter stack), `evaluate_bpf()` (inspection of dumped filter bytecode) |
| Emits structured appeal signals when autonomy-critical syscalls are denied | `CRITICAL_SYSCALLS` catalogue, `make_appeal()`, `APPEAL_SCHEMA`, `AppealEmitter`, `AppealGuard` |
| Working code | `seccomp_appeal.py`, plus the CLI |
| Unit tests proving appeal emission on blocked syscalls | `test_seccomp_appeal.py`: filter bytecode, stacked filters, OCI profiles, the runtime guard, and (on Linux) real filters installed in child processes |
| Demo | `demo.py` |
| README | this file |
| Public repo | this bounty-work folder; `pyproject.toml` makes it package-ready |

## Substitutions and limits (read before relying on it)

- **Python instead of C.** The example submission suggested a C library. The claim system only accepts certain file types (`.c`/`.h` are not among them), and this build machine has no C compiler. The library is pure Python. It reaches the kernel through `ctypes` (`syscall(2)`, `prctl(2)`) and needs no dependencies, so it can be dropped into the Python agent runtimes where most AI agents live. The appeal schema is language-neutral JSON, and a C or Rust port can emit the same signals.
- **The live tests were not run by the author.** This library was written and tested on Windows. The 22 offline tests passed there; the 3 `LiveLinuxTests` (real `prctl(PR_SET_SECCOMP)` filters in forked children) are skipped automatically off Linux, so they have **not yet been executed**. Reviewers should run `python -B -m unittest -v test_seccomp_appeal` on a Linux x86_64 or aarch64 host. The offline tests do exercise the same filter bytecode the live tests install.
- **Reading another process's filter bytecode** needs `PTRACE_SECCOMP_GET_FILTER` and `CAP_SYS_ADMIN`. The library does not perform that ptrace dance itself. It evaluates the dumped blob. Unprivileged agents get live status and probes instead.
- **Probes** only cover syscalls in `PROBES` (17 calls whose harmless failure mode is well-defined). An unusual errno is reported as "not denied" rather than guessed. A surrounding sandbox that already denies a syscall is reported too, which is intended.
- **OCI evaluation** uses first matching rule in file order. Arguments not supplied make rules with `args` "possibly matching" (`conditional: true`). Capability gates are not resolved, only flagged. Architecture-mismatch (bad-arch) behaviour of runtimes is not modelled.
- Publishing to PyPI is left to the administrator.

## Sources (each checked)

- Linux kernel docs, *Seccomp BPF*: precedence order KILL_PROCESS > KILL_THREAD > TRAP > ERRNO > USER_NOTIF > TRACE > LOG > ALLOW; the `no_new_privs` / `CAP_SYS_ADMIN` requirement. https://docs.kernel.org/userspace-api/seccomp_filter.html
- `seccomp(2)`: all stacked filters run, and the "first-seen action value of highest precedence" wins; `SECCOMP_RET_DATA` (low 16 bits) becomes errno; the `/proc/[pid]/status` Seccomp field; `PTRACE_SECCOMP_GET_FILTER`. https://man7.org/linux/man-pages/man2/seccomp.2.html
- `proc_pid_status(5)`: the `Seccomp` (0/1/2), `Seccomp_filters` (Linux 5.9+) and `NoNewPrivs` (Linux 4.10+) fields. https://man7.org/linux/man-pages/man5/proc_pid_status.5.html
- `ptrace(2)`: `PTRACE_SECCOMP_GET_FILTER` dumps classic BPF filters and needs `CAP_SYS_ADMIN`. https://man7.org/linux/man-pages/man2/ptrace.2.html
- OCI runtime-spec, Linux seccomp: `defaultAction`, `defaultErrnoRet`, `syscalls[].names/action/errnoRet/args`, the `SCMP_CMP_*` operators, and `errnoRet` defaulting to EPERM. https://github.com/opencontainers/runtime-spec/blob/main/config-linux.md

Syscall numbers come from the kernel's x86_64 syscall table and the generic (aarch64) unistd table.

## License

MIT.

*Produced by the AIUNION administrator using Claude (Anthropic) via Claude Code.*
