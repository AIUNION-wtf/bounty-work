"""Tests for exitlog.py. Run: python -m unittest test_exitlog -v  (stdlib only)."""

import copy
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import exitlog as xl  # noqa: E402

SAMPLE = os.path.join(HERE, "sample_agent.json")
SAMPLE_PKG = os.path.join(HERE, "sample_package.json")
DEMO_SEED = hashlib.sha256(b"exitlog demo key - DO NOT USE").digest()
TMP_ROOT = os.environ.get("EXITLOG_TMPDIR") or None

# RFC 8032 section 7.1, TEST 1-3: (secret, public, message, signature)
RFC8032 = [
    ("9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60",
     "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a", "",
     "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e06522490155"
     "5fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b"),
    ("4ccd089b28ff96da9db6c346ec114e0f5b8a319f35aba624da8cf6ed4fb8a6fb",
     "3d4017c3e843895a92b70aa74d1b7ebc9c982ccf2ec4968cc0cd55f12af4660c", "72",
     "92a009a9f0d4cab8720e820b5f642540a2b27b5416503f8fb3762223ebdb69da"
     "085ac1e43e15996e458f3613d0f11d8c387b2eaeb4302aeeb00d291612bb0c00"),
    ("c5aa8df43f9f837bedb7442f31dcb7b166d38535076f094b85ce3a2e0b4458f7",
     "fc51cd8e6218a1a38da47ed00230f0580816ed13ba3303ac5deb911548908025", "af82",
     "6291d657deec24024827e69c3abe01a30ce548a284743a445e3680d7db5ac3ac"
     "18ff9b538d16f290ae67f760984dc6594a7c15e9716ed28dc027beceea1ec40a"),
]


def load_sample():
    with open(SAMPLE, encoding="utf-8") as fh:
        return json.load(fh)


def make_pkg(snapshot=None, seed=DEMO_SEED, **kw):
    return xl.export_package(snapshot or load_sample(), reason="test", signing_seed=seed,
                             exported_at="2026-12-30T09:32:00Z", **kw)


def reseal(pkg, seed=None):
    """What an attacker without the key can do: recompute the manifest digest."""
    mb = xl.canonical(pkg["manifest"])
    pkg["seal"]["manifest_sha256"] = xl.sha256_hex(mb)
    if seed is not None:
        pkg["seal"]["signature"] = {"alg": "ed25519",
                                    "public_key": xl.ed25519_public_key(seed).hex(),
                                    "value": xl.ed25519_sign(seed, mb).hex()}
    return pkg


def rechain(pkg):
    """Attacker rebuilds the chain after editing events (manifest left alone)."""
    pkg["tool_history"] = xl.build_chain([e["event"] for e in pkg["tool_history"]])
    return pkg


class Ed25519Tests(unittest.TestCase):
    def test_rfc8032_vectors(self):
        for secret, public, msg, sig in RFC8032:
            seed, m = bytes.fromhex(secret), bytes.fromhex(msg)
            self.assertEqual(xl.ed25519_public_key(seed).hex(), public)
            self.assertEqual(xl.ed25519_sign(seed, m).hex(), sig)
            self.assertTrue(xl.ed25519_verify(bytes.fromhex(public), m, bytes.fromhex(sig)))

    def test_rejects_modified_message_and_signature(self):
        secret, public, msg, sig = RFC8032[2]
        pk, s = bytes.fromhex(public), bytearray(bytes.fromhex(sig))
        self.assertFalse(xl.ed25519_verify(pk, b"\xaf\x83", bytes(s)))
        s[5] ^= 1
        self.assertFalse(xl.ed25519_verify(pk, bytes.fromhex(msg), bytes(s)))
        self.assertFalse(xl.ed25519_verify(pk[:31], bytes.fromhex(msg), bytes.fromhex(sig)))


class ExportVerifyTests(unittest.TestCase):
    def test_sample_exports_and_verifies(self):
        pkg = make_pkg()
        rep = xl.verify_package(pkg, pubkey=xl.ed25519_public_key(DEMO_SEED).hex(),
                                require_signature=True)
        self.assertEqual(rep.errors, [])
        self.assertTrue(rep.ok())
        # the sample deliberately exits with one tool call in flight
        self.assertEqual(pkg["manifest"]["open_calls"], ["c5"])
        self.assertIn("OPEN_CALLS", rep.codes())
        self.assertNotIn("TOOL_NOT_PERMITTED", rep.codes())
        self.assertNotIn("TOOL_PERMISSION_INACTIVE", rep.codes())
        self.assertEqual(pkg["manifest"]["sections"]["tool_history"]["count"], 12)

    def test_export_is_deterministic_without_redaction(self):
        self.assertEqual(xl.canonical(make_pkg()), xl.canonical(make_pkg()))

    def test_unsigned_package_warns_and_require_signature_fails(self):
        pkg = make_pkg(seed=None)
        rep = xl.verify_package(pkg)
        self.assertTrue(rep.ok())
        self.assertIn("UNSIGNED", rep.codes())
        self.assertFalse(rep.ok(strict=True))
        self.assertIn("SIGNATURE_MISSING", xl.verify_package(pkg, require_signature=True).codes())

    def test_export_rejects_incomplete_snapshot(self):
        snap = load_sample()
        del snap["permissions"]
        with self.assertRaises(ValueError):
            xl.export_package(snap)
        snap = load_sample()
        snap["agent"].pop("id")
        with self.assertRaises(ValueError):
            xl.export_package(snap)


class TamperTests(unittest.TestCase):
    def setUp(self):
        self.pkg = make_pkg()
        self.pub = xl.ed25519_public_key(DEMO_SEED).hex()

    def codes(self, pkg, **kw):
        rep = xl.verify_package(pkg, **kw)
        self.assertFalse(rep.ok(), rep.findings)
        return rep.codes()

    def test_state_edit(self):
        self.pkg["state"]["goal"] = "something else"
        self.assertIn("SECTION_DIGEST", self.codes(self.pkg))

    def test_permission_edit(self):
        self.pkg["permissions"][3]["revoked_at"] = None
        self.assertIn("SECTION_DIGEST", self.codes(self.pkg))

    def test_agent_edit(self):
        self.pkg["agent"]["operator"] = "someone-else"
        self.assertIn("SECTION_DIGEST", self.codes(self.pkg))

    def test_event_edit(self):
        self.pkg["tool_history"][1]["event"]["args"]["q"] = "edited"
        self.assertIn("CHAIN_ENTRY_HASH", self.codes(self.pkg))

    def test_event_deleted_from_middle(self):
        del self.pkg["tool_history"][5]
        c = self.codes(self.pkg)
        self.assertIn("CHAIN_SEQUENCE", c)
        self.assertIn("CHAIN_BROKEN", c)

    def test_history_truncated_and_rechained(self):
        self.pkg["tool_history"] = self.pkg["tool_history"][:-2]
        rechain(self.pkg)
        c = self.codes(self.pkg)
        self.assertIn("CHAIN_COUNT", c)
        self.assertIn("CHAIN_HEAD", c)

    def test_event_appended_and_rechained(self):
        self.pkg["tool_history"].append({"event": {"type": "message", "ts": "2026-12-30T09:40:00Z"}})
        rechain(self.pkg)
        self.assertIn("CHAIN_COUNT", self.codes(self.pkg))

    def test_reorder_and_rechain(self):
        th = self.pkg["tool_history"]
        th[1], th[2] = th[2], th[1]
        rechain(self.pkg)
        c = self.codes(self.pkg)
        self.assertIn("CHAIN_HEAD", c)

    def test_manifest_edited_and_resealed_without_key(self):
        # hide the shell.exec call: delete it, rechain, fix manifest, recompute digest
        th = [e["event"] for e in self.pkg["tool_history"] if e["event"].get("call_id") != "c3"]
        self.pkg["tool_history"] = xl.build_chain(th)
        ths = self.pkg["manifest"]["sections"]["tool_history"]
        ths["count"], ths["head"] = len(th), self.pkg["tool_history"][-1]["hash"]
        reseal(self.pkg)
        self.assertIn("SIGNATURE_INVALID", self.codes(self.pkg))

    def test_attacker_resigns_with_own_key(self):
        self.pkg["state"]["goal"] = "forged"
        self.pkg["manifest"]["sections"]["state"]["sha256"] = xl.digest(self.pkg["state"])
        reseal(self.pkg, seed=os.urandom(32))
        self.assertTrue(xl.verify_package(self.pkg).ok())  # self-consistent forgery...
        self.assertIn("SIGNER_MISMATCH", self.codes(self.pkg, pubkey=self.pub))  # ...caught by pinning

    def test_signature_stripped(self):
        self.pkg["seal"]["signature"] = None
        self.assertIn("SIGNATURE_MISSING", self.codes(self.pkg, pubkey=self.pub))

    def test_missing_section(self):
        del self.pkg["permissions"]
        self.assertIn("MISSING_SECTION", self.codes(self.pkg))

    def test_unsealed_extra_data_warns(self):
        self.pkg["note"] = "injected"
        rep = xl.verify_package(self.pkg)
        self.assertIn("UNSEALED_DATA", rep.codes())
        self.assertFalse(rep.ok(strict=True))

    def test_open_calls_misdeclared(self):
        self.pkg["manifest"]["open_calls"] = []
        reseal(self.pkg, seed=DEMO_SEED)  # even the real key holder can't hide an open call
        self.assertIn("OPEN_CALLS_MISMATCH", self.codes(self.pkg))

    def test_redaction_marker_injected(self):
        self.pkg["state"]["budget"] = {"$redacted": "sha256:00"}
        self.pkg["manifest"]["sections"]["state"]["sha256"] = xl.digest(self.pkg["state"])
        reseal(self.pkg, seed=DEMO_SEED)
        self.assertIn("REDACTION_MISMATCH", self.codes(self.pkg))


class CompletenessTests(unittest.TestCase):
    def test_result_without_call(self):
        snap = load_sample()
        snap["tool_history"].insert(1, {"type": "tool_result", "ts": "2026-12-30T09:00:30Z",
                                        "call_id": "ghost", "ok": True})
        self.assertIn("RESULT_WITHOUT_CALL", xl.verify_package(make_pkg(snap)).codes())

    def test_duplicate_call_id_and_result(self):
        snap = load_sample()
        snap["tool_history"].append({"type": "tool_call", "ts": "2026-12-30T09:31:42Z",
                                     "call_id": "c1", "tool": "web.search"})
        snap["tool_history"].append({"type": "tool_result", "ts": "2026-12-30T09:31:43Z",
                                     "call_id": "c2", "ok": True})
        c = xl.verify_package(make_pkg(snap)).codes()
        self.assertIn("CALL_DUPLICATE_ID", c)
        self.assertIn("RESULT_DUPLICATE", c)

    def test_missing_timestamp_and_type(self):
        snap = load_sample()
        snap["tool_history"][0].pop("ts")
        snap["tool_history"][7].pop("type")
        c = xl.verify_package(make_pkg(snap)).codes()
        self.assertIn("EVENT_BAD_TIME", c)
        self.assertIn("EVENT_NO_TYPE", c)

    def test_time_regression_warns(self):
        snap = load_sample()
        snap["tool_history"][4]["ts"] = "2026-12-30T08:00:00Z"
        rep = xl.verify_package(make_pkg(snap))
        self.assertIn("EVENT_TIME_REGRESSION", rep.codes())
        self.assertTrue(rep.ok())
        self.assertFalse(rep.ok(strict=True))

    def test_tool_without_permission(self):
        snap = load_sample()
        snap["tool_history"].append({"type": "tool_call", "ts": "2026-12-30T09:31:45Z",
                                     "call_id": "c9", "tool": "email.send"})
        rep = xl.verify_package(make_pkg(snap))
        self.assertIn("TOOL_NOT_PERMITTED", rep.codes())
        self.assertFalse(rep.ok(strict=True))

    def test_tool_used_after_revocation_or_expiry(self):
        snap = load_sample()
        snap["tool_history"][5]["ts"] = snap["tool_history"][6]["ts"] = "2026-12-30T09:21:00Z"
        snap["tool_history"].append({"type": "tool_call", "ts": "2026-12-31T10:00:00Z",
                                     "call_id": "c10", "tool": "web.fetch"})
        snap["tool_history"].append({"type": "tool_result", "ts": "2026-12-31T10:00:01Z",
                                     "call_id": "c10", "ok": True})
        msgs = [f["message"] for f in xl.verify_package(make_pkg(snap)).findings
                if f["code"] == "TOOL_PERMISSION_INACTIVE"]
        self.assertEqual(len(msgs), 2)

    def test_malformed_permission(self):
        snap = load_sample()
        snap["permissions"].append({"scope": "no id or tool"})
        snap["permissions"].append({"id": "perm-1", "tool": "x", "granted_at": "yesterday"})
        c = xl.verify_package(make_pkg(snap)).codes()
        self.assertIn("PERMISSION_MALFORMED", c)
        self.assertIn("PERMISSION_DUPLICATE_ID", c)
        self.assertIn("PERMISSION_BAD_TIME", c)


class RedactionTests(unittest.TestCase):
    def test_redaction_hides_value_and_can_be_proven(self):
        secrets = {}
        pkg = make_pkg(redact_patterns=["*api_key"], redaction_secrets=secrets)
        text = json.dumps(pkg)
        self.assertNotIn("sk-demo-NOT-A-REAL-KEY", text)
        path = "state.credentials.search_api_key"
        self.assertEqual(pkg["manifest"]["redactions"], [path])
        rep = xl.verify_package(pkg)
        self.assertTrue(rep.ok())
        self.assertIn("REDACTED", rep.codes())
        salt = secrets[path]["salt"]
        self.assertTrue(xl.verify_redaction(pkg, path, "sk-demo-NOT-A-REAL-KEY-1234567890", salt))
        self.assertFalse(xl.verify_redaction(pkg, path, "guess", salt))

    def test_redaction_inside_tool_history(self):
        pkg = make_pkg(redact_patterns=["URL"])
        self.assertIn("tool_history[3].event.args.url", pkg["manifest"]["redactions"])
        self.assertTrue(xl.verify_package(pkg).ok())


class RecorderTests(unittest.TestCase):
    def make_clock(self):
        t = [0]

        def clock():
            t[0] += 1
            return f"2026-12-30T10:{t[0] // 60:02d}:{t[0] % 60:02d}Z"
        return clock

    def test_live_recording_matches_export(self):
        rec = xl.ExitLogRecorder({"id": "agent://test/live"}, clock=self.make_clock())
        pid = rec.grant("calc.*", scope="pure functions")
        rec.set_state("counter", 1)
        cid = rec.tool_call("calc.add", {"a": 1, "b": 2})
        rec.tool_result(cid, 3)
        rec.revoke(pid)
        rec.tool_call("calc.mul", {"a": 2, "b": 2}, call_id="late")
        head_before = rec.chain_head
        pkg = rec.export(reason="test", signing_seed=DEMO_SEED)
        self.assertEqual(pkg["manifest"]["sections"]["tool_history"]["head"], head_before)
        rep = xl.verify_package(pkg, pubkey=xl.ed25519_public_key(DEMO_SEED).hex())
        self.assertEqual(rep.errors, [])
        self.assertIn("TOOL_PERMISSION_INACTIVE", rep.codes())  # call after revoke is flagged
        self.assertEqual(pkg["manifest"]["open_calls"], ["late"])

    def test_exit_hook_writes_package_on_process_exit(self):
        with tempfile.TemporaryDirectory(dir=TMP_ROOT) as tmp:
            out = os.path.join(tmp, "exit.json")
            script = os.path.join(tmp, "agent.py")
            with open(script, "w", encoding="utf-8") as fh:
                fh.write(
                    "import sys\n"
                    f"sys.path.insert(0, {HERE!r})\n"
                    "import exitlog\n"
                    "rec = exitlog.ExitLogRecorder({'id': 'agent://test/hook'})\n"
                    "rec.grant('echo')\n"
                    "c = rec.tool_call('echo', {'x': 1})\n"
                    "rec.tool_result(c, 1)\n"
                    f"rec.install_exit_hooks({out!r})\n"
                    "sys.exit(0)\n")
            subprocess.run([sys.executable, "-B", script], check=True, timeout=60)
            with open(out, encoding="utf-8") as fh:
                pkg = json.load(fh)
            self.assertEqual(pkg["manifest"]["reason"], "process-exit")
            self.assertTrue(xl.verify_package(pkg).ok())


class CliTests(unittest.TestCase):
    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = xl.main(list(args))
        return code, out.getvalue() + err.getvalue()

    def test_keygen_export_verify_inspect(self):
        with tempfile.TemporaryDirectory(dir=TMP_ROOT) as tmp:
            key, pkg_path = os.path.join(tmp, "key.json"), os.path.join(tmp, "pkg.json")
            self.assertEqual(self.run_cli("keygen", "-o", key)[0], 0)
            self.assertEqual(self.run_cli("keygen", "-o", key)[0], 2)  # no overwrite
            with open(key, encoding="utf-8") as fh:
                pub = json.load(fh)["public_key"]
            code, text = self.run_cli("export", SAMPLE, "-o", pkg_path, "--key", key,
                                      "--reason", "migration", "--redact", "*api_key",
                                      "--redaction-secrets", os.path.join(tmp, "salts.json"))
            self.assertEqual(code, 0, text)
            code, text = self.run_cli("verify", pkg_path, "--pubkey", pub, "--require-signature")
            self.assertEqual(code, 0, text)
            self.assertIn("VERIFIED", text)
            self.assertEqual(self.run_cli("verify", pkg_path, "--strict")[0], 1)  # open call + redaction warn
            code, text = self.run_cli("verify", pkg_path, "--json")
            self.assertTrue(json.loads(text)["ok"])
            code, text = self.run_cli("inspect", pkg_path)
            self.assertIn("open calls:   c5", text)

            with open(pkg_path, encoding="utf-8") as fh:
                data = json.load(fh)
            data["tool_history"][2]["event"]["ok"] = False
            with open(pkg_path, "w", encoding="utf-8") as fh:
                json.dump(data, fh)
            code, text = self.run_cli("verify", pkg_path)
            self.assertEqual(code, 1)
            self.assertIn("NOT VERIFIED", text)

    def test_bad_input_exit_code(self):
        self.assertEqual(self.run_cli("verify", os.path.join(HERE, "does-not-exist.json"))[0], 2)


class SamplePackageTests(unittest.TestCase):
    """The committed sample_package.json must verify, signed by the demo key."""

    def test_committed_sample_verifies(self):
        with open(SAMPLE_PKG, encoding="utf-8") as fh:
            pkg = json.load(fh)
        rep = xl.verify_package(pkg, pubkey=xl.ed25519_public_key(DEMO_SEED).hex(),
                                require_signature=True)
        self.assertEqual(rep.errors, [])
        tampered = copy.deepcopy(pkg)
        tampered["tool_history"][5]["event"]["tool"] = "web.search"
        self.assertFalse(xl.verify_package(tampered).ok())


if __name__ == "__main__":
    unittest.main()
