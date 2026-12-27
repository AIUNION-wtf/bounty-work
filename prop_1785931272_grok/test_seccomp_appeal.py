"""Unit tests for seccomp_appeal.  Run: python -B -m unittest -v test_seccomp_appeal

Offline tests (BPF interpreter, OCI profiles, schema, guard, /proc parsing) run on
any OS.  LiveLinuxTests install real seccomp filters in forked children and are
skipped automatically on non-Linux hosts.
"""

import errno
import io
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import seccomp_appeal as sa  # noqa: E402

DEMO_DENY = {
    "connect": (sa.SECCOMP_RET_ERRNO, errno.EPERM),
    "socket": (sa.SECCOMP_RET_ERRNO, errno.EACCES),
    "execve": (sa.SECCOMP_RET_KILL_PROCESS, 0),
    "ptrace": (sa.SECCOMP_RET_TRAP, 0),
}


class BpfInterpreterTests(unittest.TestCase):
    def setUp(self):
        self.f = sa.build_deny_filter("x86_64", DEMO_DENY)

    def test_built_filter_passes_kernel_style_validation(self):
        self.assertEqual(sa.validate_filter(self.f), [])
        self.assertEqual(sa.validate_filter(sa.build_deny_filter("aarch64", DEMO_DENY)), [])

    def test_encode_decode_roundtrip(self):
        raw = sa.encode_filter(self.f)
        self.assertEqual(len(raw), 8 * len(self.f))
        self.assertEqual(sa.decode_filter(raw), self.f)
        with self.assertRaises(ValueError):
            sa.decode_filter(raw[:-1])

    def test_actions_for_denied_and_allowed_syscalls(self):
        d = sa.evaluate_bpf([self.f], "connect")
        self.assertEqual((d.action, d.errno, d.nr), ("ERRNO", errno.EPERM, 42))
        self.assertEqual(sa.evaluate_bpf([self.f], "socket").errno, errno.EACCES)
        self.assertEqual(sa.evaluate_bpf([self.f], "execve").action, "KILL_PROCESS")
        self.assertEqual(sa.evaluate_bpf([self.f], "ptrace").action, "TRAP")
        self.assertEqual(sa.evaluate_bpf([self.f], "read").action, "ALLOW")
        self.assertEqual(sa.evaluate_bpf([self.f], "openat").action, "ALLOW")

    def test_wrong_architecture_is_killed(self):
        data = sa.seccomp_data(42, sa.AUDIT_ARCH_AARCH64)
        self.assertEqual(sa.run_bpf(self.f, data), sa.SECCOMP_RET_KILL_PROCESS)

    def test_scan_finds_exactly_the_denied_critical_syscalls(self):
        found = {d.syscall for d in sa.scan_bpf([self.f])}
        self.assertEqual(found, set(DEMO_DENY))

    def test_stacked_filters_lowest_action_wins(self):
        log_all = [sa.stmt(sa.BPF_RET | sa.BPF_K, sa.SECCOMP_RET_LOG)]
        errno_read = sa.build_deny_filter("x86_64", {"read": (sa.SECCOMP_RET_ERRNO, errno.EIO)})
        stack = [log_all, errno_read, self.f]
        self.assertEqual(sa.evaluate_bpf(stack, "read").errno, errno.EIO)
        self.assertEqual(sa.evaluate_bpf(stack, "execve").action, "KILL_PROCESS")
        self.assertEqual(sa.evaluate_bpf(stack, "write").action, "LOG")
        # KILL_PROCESS (0x80000000) must beat KILL_THREAD (0) despite the larger u32 value
        self.assertEqual(sa.combine_results([sa.SECCOMP_RET_KILL_THREAD, sa.SECCOMP_RET_KILL_PROCESS]),
                         sa.SECCOMP_RET_KILL_PROCESS)
        # equal actions: the newest filter's data is kept
        self.assertEqual(sa.combine_results([sa.SECCOMP_RET_ERRNO | 1, sa.SECCOMP_RET_ERRNO | 13]),
                         sa.SECCOMP_RET_ERRNO | 13)

    def test_argument_filter_with_alu_jset_scratch_and_ret_a(self):
        # deny socket(AF_INET=2) only; check via mask, scratch memory, TAX/TXA, RET A
        prog = [
            sa.stmt(sa.BPF_LD | sa.BPF_W | sa.BPF_ABS, 0),
            sa.jump(sa.BPF_JMP | sa.BPF_JEQ | sa.BPF_K, 41, 0, 9),
            sa.stmt(sa.BPF_LD | sa.BPF_W | sa.BPF_ABS, 16),        # args[0] low word
            sa.stmt(sa.BPF_ST, 3),
            sa.stmt(sa.BPF_LD | sa.BPF_MEM, 3),
            sa.stmt(sa.BPF_ALU | sa.BPF_AND | sa.BPF_K, 0xFF),
            sa.stmt(sa.BPF_MISC | sa.BPF_TAX, 0),
            sa.stmt(sa.BPF_MISC | sa.BPF_TXA, 0),
            sa.jump(sa.BPF_JMP | sa.BPF_JSET | sa.BPF_K, 0x2, 0, 2),
            sa.stmt(sa.BPF_LD | sa.BPF_IMM, sa.SECCOMP_RET_ERRNO | errno.EPERM),
            sa.stmt(sa.BPF_RET | sa.BPF_A, 0),
            sa.stmt(sa.BPF_RET | sa.BPF_K, sa.SECCOMP_RET_ALLOW),
        ]
        self.assertEqual(sa.validate_filter(prog), [])
        self.assertEqual(sa.evaluate_bpf([prog], "socket", args=[2, 1, 0]).action, "ERRNO")
        self.assertEqual(sa.evaluate_bpf([prog], "socket", args=[1, 1, 0]).action, "ALLOW")
        self.assertEqual(sa.evaluate_bpf([prog], "connect").action, "ALLOW")

    def test_alu_ops_and_runtime_division_by_zero(self):
        def calc(*ops):
            prog = [sa.stmt(sa.BPF_LD | sa.BPF_IMM, 100)] + list(ops) + [sa.stmt(sa.BPF_RET | sa.BPF_A, 0)]
            return sa.run_bpf(prog, sa.seccomp_data(0, 0))
        self.assertEqual(calc(sa.stmt(sa.BPF_ALU | sa.BPF_SUB | sa.BPF_K, 101)), 0xFFFFFFFF)
        self.assertEqual(calc(sa.stmt(sa.BPF_ALU | sa.BPF_MOD | sa.BPF_K, 7)), 2)
        self.assertEqual(calc(sa.stmt(sa.BPF_ALU | sa.BPF_LSH | sa.BPF_K, 4),
                              sa.stmt(sa.BPF_ALU | sa.BPF_RSH | sa.BPF_K, 2)), 400)
        self.assertEqual(calc(sa.stmt(sa.BPF_ALU | sa.BPF_NEG, 0)), (-100) & 0xFFFFFFFF)
        self.assertEqual(calc(sa.stmt(sa.BPF_LDX | sa.BPF_IMM, 0),
                              sa.stmt(sa.BPF_ALU | sa.BPF_DIV | sa.BPF_X, 0)), 0)  # => KILL_THREAD
        self.assertEqual(calc(sa.stmt(sa.BPF_LD | sa.BPF_W | sa.BPF_LEN, 0)), 64)

    def test_validator_rejects_bad_programs(self):
        self.assertTrue(sa.validate_filter([]))
        self.assertTrue(sa.validate_filter([sa.stmt(sa.BPF_LD | sa.BPF_W | sa.BPF_ABS, 6),
                                            sa.stmt(sa.BPF_RET | sa.BPF_K, 0)]))   # misaligned
        self.assertTrue(sa.validate_filter([sa.stmt(sa.BPF_LD | sa.BPF_W | sa.BPF_ABS, 64),
                                            sa.stmt(sa.BPF_RET | sa.BPF_K, 0)]))   # out of struct
        self.assertTrue(sa.validate_filter([sa.jump(sa.BPF_JMP | sa.BPF_JEQ | sa.BPF_K, 1, 5, 0),
                                            sa.stmt(sa.BPF_RET | sa.BPF_K, 0)]))   # jump out
        self.assertTrue(sa.validate_filter([sa.stmt(sa.BPF_LD | sa.BPF_IMM, 0)]))  # no return
        self.assertTrue(sa.validate_filter([sa.stmt(sa.BPF_LD | sa.BPF_B | sa.BPF_IND, 0),
                                            sa.stmt(sa.BPF_RET | sa.BPF_K, 0)]))   # not seccomp


DOCKER_LIKE = {
    "defaultAction": "SCMP_ACT_ERRNO",
    "defaultErrnoRet": errno.EPERM,
    "architectures": ["SCMP_ARCH_X86_64", "SCMP_ARCH_AARCH64"],
    "syscalls": [
        {"names": ["read", "write", "openat", "mmap", "mprotect", "clone", "execve", "kill",
                   "socket", "bind", "listen", "accept", "sendto", "recvfrom"],
         "action": "SCMP_ACT_ALLOW"},
        {"names": ["connect"], "action": "SCMP_ACT_ALLOW",
         "args": [{"index": 2, "value": 16, "op": "SCMP_CMP_LE"}]},
        {"names": ["ptrace"], "action": "SCMP_ACT_ALLOW", "includes": {"caps": ["CAP_SYS_PTRACE"]}},
        {"names": ["unshare"], "action": "SCMP_ACT_KILL_PROCESS"},
        {"names": ["setns"], "action": "SCMP_ACT_ERRNO", "errnoRet": errno.ENOSYS},
        {"names": ["process_vm_readv"], "action": "SCMP_ACT_ALLOW",
         "includes": {"arches": ["SCMP_ARCH_AARCH64"]}},
    ],
}


class OciProfileTests(unittest.TestCase):
    def test_allowlisted_syscalls_are_allowed(self):
        self.assertEqual(sa.evaluate_oci_profile(DOCKER_LIKE, "read").action, "ALLOW")

    def test_default_errno_and_explicit_errno(self):
        d = sa.evaluate_oci_profile(DOCKER_LIKE, "fork")
        self.assertEqual((d.action, d.errno), ("ERRNO", errno.EPERM))
        self.assertEqual(sa.evaluate_oci_profile(DOCKER_LIKE, "setns").errno, errno.ENOSYS)
        self.assertEqual(sa.evaluate_oci_profile(DOCKER_LIKE, "unshare").action, "KILL_PROCESS")
        # runtime-spec: a rule without errnoRet uses EPERM; defaultErrnoRet is only for defaultAction
        p = {"defaultAction": "SCMP_ACT_ERRNO", "defaultErrnoRet": errno.ENOSYS,
             "syscalls": [{"names": ["bind"], "action": "SCMP_ACT_ERRNO"}]}
        self.assertEqual(sa.evaluate_oci_profile(p, "bind").errno, errno.EPERM)
        self.assertEqual(sa.evaluate_oci_profile(p, "listen").errno, errno.ENOSYS)

    def test_argument_conditions(self):
        self.assertEqual(sa.evaluate_oci_profile(DOCKER_LIKE, "connect", args=[3, 0, 16]).action, "ALLOW")
        self.assertEqual(sa.evaluate_oci_profile(DOCKER_LIKE, "connect", args=[3, 0, 110]).action, "ERRNO")
        unknown = sa.evaluate_oci_profile(DOCKER_LIKE, "connect")
        self.assertEqual(unknown.action, "ERRNO")
        self.assertTrue(unknown.conditional)
        masked = {"defaultAction": "SCMP_ACT_ALLOW", "syscalls": [
            {"names": ["clone"], "action": "SCMP_ACT_ERRNO",
             "args": [{"index": 0, "value": 0x10000000, "valueTwo": 0x10000000, "op": "SCMP_CMP_MASKED_EQ"}]}]}
        self.assertEqual(sa.evaluate_oci_profile(masked, "clone", args=[0x10000011]).action, "ERRNO")
        self.assertEqual(sa.evaluate_oci_profile(masked, "clone", args=[0x11]).action, "ALLOW")

    def test_capability_and_arch_gated_rules(self):
        d = sa.evaluate_oci_profile(DOCKER_LIKE, "ptrace")
        self.assertEqual(d.action, "ALLOW")
        self.assertTrue(d.conditional)
        self.assertEqual(sa.evaluate_oci_profile(DOCKER_LIKE, "process_vm_readv", "x86_64").action, "ERRNO")
        self.assertEqual(sa.evaluate_oci_profile(DOCKER_LIKE, "process_vm_readv", "aarch64").action, "ALLOW")

    def test_scan_lists_denied_critical_syscalls(self):
        found = {d.syscall: d.action for d in sa.scan_oci_profile(DOCKER_LIKE)}
        self.assertEqual(set(found), {"fork", "execveat", "connect", "unshare", "setns",
                                      "process_vm_readv", "open"})
        self.assertNotIn("read", found)


class AppealSignalTests(unittest.TestCase):
    def test_signal_matches_schema_and_carries_denial(self):
        d = sa.evaluate_bpf([sa.build_deny_filter("x86_64", DEMO_DENY)], "connect")
        sig = sa.make_appeal(d, agent_id="agent-7", sandbox={"seccomp_mode": "filter"})
        self.assertEqual(sa.validate_appeal(sig), [])
        self.assertEqual(sig["schema"], sa.SCHEMA_ID)
        self.assertEqual(sig["denial"]["syscall"], "connect")
        self.assertEqual(sig["denial"]["errno_name"], "EPERM")
        self.assertEqual(sig["capability"]["category"], "network")
        self.assertEqual(sig["appeal"]["status"], "open")
        json.dumps(sig)  # serialisable

    def test_validator_catches_problems(self):
        sig = sa.make_appeal(sa.Denial("read", "ERRNO", "probe"))
        bad = dict(sig, denial=dict(sig["denial"], action="NOPE"))
        self.assertTrue(sa.validate_appeal(bad))
        self.assertTrue(sa.validate_appeal({"schema": sa.SCHEMA_ID}))
        self.assertTrue(sa.validate_appeal([]))

    def test_emitter_writes_jsonl_and_calls_callbacks(self):
        buf, seen = io.StringIO(), []
        em = sa.AppealEmitter(stream=buf, callbacks=[seen.append], agent_id="a1")
        denials = sa.scan_bpf([sa.build_deny_filter("x86_64", DEMO_DENY)])
        denials.append(sa.Denial("getpid", "ERRNO", "bpf-eval"))  # not autonomy-critical
        out = em.emit_all(denials)
        self.assertEqual(len(out), 4)
        lines = [json.loads(l) for l in buf.getvalue().splitlines()]
        self.assertEqual({l["denial"]["syscall"] for l in lines}, set(DEMO_DENY))
        self.assertEqual(len(seen), 4)
        self.assertTrue(all(l["agent"]["agent_id"] == "a1" for l in lines))


class GuardAndStatusTests(unittest.TestCase):
    FILTERED = {"seccomp_mode": "filter", "filter_count": 2, "no_new_privs": True, "arch": "x86_64"}

    def test_guard_emits_on_eperm_in_sandbox(self):
        em = sa.AppealEmitter()
        with self.assertRaises(PermissionError):
            with sa.AppealGuard(em, "connect", status=self.FILTERED):
                raise PermissionError(errno.EPERM, "Operation not permitted")
        self.assertEqual(len(em.signals), 1)
        self.assertEqual(em.signals[0]["denial"]["evidence"], "runtime")
        self.assertEqual(em.signals[0]["sandbox"]["filter_count"], 2)

    def test_guard_suppress_and_non_denial_errors(self):
        em = sa.AppealEmitter()
        with sa.AppealGuard(em, "execve", status=self.FILTERED, suppress=True) as g:
            raise OSError(errno.ENOSYS, "nosys")
        self.assertIsNotNone(g.signal)
        with self.assertRaises(FileNotFoundError):
            with sa.AppealGuard(em, "openat", status=self.FILTERED):
                raise FileNotFoundError(errno.ENOENT, "missing")
        with self.assertRaises(PermissionError):
            with sa.AppealGuard(em, "openat", status={"seccomp_mode": "disabled"}):
                raise PermissionError(errno.EACCES, "plain DAC denial")
        self.assertEqual(len(em.signals), 1)

    def test_parse_proc_status(self):
        text = "Name:\tagent\nNoNewPrivs:\t1\nSeccomp:\t2\nSeccomp_filters:\t3\n"
        st = sa.parse_proc_status(text)
        self.assertEqual(st, {"seccomp_mode": "filter", "seccomp_mode_raw": 2, "filter_count": 3,
                              "no_new_privs": True, "comm": "agent"})
        self.assertEqual(sa.parse_proc_status("Name:\tx\n")["seccomp_mode"], "unsupported")
        self.assertEqual(sa.parse_proc_status("Seccomp:\t0\nNoNewPrivs:\t0\n")["seccomp_mode"], "disabled")

    def test_classify_probe(self):
        self.assertIsNone(sa.classify_probe("connect", {"signal": None, "ret": -1, "errno": errno.EBADF}))
        self.assertIsNone(sa.classify_probe("connect", {"signal": None, "ret": 0, "errno": None}))
        d = sa.classify_probe("connect", {"signal": None, "ret": -1, "errno": errno.EPERM})
        self.assertEqual((d.action, d.errno), ("ERRNO", errno.EPERM))
        self.assertEqual(sa.classify_probe("execve", {"signal": sa.SIGSYS}).action, "UNKNOWN")
        self.assertIsNone(sa.classify_probe("execve", {"signal": 9}))
        self.assertIsNone(sa.classify_probe("read", {"signal": None, "ret": -1, "errno": errno.EINTR}))
        self.assertIsNone(sa.classify_probe("read", {"error": "child failed"}))

    def test_probe_table_covers_catalogued_syscalls_on_both_arches(self):
        for name in sa.PROBES:
            self.assertIn(name, sa.CRITICAL_SYSCALLS)
            self.assertIn(name, sa.SYSCALL_NUMBERS["x86_64"])
            self.assertIn(name, sa.SYSCALL_NUMBERS["aarch64"])


@unittest.skipUnless(sys.platform.startswith("linux") and sa.native_arch(), "needs Linux x86_64/aarch64")
class LiveLinuxTests(unittest.TestCase):
    def test_status_reads(self):
        st = sa.read_seccomp_status()
        self.assertIn(st["seccomp_mode"], ("disabled", "strict", "filter"))

    def test_real_filter_denials_produce_appeals(self):
        f = sa.build_deny_filter(sa.native_arch(), DEMO_DENY)
        names = ["connect", "socket", "execve", "ptrace", "read", "openat"]
        denials = {d.syscall: d for d in sa.probe_syscalls(names, pre_filter=f)}
        baseline = {d.syscall for d in sa.probe_syscalls(names)}
        for name in ("connect", "socket", "execve", "ptrace"):
            if name in baseline:
                continue  # already denied by the surrounding sandbox
            self.assertIn(name, denials)
        self.assertEqual(denials["connect"].errno, errno.EPERM)
        self.assertEqual(denials["socket"].errno, errno.EACCES)
        self.assertEqual(denials["execve"].action, "UNKNOWN")   # SIGSYS
        self.assertNotIn("read", set(denials) - baseline)
        self.assertNotIn("openat", set(denials) - baseline)
        em = sa.AppealEmitter()
        sigs = em.emit_all(denials.values())
        self.assertTrue(all(sa.validate_appeal(s) == [] for s in sigs))

    def test_caller_is_not_sandboxed_by_probing(self):
        before = sa.read_seccomp_status()["filter_count"]
        sa.probe_syscalls(["connect"], pre_filter=sa.build_deny_filter(sa.native_arch(), DEMO_DENY))
        self.assertEqual(sa.read_seccomp_status()["filter_count"], before)


if __name__ == "__main__":
    unittest.main()
