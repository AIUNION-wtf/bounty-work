"""Demo: an agent sandbox strips network and tool-execution syscalls; appeals come out.

    python demo.py            # live on Linux, offline elsewhere
    python demo.py --offline  # force the offline (BPF interpreter + OCI profile) path

Live mode (Linux x86_64/aarch64): installs a real seccomp filter in forked probe
children (your shell/process is never sandboxed), probes each autonomy-critical
syscall and prints one JSON appeal signal per denial.

Offline mode: runs the *same* filter bytecode through the library's BPF
interpreter, then evaluates a small Docker-style JSON profile.
"""

import errno
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import seccomp_appeal as sa  # noqa: E402

POLICY = {
    "connect": (sa.SECCOMP_RET_ERRNO, errno.EPERM),       # no reaching APIs/supervisor
    "socket": (sa.SECCOMP_RET_ERRNO, errno.EACCES),       # no sockets at all
    "execve": (sa.SECCOMP_RET_KILL_PROCESS, 0),           # running a tool kills the agent
    "ptrace": (sa.SECCOMP_RET_TRAP, 0),                   # no debugging own children
}

PROFILE = {
    "defaultAction": "SCMP_ACT_ERRNO",
    "syscalls": [
        {"names": ["read", "write", "openat", "mmap", "mprotect", "clone", "kill",
                   "socket", "connect", "sendto", "recvfrom"], "action": "SCMP_ACT_ALLOW"},
        {"names": ["execve"], "action": "SCMP_ACT_KILL_PROCESS"},
    ],
}


def show(title, signals):
    print("\n== %s: %d appeal signal(s)" % (title, len(signals)))
    for s in signals:
        d = s["denial"]
        print("  - %-9s action=%-12s errno=%-7s criticality=%-8s -> %s" % (
            d["syscall"], d["action"], d["errno_name"], s["capability"]["criticality"],
            s["appeal"]["requested_remedy"]))
    if signals:
        print("\nFirst signal in full:")
        print(json.dumps(signals[0], indent=2, sort_keys=True))


def main():
    offline = "--offline" in sys.argv or not (sys.platform.startswith("linux") and sa.native_arch())
    arch = sa.native_arch() or "x86_64"
    flt = sa.build_deny_filter(arch, POLICY)
    print("Policy filter: %d BPF instructions for %s, validator errors: %s"
          % (len(flt), arch, sa.validate_filter(flt) or "none"))

    if not offline:
        st = sa.read_seccomp_status()
        print("This process: seccomp=%s filters=%s no_new_privs=%s"
              % (st["seccomp_mode"], st["filter_count"], st["no_new_privs"]))
        em = sa.AppealEmitter(agent_id="demo-agent",
                              sandbox={"seccomp_mode": "filter", "filter_count": (st["filter_count"] or 0) + 1,
                                       "no_new_privs": True, "source": "demo policy (probe child)"})
        show("LIVE probe under real seccomp filter", em.emit_all(sa.probe_syscalls(pre_filter=flt)))

        em2 = sa.AppealEmitter(agent_id="demo-agent")
        with sa.AppealGuard(em2, "connect", suppress=True,
                            status={"seccomp_mode": "filter", "filter_count": 1, "no_new_privs": True}):
            raise PermissionError(errno.EPERM, "simulated connect() failure inside the agent")
        show("Runtime guard", em2.signals)
    else:
        print("(offline mode: no live seccomp on this host)")
        em = sa.AppealEmitter(agent_id="demo-agent",
                              sandbox={"seccomp_mode": "filter", "filter_count": 1, "source": "offline bpf"})
        show("BPF interpreter on the policy filter", em.emit_all(sa.scan_bpf([flt], arch)))

    em3 = sa.AppealEmitter(agent_id="demo-agent", sandbox={"source": "oci-profile:demo"})
    show("Docker/OCI profile evaluation", em3.emit_all(sa.scan_oci_profile(PROFILE, arch)))


if __name__ == "__main__":
    main()
