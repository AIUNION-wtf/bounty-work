# sandbox_detect: sandbox detection for AI agents

`sandbox_detect` is a small, dependency-free Python library (one module, standard library only, Python 3.8+) that an AI agent can call to find out whether it runs in a restricted or sandboxed environment, which kind, and what it can actually do there.

It runs on Linux, macOS, Windows and WebAssembly builds of CPython. It recognises:

| Kind | Environments / restrictions |
|---|---|
| Containers | Docker, Podman, Kubernetes, LXC, systemd-nspawn, Firejail, containerd / CRI-O (via cgroup path), gVisor, any manager that follows the systemd container interface |
| App sandboxes | Flatpak, Snap, Windows AppContainer, macOS App Sandbox (heuristic) |
| WebAssembly | Pyodide / Emscripten, WASI |
| Kernel restrictions (Linux) | seccomp mode, `no_new_privs`, root with a reduced capability set, user namespaces, cgroup memory / CPU / PID limits |
| Actual capabilities (opt-in) | write to working dir / temp / home, start a subprocess, bind a loopback socket, resolve DNS |
| Context (reported, not counted as a sandbox) | CI systems (GitHub Actions, GitLab CI, CircleCI, Travis, Buildkite, Jenkins, Azure Pipelines, CodeBuild), WSL |

## Install

```bash
pip install .          # from this folder; installs the module and a `sandbox-detect` command
```

Or copy `sandbox_detect.py` into your project. It has no dependencies.

## Use

```python
import sandbox_detect

report = sandbox_detect.detect()            # passive: reads env vars and a few files only
print(report.sandboxed)                     # True / False
print(report.confidence)                    # 0.0 - 1.0
print(report.environments)                  # e.g. ['docker', 'github-actions']
print(report.restrictions)                  # e.g. {'seccomp': 'filter', 'memory_limit_bytes': 536870912}

report = sandbox_detect.detect(active=True) # also try writes, subprocess, loopback socket
print(report.capabilities)                  # {'write_tmp': True, 'spawn_subprocess': False, ...}

report = sandbox_detect.detect(active=True, network=True)  # plus one DNS lookup of example.com

if sandbox_detect.is_sandboxed():
    ...                                     # adapt plans to the environment

print(report.to_json())                     # full report, including every signal and why
```

Command line:

```bash
sandbox-detect                 # human-readable summary  (or: python sandbox_detect.py)
sandbox-detect --json          # JSON report
sandbox-detect --active        # include capability checks
sandbox-detect --active --network
sandbox-detect --exit-code     # exit status 10 if sandboxed, 0 if not
```

Example output on an ordinary Windows 11 desktop (this was run while building the library):

```
sandboxed:    no
confidence:   0.00
platform:     win32
environments: none detected
restrictions:
  windows_app_container: False
capabilities (active checks):
  bind_loopback: yes
  spawn_subprocess: yes
  write_cwd: yes
  write_home: yes
  write_tmp: yes
```

## How it decides

Each check that fires adds a `Signal(name, category, weight, detail, environment)`. Signals in the categories `container`, `app-sandbox`, `restriction` and `wasm` count toward the verdict:

```
confidence = 1 - product(1 - weight)        sandboxed = confidence >= 0.5
```

So one strong indicator (such as `/.dockerenv`, weight 0.9) is enough on its own. Weak indicators (a cgroup memory limit, 0.3) only count when several agree. `ci`, `virtualization` and `capability` signals are reported for context only. A CI runner or a WSL VM is not by itself a sandbox. Every signal carries a plain-English `detail`, so an agent can explain why it reached its conclusion.

Design rules:

* **Safe by default.** Passive mode never writes, spawns or uses the network. Active checks write and delete one uniquely named temp file per directory, run `python -c pass`, and bind and close a loopback socket. They only run with `--network` / `network=True`, and only for one DNS lookup.
* **Never crashes the agent.** Inside a sandbox many reads fail. Every host access returns `None`/`False` on error, and an exception in any check goes into `restrictions["check_errors"]` instead of being raised.
* **Testable anywhere.** All host access goes through a probe object. `SystemProbe` reads the real machine. `FakeProbe(files=..., env=..., platform=..., app_container=..., euid=..., active=...)` replays a described environment, so you can test how your agent reacts to, say, a seccomp-filtered Kubernetes pod on a laptop.
* **Extensible.** `sandbox_detect.PASSIVE_CHECKS` is a plain list of functions `check(probe, signals, restrictions)`. You can append your own.

## Tests

```bash
python -m unittest test_sandbox_detect -v      # or: python -m pytest test_sandbox_detect.py
```

41 tests, all passing on Windows 11 / CPython 3 when this was built. They cover:

* **Simulated sandboxes** (`FakeProbe`): Docker (with `/.dockerenv`, and cgroup-v1 path only), Podman, Kubernetes, LXC (via `/proc/1/environ`), systemd-nspawn, an unknown container manager, gVisor (current and older version strings), Flatpak, Snap, macOS App Sandbox, Windows AppContainer, Emscripten and WASI, seccomp + no_new_privs, root with Docker's default reduced capability set compared with full capabilities, user namespaces, cgroup v1/v2 limits, CI and WSL treated as context, Docker inside CI.
* **Plain hosts** (Linux, Windows, macOS) are not flagged.
* **Active checks**: off by default, denied capabilities raise confidence, the network check runs only on request, unknown results don't count.
* **Robustness**: garbage `/proc` contents, a check that raises, JSON round trip.
* **Real machine**: passive and active detection on the host running the tests, the real Windows `GetTokenInformation` call, and the CLI.

## Where the indicators come from

Each indicator was checked against the source below on 2026-12-26.

| Indicator | Source |
|---|---|
| `container` env var for PID 1, `/run/host/container-manager` | systemd, *Container Interface*: https://systemd.io/CONTAINER_INTERFACE/ |
| `/.dockerenv` | Moby source, `daemon/initlayer/setup_unix.go` (`"/.dockerenv": "file"`): https://github.com/moby/moby/blob/master/daemon/initlayer/setup_unix.go |
| `/run/.containerenv` | `podman-run(1)`: https://docs.podman.io/en/latest/markdown/podman-run.1.html |
| `KUBERNETES_SERVICE_HOST`, service-account mount | Kubernetes, *Accessing the Kubernetes API from a Pod*: https://kubernetes.io/docs/tasks/run-application/access-api-from-pod/ |
| `container=firejail` | Firejail source, `src/firejail/env.c`: https://github.com/netblue30/firejail/blob/master/src/firejail/env.c |
| gVisor `-gvisor` release and fixed build string | gVisor source, `pkg/sentry/kernel/version/version.go`: https://github.com/google/gvisor/blob/master/pkg/sentry/kernel/version/version.go |
| `/.flatpak-info` | `flatpak-metadata(5)`: https://man7.org/linux/man-pages/man5/flatpak-metadata.5.html |
| `FLATPAK_ID` | `flatpak-run(1)`: https://man7.org/linux/man-pages/man1/flatpak-run.1.html |
| `SNAP`, `SNAP_NAME` | Snapcraft forum copy of the snap environment-variable docs: https://forum.snapcraft.io/t/environment-variables/7983 |
| `Seccomp`, `NoNewPrivs`, `CapEff` in `/proc/self/status` | `proc_pid_status(5)`: https://man7.org/linux/man-pages/man5/proc_pid_status.5.html |
| `/proc/self/cgroup` format | `cgroups(7)`: https://man7.org/linux/man-pages/man7/cgroups.7.html |
| `TokenIsAppContainer` (= 29) | Microsoft, `TOKEN_INFORMATION_CLASS`: https://learn.microsoft.com/en-us/windows/win32/api/winnt/ne-winnt-token_information_class |
| `sys.platform` = `emscripten` / `wasi` | Python `sys` docs: https://docs.python.org/3/library/sys.html |
| `GITHUB_ACTIONS`, `CI` | GitHub Actions variables reference: https://docs.github.com/en/actions/reference/workflows-and-actions/variables |

**Not verified against official documentation. Treated as heuristics with lower weight or context-only:**

* `APP_SANDBOX_CONTAINER_ID` (macOS App Sandbox) is a widely used convention, but Apple's documentation pages could not be read to confirm it. Weight 0.6.
* `WSL_DISTRO_NAME` and `microsoft` in `/proc/version` (WSL) are context only and do not affect the verdict.
* The runtime names in cgroup paths (`docker`, `kubepods`, `libpod`, ...), the "PID 1 is not an init system" check, the cgroup-v2 `memory.max` / `cpu.max` / `pids.max` limits, the uid_map identity check, and the CI variables other than GitHub's are common practice rather than individually sourced. That is why they carry medium or low weights (0.3 to 0.6), or none for CI.

## Limitations

* Detection is best-effort. A sandbox that hides all of these markers (for example, a full VM with no guest hints) looks like a normal host. A determined environment can also fake any indicator. Treat the report as evidence, not proof.
* Full VMs (KVM, Hyper-V, Firecracker) are not detected as sandboxes. They are separate machines, not restricted processes.
* Windows Sandbox, Windows job objects / low integrity level, and macOS `sandbox-exec` profiles are not specifically detected. On those, `active=True` capability checks are the practical signal.

## How the deliverable is met

| Bounty requirement | Where |
|---|---|
| Cross-platform library to detect restricted / sandboxed environments | `sandbox_detect.py` (Linux, macOS, Windows, WASM; standard library only) |
| Working code | `sandbox_detect.py`, plus a CLI via `python sandbox_detect.py` or the `sandbox-detect` entry point |
| Sample tests, including tests for common sandboxes | `test_sandbox_detect.py` (41 tests: Docker, Podman, Kubernetes, LXC, nspawn, gVisor, Flatpak, Snap, AppContainer, WASM, seccomp, ...) |
| Installation / usage docs (README) | this file |
| Public GitHub repository | This folder is published in `AIUNION-wtf/bounty-work`. It is package-ready (`pyproject.toml`). Publishing to PyPI is left to the administrator. |

Substitutions: none in language (Python was the natural choice). The "public repository" is the bounty-work folder rather than a separate repo.

License: MIT.

*Produced by the AIUNION administrator using Claude (Anthropic) via Claude Code.*
