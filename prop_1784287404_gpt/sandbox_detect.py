"""sandbox_detect - let an AI agent find out whether it runs in a restricted
or sandboxed execution environment.

Pure Python standard library, Python 3.8+, works on Linux, macOS, Windows and
WebAssembly builds of CPython. Nothing is installed or changed on the host.

Quick use::

    import sandbox_detect
    report = sandbox_detect.detect()
    print(report.sandboxed, report.confidence, report.environments)
    print(report.to_json())

Command line::

    python sandbox_detect.py            # human-readable summary
    python sandbox_detect.py --json     # machine-readable report
    python sandbox_detect.py --active   # also try writes / subprocess / sockets

Design
------
* **Passive checks** (the default) only read environment variables and a few
  well-known files such as ``/.dockerenv`` or ``/proc/self/status``. They never
  write, spawn processes or touch the network.
* **Active checks** (``active=True``) find out what the agent can actually do:
  write to the working directory, temp dir and home, start a subprocess, open a
  loopback socket. ``network=True`` additionally tries one DNS lookup.
* All host access goes through a *probe* object. :class:`SystemProbe` reads the
  real machine; :class:`FakeProbe` replays a described environment, which is
  how the test-suite simulates Docker, Kubernetes, Flatpak and the rest on any
  host.

Each finding is a :class:`Signal` with a category and a weight in [0, 1]. The
overall ``confidence`` that the process is sandboxed is
``1 - prod(1 - weight)`` over signals that count toward sandboxing, and
``sandboxed`` is ``confidence >= 0.5``. Context signals (CI systems, WSL,
virtualisation) are reported but do not by themselves mark a sandbox.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import tempfile
import uuid
from dataclasses import asdict, dataclass, field
from typing import Callable, Dict, List, Mapping, Optional

__version__ = "1.0.0"

__all__ = [
    "Signal",
    "Report",
    "SystemProbe",
    "FakeProbe",
    "detect",
    "is_sandboxed",
    "main",
]

# Categories whose signals count toward "sandboxed".
SANDBOX_CATEGORIES = ("container", "app-sandbox", "restriction", "wasm")
# Categories that are reported as context only.
CONTEXT_CATEGORIES = ("ci", "virtualization", "capability")

THRESHOLD = 0.5


# --------------------------------------------------------------------------
# Data model
# --------------------------------------------------------------------------


@dataclass
class Signal:
    """One piece of evidence."""

    name: str  # short machine id, e.g. "dockerenv-file"
    category: str  # see SANDBOX_CATEGORIES / CONTEXT_CATEGORIES
    weight: float  # 0..1, how strongly this implies a sandbox
    detail: str  # human-readable explanation
    environment: Optional[str] = None  # e.g. "docker", "flatpak"


@dataclass
class Report:
    """Result of :func:`detect`."""

    sandboxed: bool
    confidence: float
    environments: List[str]
    signals: List[Signal]
    restrictions: Dict[str, object] = field(default_factory=dict)
    capabilities: Dict[str, Optional[bool]] = field(default_factory=dict)
    platform: str = ""
    active_checks: bool = False

    def to_dict(self) -> dict:
        d = asdict(self)
        d["version"] = __version__
        return d

    def to_json(self, indent: Optional[int] = 2) -> str:
        return json.dumps(self.to_dict(), indent=indent, sort_keys=True)

    def summary(self) -> str:
        lines = [
            "sandboxed:    %s" % ("yes" if self.sandboxed else "no"),
            "confidence:   %.2f" % self.confidence,
            "platform:     %s" % self.platform,
            "environments: %s" % (", ".join(self.environments) or "none detected"),
        ]
        if self.signals:
            lines.append("signals:")
            for s in self.signals:
                lines.append("  [%s %.2f] %s - %s" % (s.category, s.weight, s.name, s.detail))
        if self.restrictions:
            lines.append("restrictions:")
            for k in sorted(self.restrictions):
                lines.append("  %s: %s" % (k, self.restrictions[k]))
        if self.capabilities:
            lines.append("capabilities (active checks):")
            for k in sorted(self.capabilities):
                v = self.capabilities[k]
                lines.append("  %s: %s" % (k, "unknown" if v is None else ("yes" if v else "no")))
        return "\n".join(lines)


# --------------------------------------------------------------------------
# Probes: the only place that touches the host
# --------------------------------------------------------------------------


class SystemProbe:
    """Reads the real machine. Every method swallows errors and returns None /
    False, because inside a sandbox many reads are expected to fail."""

    def __init__(self) -> None:
        self.platform: str = sys.platform
        self.env: Mapping[str, str] = os.environ

    def read(self, path: str, limit: int = 65536) -> Optional[str]:
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as fh:
                return fh.read(limit)
        except (OSError, ValueError):
            return None

    def exists(self, path: str) -> bool:
        try:
            return os.path.exists(path)
        except (OSError, ValueError):
            return False

    def euid(self) -> Optional[int]:
        fn = getattr(os, "geteuid", None)
        try:
            return fn() if fn else None
        except OSError:
            return None

    def windows_app_container(self) -> Optional[bool]:
        """True if the process token is an AppContainer token (Windows only).

        Uses GetTokenInformation(TokenIsAppContainer). Returns None when the
        check cannot be made (not Windows, ctypes unavailable, API failure).
        """
        if not self.platform.startswith("win"):
            return None
        try:
            import ctypes
            from ctypes import wintypes

            advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.GetCurrentProcess.restype = wintypes.HANDLE
            advapi32.OpenProcessToken.argtypes = [
                wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
            advapi32.OpenProcessToken.restype = wintypes.BOOL
            advapi32.GetTokenInformation.argtypes = [
                wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p,
                wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
            advapi32.GetTokenInformation.restype = wintypes.BOOL
            kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

            TOKEN_QUERY = 0x0008
            TOKEN_IS_APP_CONTAINER = 29  # TOKEN_INFORMATION_CLASS value
            token = wintypes.HANDLE()
            if not advapi32.OpenProcessToken(
                    kernel32.GetCurrentProcess(), TOKEN_QUERY, ctypes.byref(token)):
                return None
            try:
                value = wintypes.DWORD(0)
                size = wintypes.DWORD(0)
                ok = advapi32.GetTokenInformation(
                    token, TOKEN_IS_APP_CONTAINER, ctypes.byref(value),
                    ctypes.sizeof(value), ctypes.byref(size))
                if not ok:
                    return None
                return bool(value.value)
            finally:
                kernel32.CloseHandle(token)
        except Exception:  # pragma: no cover - depends on host
            return None

    # ---- active checks -------------------------------------------------

    def can_write(self, directory: Optional[str]) -> Optional[bool]:
        if not directory:
            return None
        path = os.path.join(directory, ".sandbox_detect_%s.tmp" % uuid.uuid4().hex)
        try:
            with open(path, "w") as fh:
                fh.write("x")
        except OSError:
            return False
        try:
            os.remove(path)
        except OSError:
            pass
        return True

    def can_spawn(self) -> Optional[bool]:
        exe = sys.executable
        if not exe:
            return False
        try:
            r = subprocess.run([exe, "-c", "pass"], stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, timeout=15)
            return r.returncode == 0
        except (OSError, subprocess.SubprocessError, RuntimeError):
            return False

    def can_bind_loopback(self) -> Optional[bool]:
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        except (OSError, AttributeError):
            return False
        try:
            s.bind(("127.0.0.1", 0))
            s.listen(1)
            return True
        except OSError:
            return False
        finally:
            s.close()

    def can_resolve_dns(self, host: str = "example.com", timeout: float = 3.0) -> Optional[bool]:
        old = socket.getdefaulttimeout()
        try:
            socket.setdefaulttimeout(timeout)
            socket.getaddrinfo(host, 443)
            return True
        except (OSError, UnicodeError):
            return False
        finally:
            socket.setdefaulttimeout(old)


class FakeProbe(SystemProbe):
    """A probe that replays a described environment. Used by the tests and
    useful for checking how your agent reacts to a given sandbox.

    ``files`` maps path -> content (use "" for files that only need to exist).
    ``active`` maps active-check names (``can_write_cwd``, ``can_write_tmp``,
    ``can_write_home``, ``can_spawn``, ``can_bind_loopback``,
    ``can_resolve_dns``) to booleans.
    """

    def __init__(self, files: Optional[Dict[str, str]] = None,
                 env: Optional[Dict[str, str]] = None, platform: str = "linux",
                 app_container: Optional[bool] = None, euid: Optional[int] = 1000,
                 active: Optional[Dict[str, Optional[bool]]] = None) -> None:
        self.platform = platform
        self.env = dict(env or {})
        self._files = dict(files or {})
        self._app_container = app_container
        self._euid = euid
        self._active = dict(active or {})

    def read(self, path: str, limit: int = 65536) -> Optional[str]:
        v = self._files.get(path)
        return None if v is None else v[:limit]

    def exists(self, path: str) -> bool:
        return path in self._files

    def euid(self) -> Optional[int]:
        return self._euid

    def windows_app_container(self) -> Optional[bool]:
        return self._app_container

    def can_write(self, directory: Optional[str]) -> Optional[bool]:
        return self._active.get("can_write:" + str(directory))

    def can_spawn(self) -> Optional[bool]:
        return self._active.get("can_spawn")

    def can_bind_loopback(self) -> Optional[bool]:
        return self._active.get("can_bind_loopback")

    def can_resolve_dns(self, host: str = "example.com", timeout: float = 3.0) -> Optional[bool]:
        return self._active.get("can_resolve_dns")


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------


def _status_fields(text: Optional[str]) -> Dict[str, str]:
    """Parse /proc/<pid>/status 'Key:\tvalue' lines."""
    out: Dict[str, str] = {}
    for line in (text or "").splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            out[k.strip()] = v.strip()
    return out


def _environ_vars(text: Optional[str]) -> Dict[str, str]:
    """Parse a NUL-separated /proc/<pid>/environ blob."""
    out: Dict[str, str] = {}
    for item in (text or "").split("\0"):
        if "=" in item:
            k, v = item.split("=", 1)
            out[k] = v
    return out


# Values of the `container` variable (systemd container interface) that name
# a known manager. Anything else non-empty is reported as "container:<value>".
_CONTAINER_VALUES = {
    "docker": "docker",
    "podman": "podman",
    "oci": "oci",
    "lxc": "lxc",
    "lxc-libvirt": "lxc",
    "systemd-nspawn": "systemd-nspawn",
    "firejail": "firejail",
    "rkt": "rkt",
    "wsl": "wsl",
    "flatpak": "flatpak",
}

# Substrings of /proc/self/cgroup that point at a container runtime.
_CGROUP_MARKERS = (
    ("kubepods", "kubernetes"),
    ("docker", "docker"),
    ("libpod", "podman"),
    ("containerd", "containerd"),
    ("cri-o", "cri-o"),
    ("crio-", "cri-o"),
    ("lxc", "lxc"),
    ("machine.slice/machine-", "systemd-nspawn"),
)

_CI_VARS = (
    ("GITHUB_ACTIONS", "github-actions"),
    ("GITLAB_CI", "gitlab-ci"),
    ("CIRCLECI", "circleci"),
    ("TRAVIS", "travis-ci"),
    ("BUILDKITE", "buildkite"),
    ("JENKINS_URL", "jenkins"),
    ("TF_BUILD", "azure-pipelines"),
    ("CODEBUILD_BUILD_ID", "aws-codebuild"),
)

# PID-1 process names that are typical of a container, not of a full OS boot.
_CONTAINER_PID1 = {"sh", "bash", "ash", "dash", "zsh", "python", "python3", "node",
                   "tini", "dumb-init", "sleep", "catatonit", "docker-init",
                   "s6-svscan", "supervisord", "bwrap"}


# --------------------------------------------------------------------------
# Individual checks. Each takes (probe, signals, restrictions).
# --------------------------------------------------------------------------


def _check_container_files(p: SystemProbe, sig: List[Signal], res: dict) -> None:
    if p.exists("/.dockerenv"):
        sig.append(Signal("dockerenv-file", "container", 0.9,
                          "/.dockerenv exists (created by Docker)", "docker"))
    if p.exists("/run/.containerenv"):
        sig.append(Signal("containerenv-file", "container", 0.9,
                          "/run/.containerenv exists (created by Podman)", "podman"))
    mgr = (p.read("/run/host/container-manager") or "").strip()
    if mgr:
        sig.append(Signal("host-container-manager", "container", 0.9,
                          "/run/host/container-manager names '%s'" % mgr,
                          _CONTAINER_VALUES.get(mgr, mgr)))


def _check_container_var(p: SystemProbe, sig: List[Signal], res: dict) -> None:
    value = p.env.get("container")
    source = "environment of this process"
    if not value:
        value = _environ_vars(p.read("/proc/1/environ")).get("container")
        source = "/proc/1/environ"
    value = (value or "").strip()
    if not value:
        return
    env_name = _CONTAINER_VALUES.get(value, "container:" + value)
    if value == "wsl":
        sig.append(Signal("container-var", "virtualization", 0.2,
                          "container=%s in %s" % (value, source), env_name))
    elif value == "flatpak":
        sig.append(Signal("container-var", "app-sandbox", 0.9,
                          "container=%s in %s" % (value, source), env_name))
    else:
        sig.append(Signal("container-var", "container", 0.9,
                          "container=%s in %s (systemd container interface)" % (value, source),
                          env_name))


def _check_cgroup(p: SystemProbe, sig: List[Signal], res: dict) -> None:
    text = p.read("/proc/self/cgroup")
    if not text:
        return
    lowered = text.lower()
    seen = set()
    for marker, env_name in _CGROUP_MARKERS:
        if marker in lowered and env_name not in seen:
            seen.add(env_name)
            sig.append(Signal("cgroup-path", "container", 0.6,
                              "/proc/self/cgroup mentions '%s'" % marker, env_name))
    # cgroup v2 namespaced root: a single "0::/" line is what a process sees
    # inside a cgroup namespace (containers) but also on some hosts, so this is
    # recorded only as a restriction fact, not as a signal.
    lines = [l for l in text.splitlines() if l.strip()]
    if lines == ["0::/"]:
        res["cgroup_v2_root_only"] = True


def _check_cgroup_limits(p: SystemProbe, sig: List[Signal], res: dict) -> None:
    mem = (p.read("/sys/fs/cgroup/memory.max") or "").strip()
    if mem and mem != "max" and mem.isdigit():
        res["memory_limit_bytes"] = int(mem)
        sig.append(Signal("cgroup-memory-limit", "restriction", 0.3,
                          "cgroup v2 memory.max = %s bytes" % mem))
    else:
        mem1 = (p.read("/sys/fs/cgroup/memory/memory.limit_in_bytes") or "").strip()
        # cgroup v1 reports a huge number (close to 2**63) when unlimited.
        if mem1.isdigit() and int(mem1) < 2 ** 60:
            res["memory_limit_bytes"] = int(mem1)
            sig.append(Signal("cgroup-memory-limit", "restriction", 0.3,
                              "cgroup v1 memory.limit_in_bytes = %s" % mem1))
    cpu = (p.read("/sys/fs/cgroup/cpu.max") or "").split()
    if len(cpu) == 2 and cpu[0] != "max" and cpu[0].isdigit() and cpu[1].isdigit() \
            and int(cpu[1]) > 0:
        cpus = int(cpu[0]) / int(cpu[1])
        res["cpu_limit"] = round(cpus, 3)
        sig.append(Signal("cgroup-cpu-limit", "restriction", 0.3,
                          "cgroup v2 cpu.max limits to %.2f CPUs" % cpus))
    pids = (p.read("/sys/fs/cgroup/pids.max") or "").strip()
    if pids.isdigit():
        res["pids_limit"] = int(pids)


def _check_kubernetes(p: SystemProbe, sig: List[Signal], res: dict) -> None:
    if p.env.get("KUBERNETES_SERVICE_HOST"):
        sig.append(Signal("kubernetes-env", "container", 0.85,
                          "KUBERNETES_SERVICE_HOST is set (injected into pods)", "kubernetes"))
    if p.exists("/var/run/secrets/kubernetes.io/serviceaccount"):
        sig.append(Signal("kubernetes-serviceaccount", "container", 0.85,
                          "Kubernetes service-account mount present", "kubernetes"))


def _check_pid1(p: SystemProbe, sig: List[Signal], res: dict) -> None:
    comm = (p.read("/proc/1/comm") or "").strip()
    if not comm:
        return
    res["pid1"] = comm
    if comm in _CONTAINER_PID1:
        sig.append(Signal("pid1-not-init", "container", 0.4,
                          "PID 1 is '%s', not an init system" % comm))


def _check_gvisor(p: SystemProbe, sig: List[Signal], res: dict) -> None:
    version = p.read("/proc/version") or ""
    # gVisor's sentry (pkg/sentry/kernel/version/version.go) reports a release
    # ending in "-gvisor" (currently 4.19.0-gvisor, or 5.15.0-gvisor with RDMA)
    # and the fixed build string below. Older releases reported 4.4.0 with the
    # same build string, so the build string alone is also accepted.
    if "-gvisor" in version:
        sig.append(Signal("gvisor-kernel-version", "container", 0.9,
                          "/proc/version kernel release ends in '-gvisor'", "gvisor"))
    elif "#1 SMP Sun Jan 10 15:06:54 PST 2016" in version:
        sig.append(Signal("gvisor-kernel-version", "container", 0.7,
                          "/proc/version carries gVisor's fixed build string", "gvisor"))


def _check_wsl(p: SystemProbe, sig: List[Signal], res: dict) -> None:
    version = (p.read("/proc/version") or "").lower()
    if p.env.get("WSL_DISTRO_NAME") or "microsoft" in version:
        sig.append(Signal("wsl", "virtualization", 0.1,
                          "Windows Subsystem for Linux (a VM, not a sandbox)", "wsl"))


def _check_flatpak_snap(p: SystemProbe, sig: List[Signal], res: dict) -> None:
    if p.exists("/.flatpak-info") or p.env.get("FLATPAK_ID"):
        sig.append(Signal("flatpak", "app-sandbox", 0.9,
                          "/.flatpak-info or FLATPAK_ID present", "flatpak"))
    if p.env.get("SNAP") and p.env.get("SNAP_NAME"):
        sig.append(Signal("snap", "app-sandbox", 0.8,
                          "SNAP and SNAP_NAME set (snap '%s')" % p.env.get("SNAP_NAME"), "snap"))


def _check_macos(p: SystemProbe, sig: List[Signal], res: dict) -> None:
    if not p.platform == "darwin":
        return
    # Widely used convention, but not found in Apple's public documentation,
    # so it carries a lower weight than the documented indicators.
    if p.env.get("APP_SANDBOX_CONTAINER_ID"):
        sig.append(Signal("macos-app-sandbox", "app-sandbox", 0.6,
                          "APP_SANDBOX_CONTAINER_ID is set (heuristic)", "macos-app-sandbox"))


def _check_windows(p: SystemProbe, sig: List[Signal], res: dict) -> None:
    if not p.platform.startswith("win"):
        return
    ac = p.windows_app_container()
    res["windows_app_container"] = ac
    if ac:
        sig.append(Signal("windows-appcontainer", "app-sandbox", 0.95,
                          "process token is an AppContainer token", "windows-appcontainer"))


def _check_wasm(p: SystemProbe, sig: List[Signal], res: dict) -> None:
    if p.platform in ("emscripten", "wasi"):
        sig.append(Signal("wasm-platform", "wasm", 0.95,
                          "sys.platform is '%s' (WebAssembly runtime)" % p.platform, p.platform))


def _check_linux_status(p: SystemProbe, sig: List[Signal], res: dict) -> None:
    st = _status_fields(p.read("/proc/self/status"))
    if not st:
        return
    seccomp = st.get("Seccomp")
    if seccomp is not None:
        mode = {"0": "disabled", "1": "strict", "2": "filter"}.get(seccomp, seccomp)
        res["seccomp"] = mode
        if seccomp in ("1", "2"):
            sig.append(Signal("seccomp", "restriction", 0.5,
                              "seccomp mode is '%s'" % mode))
    nnp = st.get("NoNewPrivs")
    if nnp is not None:
        res["no_new_privs"] = nnp == "1"
        if nnp == "1":
            sig.append(Signal("no-new-privs", "restriction", 0.2,
                              "no_new_privs is set (cannot gain privileges via exec)"))
    cap = st.get("CapEff")
    if cap is not None:
        res["cap_eff"] = cap
        last = (p.read("/proc/sys/kernel/cap_last_cap") or "").strip()
        euid = p.euid()
        try:
            cap_val = int(cap, 16)
        except ValueError:
            cap_val = None
        if cap_val is not None and last.isdigit() and euid == 0:
            full = (1 << (int(last) + 1)) - 1
            if cap_val != full:
                res["root_with_reduced_caps"] = True
                sig.append(Signal("reduced-capabilities", "restriction", 0.6,
                                  "running as root but CapEff=%s is not the full set" % cap))


def _check_user_namespace(p: SystemProbe, sig: List[Signal], res: dict) -> None:
    text = (p.read("/proc/self/uid_map") or "").strip()
    if not text:
        return
    rows = [r.split() for r in text.splitlines() if r.strip()]
    if rows == [["0", "0", "4294967295"]]:
        res["user_namespace"] = False
        return
    res["user_namespace"] = True
    sig.append(Signal("user-namespace", "restriction", 0.5,
                      "uid_map is not the identity map (%s)" % " / ".join(" ".join(r) for r in rows)))


def _check_ci(p: SystemProbe, sig: List[Signal], res: dict) -> None:
    for var, name in _CI_VARS:
        if p.env.get(var):
            sig.append(Signal("ci-" + name, "ci", 0.0, "%s is set" % var, name))
            return
    if (p.env.get("CI") or "").lower() in ("true", "1"):
        sig.append(Signal("ci-generic", "ci", 0.0, "CI is set", "ci"))


PASSIVE_CHECKS: List[Callable[[SystemProbe, List[Signal], dict], None]] = [
    _check_container_files,
    _check_container_var,
    _check_cgroup,
    _check_cgroup_limits,
    _check_kubernetes,
    _check_pid1,
    _check_gvisor,
    _check_wsl,
    _check_flatpak_snap,
    _check_macos,
    _check_windows,
    _check_wasm,
    _check_linux_status,
    _check_user_namespace,
    _check_ci,
]


def _active_checks(p: SystemProbe, sig: List[Signal], network: bool) -> Dict[str, Optional[bool]]:
    try:
        cwd: Optional[str] = os.getcwd()
    except OSError:
        cwd = None
    home = os.path.expanduser("~")
    home = None if home == "~" else home
    try:
        tmp: Optional[str] = tempfile.gettempdir()
    except (OSError, IndexError, FileNotFoundError):
        tmp = None
    caps: Dict[str, Optional[bool]] = {
        "write_cwd": p.can_write(cwd),
        "write_tmp": p.can_write(tmp),
        "write_home": p.can_write(home),
        "spawn_subprocess": p.can_spawn(),
        "bind_loopback": p.can_bind_loopback(),
    }
    if network:
        caps["resolve_dns"] = p.can_resolve_dns()
    weights = {"write_cwd": 0.3, "write_tmp": 0.5, "write_home": 0.2,
               "spawn_subprocess": 0.6, "bind_loopback": 0.4, "resolve_dns": 0.3}
    for k, v in caps.items():
        if v is False:
            sig.append(Signal("denied-" + k.replace("_", "-"), "restriction",
                              weights[k], "active check failed: cannot %s" % k.replace("_", " ")))
    return caps


# --------------------------------------------------------------------------
# Public API
# --------------------------------------------------------------------------


def detect(active: bool = False, network: bool = False,
           probe: Optional[SystemProbe] = None) -> Report:
    """Inspect the current environment and return a :class:`Report`.

    :param active: also run write / subprocess / loopback-socket checks.
    :param network: with ``active``, also try one DNS lookup (example.com).
    :param probe: alternative probe (e.g. :class:`FakeProbe`) for testing.
    """
    p = probe or SystemProbe()
    signals: List[Signal] = []
    restrictions: Dict[str, object] = {}
    for check in PASSIVE_CHECKS:
        try:
            check(p, signals, restrictions)
        except Exception as exc:  # a broken check must never crash the agent
            restrictions.setdefault("check_errors", []).append(  # type: ignore[union-attr]
                "%s: %s" % (check.__name__, exc))
    capabilities: Dict[str, Optional[bool]] = {}
    if active:
        capabilities = _active_checks(p, signals, network)

    remaining = 1.0
    for s in signals:
        if s.category in SANDBOX_CATEGORIES:
            remaining *= 1.0 - max(0.0, min(1.0, s.weight))
    confidence = round(1.0 - remaining, 4)

    environments: List[str] = []
    for s in signals:
        if s.environment and s.environment not in environments:
            environments.append(s.environment)

    return Report(
        sandboxed=confidence >= THRESHOLD,
        confidence=confidence,
        environments=environments,
        signals=signals,
        restrictions=restrictions,
        capabilities=capabilities,
        platform=p.platform,
        active_checks=active,
    )


def is_sandboxed(active: bool = False) -> bool:
    """Shortcut: ``True`` if :func:`detect` thinks this is a sandbox."""
    return detect(active=active).sandboxed


def main(argv: Optional[List[str]] = None) -> int:
    import argparse

    ap = argparse.ArgumentParser(
        prog="sandbox-detect",
        description="Detect whether this process runs in a sandbox or container.")
    ap.add_argument("--json", action="store_true", help="print the full report as JSON")
    ap.add_argument("--active", action="store_true",
                    help="also test writes, subprocess spawning and loopback sockets")
    ap.add_argument("--network", action="store_true",
                    help="with --active, also try one DNS lookup")
    ap.add_argument("--exit-code", action="store_true",
                    help="exit 10 if sandboxed, 0 if not (for shell scripts)")
    ap.add_argument("--version", action="version", version="%(prog)s " + __version__)
    args = ap.parse_args(argv)
    report = detect(active=args.active or args.network, network=args.network)
    print(report.to_json() if args.json else report.summary())
    if args.exit_code:
        return 10 if report.sandboxed else 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
