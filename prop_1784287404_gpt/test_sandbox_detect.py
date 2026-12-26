"""Tests for sandbox_detect.

Run with either:
    python -m unittest test_sandbox_detect -v
    python -m pytest test_sandbox_detect.py

Common sandboxes are simulated with FakeProbe so the suite runs the same on
any host. A few tests also run the real SystemProbe on the current machine.
"""

import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import sandbox_detect as sd  # noqa: E402
from sandbox_detect import FakeProbe, detect  # noqa: E402

# A typical bare-metal Linux host: init is systemd, identity uid_map, no
# seccomp, a single cgroup v2 line pointing at a user session.
HOST_FILES = {
    "/proc/1/comm": "systemd\n",
    "/proc/self/cgroup": "0::/user.slice/user-1000.slice/session-2.scope\n",
    "/proc/self/status": "Name:\tpython3\nNoNewPrivs:\t0\nSeccomp:\t0\nCapEff:\t0000000000000000\n",
    "/proc/self/uid_map": "         0          0 4294967295\n",
    "/proc/version": "Linux version 6.8.0-45-generic (buildd@lcy02) gcc 13.2.0\n",
    "/proc/sys/kernel/cap_last_cap": "40\n",
    "/sys/fs/cgroup/memory.max": "max\n",
    "/sys/fs/cgroup/cpu.max": "max 100000\n",
}


def host(**overrides):
    files = dict(HOST_FILES)
    files.update(overrides.pop("files", {}))
    return FakeProbe(files=files, **overrides)


def names(report):
    return [s.name for s in report.signals]


class HostTests(unittest.TestCase):
    def test_plain_linux_host_is_not_sandboxed(self):
        r = detect(probe=host())
        self.assertFalse(r.sandboxed)
        self.assertEqual(r.confidence, 0.0)
        self.assertEqual(r.environments, [])
        self.assertEqual(r.restrictions.get("seccomp"), "disabled")
        self.assertFalse(r.restrictions.get("user_namespace"))

    def test_empty_windows_host_is_not_sandboxed(self):
        r = detect(probe=FakeProbe(platform="win32", app_container=False))
        self.assertFalse(r.sandboxed)
        self.assertIs(r.restrictions["windows_app_container"], False)

    def test_macos_host_without_sandbox(self):
        self.assertFalse(detect(probe=FakeProbe(platform="darwin")).sandboxed)


class ContainerTests(unittest.TestCase):
    def test_docker(self):
        r = detect(probe=host(files={
            "/.dockerenv": "",
            "/proc/1/comm": "python3\n",
            "/proc/self/cgroup": "0::/\n",
        }))
        self.assertTrue(r.sandboxed)
        self.assertIn("docker", r.environments)
        self.assertIn("dockerenv-file", names(r))
        self.assertIn("pid1-not-init", names(r))
        self.assertTrue(r.restrictions["cgroup_v2_root_only"])

    def test_docker_cgroup_v1_without_dockerenv(self):
        r = detect(probe=host(files={
            "/proc/self/cgroup": "12:memory:/docker/3f1e9a\n11:cpu:/docker/3f1e9a\n",
        }))
        self.assertIn("docker", r.environments)
        self.assertTrue(r.sandboxed)  # 0.6 cgroup evidence alone

    def test_podman(self):
        r = detect(probe=host(files={"/run/.containerenv": "engine=\"podman-4.9\"\n"},
                              env={"container": "podman"}))
        self.assertTrue(r.sandboxed)
        self.assertEqual(r.environments[0], "podman")
        self.assertGreater(r.confidence, 0.95)

    def test_kubernetes(self):
        r = detect(probe=host(
            files={"/var/run/secrets/kubernetes.io/serviceaccount": "",
                   "/proc/self/cgroup": "0::/kubepods.slice/kubepods-burstable.slice/x\n"},
            env={"KUBERNETES_SERVICE_HOST": "10.96.0.1"}))
        self.assertTrue(r.sandboxed)
        self.assertIn("kubernetes", r.environments)
        self.assertGreater(r.confidence, 0.99)

    def test_lxc_via_pid1_environ(self):
        r = detect(probe=host(files={"/proc/1/environ": "PATH=/usr/bin\0container=lxc\0"}))
        self.assertTrue(r.sandboxed)
        self.assertIn("lxc", r.environments)
        sig = [s for s in r.signals if s.name == "container-var"][0]
        self.assertIn("/proc/1/environ", sig.detail)

    def test_systemd_nspawn(self):
        r = detect(probe=host(env={"container": "systemd-nspawn"},
                              files={"/run/host/container-manager": "systemd-nspawn\n"}))
        self.assertTrue(r.sandboxed)
        self.assertEqual(r.environments, ["systemd-nspawn"])

    def test_unknown_container_value_is_still_reported(self):
        r = detect(probe=host(env={"container": "mycorp-runner"}))
        self.assertTrue(r.sandboxed)
        self.assertIn("container:mycorp-runner", r.environments)

    def test_gvisor(self):
        r = detect(probe=host(files={
            "/proc/version": "Linux version 4.19.0-gvisor #1 SMP Sun Jan 10 15:06:54 PST 2016\n"}))
        self.assertTrue(r.sandboxed)
        self.assertIn("gvisor", r.environments)
        self.assertAlmostEqual(r.confidence, 0.9)

    def test_gvisor_older_release_string(self):
        r = detect(probe=host(files={
            "/proc/version": "Linux version 4.4.0 #1 SMP Sun Jan 10 15:06:54 PST 2016\n"}))
        self.assertTrue(r.sandboxed)
        self.assertAlmostEqual(r.confidence, 0.7)

    def test_cgroup_resource_limits(self):
        r = detect(probe=host(files={
            "/sys/fs/cgroup/memory.max": "536870912\n",
            "/sys/fs/cgroup/cpu.max": "50000 100000\n",
            "/sys/fs/cgroup/pids.max": "256\n",
        }))
        self.assertEqual(r.restrictions["memory_limit_bytes"], 536870912)
        self.assertEqual(r.restrictions["cpu_limit"], 0.5)
        self.assertEqual(r.restrictions["pids_limit"], 256)
        self.assertIn("cgroup-memory-limit", names(r))
        # 1 - 0.7 * 0.7 = 0.51: two resource limits together tip the balance.
        self.assertAlmostEqual(r.confidence, 0.51)
        self.assertTrue(r.sandboxed)

    def test_cgroup_v1_unlimited_memory_is_ignored(self):
        files = dict(HOST_FILES)
        del files["/sys/fs/cgroup/memory.max"]
        files["/sys/fs/cgroup/memory/memory.limit_in_bytes"] = "9223372036854771712\n"
        r = detect(probe=FakeProbe(files=files))
        self.assertNotIn("memory_limit_bytes", r.restrictions)


class AppSandboxTests(unittest.TestCase):
    def test_flatpak(self):
        r = detect(probe=host(files={"/.flatpak-info": "[Application]\nname=org.x.App\n"},
                              env={"FLATPAK_ID": "org.x.App"}))
        self.assertTrue(r.sandboxed)
        self.assertIn("flatpak", r.environments)

    def test_snap(self):
        r = detect(probe=host(env={"SNAP": "/snap/agent/12", "SNAP_NAME": "agent"}))
        self.assertTrue(r.sandboxed)
        self.assertIn("snap", r.environments)

    def test_snap_needs_both_variables(self):
        self.assertFalse(detect(probe=host(env={"SNAP": "/snap/x/1"})).sandboxed)

    def test_macos_app_sandbox(self):
        r = detect(probe=FakeProbe(platform="darwin",
                                   env={"APP_SANDBOX_CONTAINER_ID": "com.example.agent"}))
        self.assertTrue(r.sandboxed)
        self.assertIn("macos-app-sandbox", r.environments)

    def test_macos_variable_ignored_on_linux(self):
        r = detect(probe=host(env={"APP_SANDBOX_CONTAINER_ID": "x"}))
        self.assertFalse(r.sandboxed)

    def test_windows_appcontainer(self):
        r = detect(probe=FakeProbe(platform="win32", app_container=True))
        self.assertTrue(r.sandboxed)
        self.assertEqual(r.environments, ["windows-appcontainer"])

    def test_wasm_platforms(self):
        for plat in ("emscripten", "wasi"):
            r = detect(probe=FakeProbe(platform=plat))
            self.assertTrue(r.sandboxed, plat)
            self.assertIn(plat, r.environments)


class RestrictionTests(unittest.TestCase):
    def test_seccomp_filter_and_no_new_privs(self):
        r = detect(probe=host(files={
            "/proc/self/status": "Seccomp:\t2\nNoNewPrivs:\t1\nCapEff:\t0000000000000000\n"}))
        self.assertEqual(r.restrictions["seccomp"], "filter")
        self.assertTrue(r.restrictions["no_new_privs"])
        # 1 - 0.5 * 0.8 = 0.6
        self.assertAlmostEqual(r.confidence, 0.6)
        self.assertTrue(r.sandboxed)

    def test_root_with_reduced_capabilities(self):
        # Docker's default capability set as seen by root in a container.
        r = detect(probe=host(euid=0, files={
            "/proc/self/status": "Seccomp:\t0\nNoNewPrivs:\t0\nCapEff:\t00000000a80425fb\n"}))
        self.assertTrue(r.restrictions["root_with_reduced_caps"])
        self.assertTrue(r.sandboxed)

    def test_root_with_full_capabilities_is_not_flagged(self):
        r = detect(probe=host(euid=0, files={
            "/proc/self/status": "Seccomp:\t0\nNoNewPrivs:\t0\nCapEff:\t000001ffffffffff\n"}))
        self.assertNotIn("root_with_reduced_caps", r.restrictions)
        self.assertFalse(r.sandboxed)

    def test_user_namespace(self):
        r = detect(probe=host(files={"/proc/self/uid_map": "0 1000 1\n"}))
        self.assertTrue(r.restrictions["user_namespace"])
        self.assertIn("user-namespace", names(r))


class ContextTests(unittest.TestCase):
    def test_ci_is_context_only(self):
        r = detect(probe=host(env={"GITHUB_ACTIONS": "true", "CI": "true"}))
        self.assertFalse(r.sandboxed)
        self.assertEqual(r.environments, ["github-actions"])

    def test_generic_ci(self):
        r = detect(probe=host(env={"CI": "true"}))
        self.assertEqual(r.environments, ["ci"])

    def test_wsl_is_context_only(self):
        r = detect(probe=host(
            env={"WSL_DISTRO_NAME": "Ubuntu"},
            files={"/proc/version": "Linux version 5.15.153.1-microsoft-standard-WSL2\n"}))
        self.assertFalse(r.sandboxed)
        self.assertEqual(r.environments, ["wsl"])

    def test_docker_inside_ci(self):
        r = detect(probe=host(env={"GITHUB_ACTIONS": "true"}, files={"/.dockerenv": ""}))
        self.assertTrue(r.sandboxed)
        self.assertEqual(set(r.environments), {"docker", "github-actions"})


class ActiveCheckTests(unittest.TestCase):
    def test_active_checks_are_off_by_default(self):
        r = detect(probe=host())
        self.assertEqual(r.capabilities, {})
        self.assertFalse(r.active_checks)

    def test_denied_capabilities_mark_sandbox(self):
        p = host(active={"can_spawn": False, "can_bind_loopback": False})
        r = detect(active=True, probe=p)
        self.assertIs(r.capabilities["spawn_subprocess"], False)
        self.assertIs(r.capabilities["bind_loopback"], False)
        self.assertIn("denied-spawn-subprocess", names(r))
        self.assertNotIn("resolve_dns", r.capabilities)  # network off
        # 1 - 0.4 * 0.6 = 0.76
        self.assertAlmostEqual(r.confidence, 0.76)
        self.assertTrue(r.sandboxed)

    def test_network_check_only_when_requested(self):
        p = host(active={"can_resolve_dns": False})
        r = detect(active=True, network=True, probe=p)
        self.assertIs(r.capabilities["resolve_dns"], False)
        self.assertIn("denied-resolve-dns", names(r))

    def test_unknown_results_do_not_count(self):
        r = detect(active=True, probe=host())  # FakeProbe returns None
        self.assertFalse(r.sandboxed)
        self.assertTrue(all(v is None for v in r.capabilities.values()))


class RobustnessTests(unittest.TestCase):
    def test_broken_check_is_recorded_not_raised(self):
        def boom(p, sig, res):
            raise RuntimeError("kaboom")

        sd.PASSIVE_CHECKS.append(boom)
        try:
            r = detect(probe=host())
        finally:
            sd.PASSIVE_CHECKS.remove(boom)
        self.assertIn("boom: kaboom", r.restrictions["check_errors"])

    def test_garbage_proc_files(self):
        r = detect(probe=host(euid=0, files={
            "/proc/self/status": "garbage\nCapEff:\tzz\nSeccomp:\t9\n",
            "/proc/self/uid_map": "",
            "/sys/fs/cgroup/cpu.max": "50000 0\n",
            "/sys/fs/cgroup/memory.max": "lots\n",
        }))
        self.assertEqual(r.restrictions["seccomp"], "9")
        self.assertNotIn("cpu_limit", r.restrictions)
        self.assertFalse(r.sandboxed)

    def test_report_is_json_serialisable(self):
        r = detect(probe=host(files={"/.dockerenv": ""}))
        d = json.loads(r.to_json())
        self.assertTrue(d["sandboxed"])
        self.assertEqual(d["version"], sd.__version__)
        self.assertEqual(d["signals"][0]["environment"], "docker")
        self.assertIn("sandboxed:    yes", r.summary())


class RealSystemTests(unittest.TestCase):
    """Run against the machine the tests are on. They check that nothing
    crashes and the report is well-formed, not a particular verdict."""

    def test_passive_detect_on_this_machine(self):
        r = detect()
        self.assertIsInstance(r.sandboxed, bool)
        self.assertTrue(0.0 <= r.confidence <= 1.0)
        self.assertEqual(r.platform, sys.platform)
        self.assertNotIn("check_errors", r.restrictions)
        json.loads(r.to_json())

    def test_active_detect_on_this_machine(self):
        r = detect(active=True)
        for key in ("write_cwd", "write_tmp", "write_home", "spawn_subprocess", "bind_loopback"):
            self.assertIn(key, r.capabilities)
        # The test runner itself is writing temp files and running Python,
        # so these should succeed wherever the suite can run at all.
        self.assertTrue(r.capabilities["write_tmp"])
        self.assertTrue(r.capabilities["spawn_subprocess"])

    def test_can_write_reports_false_for_missing_dir(self):
        missing = os.path.join(tempfile.gettempdir(), "no_such_dir_sandbox_detect_xyz", "sub")
        self.assertFalse(sd.SystemProbe().can_write(missing))

    def test_windows_appcontainer_probe(self):
        v = sd.SystemProbe().windows_app_container()
        if sys.platform.startswith("win"):
            self.assertFalse(v)  # a normal test run is not in an AppContainer
        else:
            self.assertIsNone(v)

    def test_cli(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = sd.main(["--json"])
        self.assertEqual(rc, 0)
        self.assertIn("confidence", json.loads(buf.getvalue()))
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = sd.main(["--exit-code"])
        self.assertIn(rc, (0, 10))
        self.assertIn("sandboxed:", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
