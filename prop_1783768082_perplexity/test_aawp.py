"""Tests for the AAWP reference implementation.  Run:  python -B test_aawp.py

Uses only the standard library. If the optional `jsonschema` package is
installed, signed manifests are also validated against
aawp-manifest.schema.json.
"""

import copy
import hashlib
import json
import os
import struct
import sys
import tempfile
import unittest
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import aawp  # noqa: E402

try:
    import jsonschema
except ImportError:  # optional
    jsonschema = None

# RFC 8032 section 7.1, TEST 1 and TEST 2
RFC8032_VECTORS = [
    ("9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60",
     "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a",
     "",
     "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e06522490155"
     "5fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b"),
    ("4ccd089b28ff96da9db6c346ec114e0f5b8a319f35aba624da8cf6ed4fb8a6fb",
     "3d4017c3e843895a92b70aa74d1b7ebc9c982ccf2ec4968cc0cd55f12af4660c",
     "72",
     "92a009a9f0d4cab8720e820b5f642540a2b27b5416503f8fb3762223ebdb69da"
     "085ac1e43e15996e458f3613d0f11d8c387b2eaeb4302aeeb00d291612bb0c00"),
]

FIXED_SEED = bytes(range(32))
KEY = {"kty": "OKP", "crv": "Ed25519", "d": aawp.b64u(FIXED_SEED),
       "x": aawp.b64u(aawp.ed25519_public_key(FIXED_SEED)),
       "agent_id": "did:example:muse-agent"}
OTHER_SEED = bytes(range(1, 33))
OTHER_KEY = {"kty": "OKP", "crv": "Ed25519", "d": aawp.b64u(OTHER_SEED),
             "x": aawp.b64u(aawp.ed25519_public_key(OTHER_SEED)),
             "agent_id": "did:example:impostor"}


def pub(jwk):
    return aawp.public_jwk(jwk)


def strip_aawp_chunk(png):
    """Remove the iTXt manifest the way a metadata-stripping service would."""
    img = aawp.decode_png(png)
    return aawp.encode_png(img)


class Ed25519Tests(unittest.TestCase):
    def test_rfc8032_vectors(self):
        for sk, pk, msg, sig in RFC8032_VECTORS:
            sk, pk, msg, sig = map(bytes.fromhex, (sk, pk, msg, sig))
            self.assertEqual(aawp.ed25519_public_key(sk), pk)
            self.assertEqual(aawp.ed25519_sign(sk, msg), sig)
            self.assertTrue(aawp.ed25519_verify(pk, msg, sig))
            self.assertFalse(aawp.ed25519_verify(pk, msg + b"x", sig))
            bad = bytearray(sig)
            bad[0] ^= 1
            self.assertFalse(aawp.ed25519_verify(pk, msg, bytes(bad)))

    def test_rejects_non_canonical_s(self):
        sk, pk, msg, sig = map(bytes.fromhex, RFC8032_VECTORS[0])
        s = int.from_bytes(sig[32:], "little") + aawp._Q
        forged = sig[:32] + s.to_bytes(32, "little")
        self.assertFalse(aawp.ed25519_verify(pk, msg, forged))


class CanonicalJsonTests(unittest.TestCase):
    def test_sorted_compact_utf8(self):
        self.assertEqual(aawp.canonical_json({"b": 1, "a": ["é", True, None]}),
                         '{"a":["é",true,null],"b":1}'.encode("utf-8"))

    def test_floats_rejected(self):
        with self.assertRaises(aawp.AAWPError):
            aawp.canonical_json({"x": 1.5})


class PngCodecTests(unittest.TestCase):
    def test_all_filters_round_trip(self):
        png = aawp.make_demo_image(130, 130)
        img = aawp.decode_png(png)
        for ft in range(5):
            again = aawp.decode_png(aawp.encode_png(img, filter_type=ft))
            self.assertEqual(again.pixels, img.pixels, "filter %d" % ft)

    def test_rejects_unsupported(self):
        img = aawp.decode_png(aawp.make_demo_image(128, 128))
        png = bytearray(aawp.encode_png(img))
        png[24] = 16  # IHDR bit depth -> 16; fix CRC
        body = bytes(png[12:29])
        png[29:33] = struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)
        with self.assertRaises(aawp.AAWPError):
            aawp.decode_png(bytes(png))

    def test_bad_crc_detected(self):
        png = bytearray(aawp.make_demo_image(128, 128))
        png[20] ^= 0xFF
        with self.assertRaises(aawp.AAWPError):
            aawp.decode_png(bytes(png))

    def test_too_small_image(self):
        with self.assertRaises(aawp.AAWPError):
            aawp.inject(aawp.make_demo_image(64, 64), KEY)


class InjectVerifyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.original = aawp.make_demo_image(200, 160)
        cls.signed, cls.manifest = aawp.inject(
            cls.original, KEY, manifest_id=bytes(16), agent_name="Muse",
            model={"provider": "example", "name": "image-model", "version": "1"},
            role="sole_author", human="prompt_only",
            created="2026-12-07T00:00:00Z")

    def test_verified_and_trusted(self):
        rep = aawp.verify(self.signed, [pub(KEY)])
        self.assertEqual(rep["status"], "verified", rep)
        self.assertTrue(all(v is True for v in rep["checks"].values()), rep["checks"])
        self.assertEqual(rep["watermark_bit_agreement"], 1.0)

    def test_untrusted_signer_flagged(self):
        rep = aawp.verify(self.signed, [pub(OTHER_KEY)])
        self.assertEqual(rep["status"], "verified_untrusted_signer")

    def test_no_trust_list_still_self_consistent(self):
        rep = aawp.verify(self.signed)
        self.assertEqual(rep["status"], "verified")
        self.assertIsNone(rep["checks"]["signer_trusted"])

    def test_visual_change_is_tiny(self):
        a = aawp.decode_png(self.original).pixels
        b = aawp.decode_png(self.signed).pixels
        diffs = [abs(x - y) for x, y in zip(a, b)]
        self.assertLessEqual(max(diffs), 1)
        changed = sum(1 for d in diffs if d)
        self.assertLess(changed, aawp.WM_TOTAL_BITS)

    def test_pixel_tamper_breaks_binding_and_watermark_sig(self):
        img = aawp.decode_png(self.signed)
        img.pixels[0] ^= 0x10            # red channel of first pixel
        tampered = aawp.encode_png(img, itxt=aawp.read_manifest_bytes(self.signed))
        rep = aawp.verify(tampered, [pub(KEY)])
        self.assertEqual(rep["status"], "invalid")
        self.assertFalse(rep["checks"]["content_binding"])
        self.assertFalse(rep["checks"]["watermark_signature"])

    def test_manifest_field_tamper_breaks_signature(self):
        m = copy.deepcopy(self.manifest)
        m["authorship"]["human_contribution"] = "human_primary"
        img = aawp.decode_png(self.signed)
        rep = aawp.verify(aawp.encode_png(img, itxt=aawp.canonical_json(m)))
        self.assertEqual(rep["status"], "invalid")
        self.assertFalse(rep["checks"]["manifest_signature"])

    def test_resigned_by_other_key_detected(self):
        # Attacker swaps in their own key and re-signs the manifest, but the
        # pixel watermark still names the original agent's key.
        m = copy.deepcopy(self.manifest)
        opk = aawp.b64u_dec(OTHER_KEY["x"])
        m["agent"]["public_key"]["x"] = OTHER_KEY["x"]
        m["agent"]["key_fingerprint"] = aawp.key_fingerprint(opk).hex()
        m = aawp.sign_manifest(m, OTHER_SEED)
        img = aawp.decode_png(self.signed)
        rep = aawp.verify(aawp.encode_png(img, itxt=aawp.canonical_json(m)), [pub(KEY)])
        self.assertTrue(rep["checks"]["manifest_signature"])
        self.assertFalse(rep["checks"]["watermark_matches_manifest"])
        self.assertEqual(rep["status"], "invalid")

    def test_metadata_stripped_watermark_survives(self):
        stripped = strip_aawp_chunk(self.signed)
        self.assertIsNone(aawp.read_manifest_bytes(stripped))
        rep = aawp.verify(stripped, [pub(KEY)])
        self.assertEqual(rep["status"], "verified_watermark_only")
        self.assertEqual(rep["watermark"]["manifest_id"], "00" * 16)
        rep2 = aawp.verify(stripped)
        self.assertEqual(rep2["status"], "watermark_unverifiable")

    def test_lossless_reencode_with_other_filter(self):
        img = aawp.decode_png(self.signed)
        again = aawp.encode_png(img, itxt=aawp.read_manifest_bytes(self.signed),
                                filter_type=4)
        self.assertNotEqual(again, self.signed)
        self.assertEqual(aawp.verify(again, [pub(KEY)])["status"], "verified")

    def test_watermark_tolerates_some_bit_noise(self):
        img = aawp.decode_png(strip_aawp_chunk(self.signed))
        pos = aawp.lsb_positions(img.width, img.height, aawp.WM_TOTAL_BITS)
        # flip one copy's bits entirely and a second copy's first 100 bits
        for k in list(range(aawp.WM_BITS)) + list(range(aawp.WM_BITS, aawp.WM_BITS + 100)):
            off = pos[k] * img.channels + img.carrier
            img.pixels[off] ^= 1
        rep = aawp.verify(aawp.encode_png(img), [pub(KEY)])
        self.assertEqual(rep["status"], "verified_watermark_only")
        self.assertLess(rep["watermark_bit_agreement"], 1.0)

    def test_unmarked_image(self):
        self.assertEqual(aawp.verify(self.original)["status"], "no_watermark")

    def test_reinject_replaces_manifest(self):
        png2, m2 = aawp.inject(self.signed, OTHER_KEY)
        chunks = [t for t, b in aawp.read_chunks(png2) if t == b"iTXt"]
        self.assertEqual(len(chunks), 1)
        self.assertEqual(aawp.verify(png2, [pub(OTHER_KEY)])["status"], "verified")

    def test_ingredient_chain(self):
        with tempfile.TemporaryDirectory() as tmp:
            parent = os.path.join(tmp, "parent.png")
            with open(parent, "wb") as fh:
                fh.write(self.signed)
            ing = aawp.ingredient_from_file(parent)
            self.assertEqual(ing["manifest_id"], self.manifest["manifest_id"])
            self.assertEqual(ing["content_hash"]["value"],
                             hashlib.sha256(self.signed).hexdigest())
            child, m = aawp.inject(self.signed, OTHER_KEY, ingredients=[ing],
                                   role="co_author", human="curation")
            self.assertEqual(m["provenance"]["ingredients"][0]["agent_id"],
                             "did:example:muse-agent")
            self.assertEqual(aawp.verify(child)["status"], "verified")

    def test_greyscale_and_rgba(self):
        for ctype, ch in ((0, 1), (4, 2), (6, 4)):
            img = aawp.Image(128, 128, ctype, bytes((i * 7) & 0xFF for i in range(128 * 128 * ch)))
            png, _ = aawp.inject(aawp.encode_png(img), KEY)
            self.assertEqual(aawp.verify(png)["status"], "verified", "ctype %d" % ctype)

    @unittest.skipIf(jsonschema is None, "jsonschema not installed")
    def test_manifest_matches_schema(self):
        with open(os.path.join(HERE, "aawp-manifest.schema.json"), encoding="utf-8") as fh:
            schema = json.load(fh)
        jsonschema.Draft202012Validator.check_schema(schema)
        v = jsonschema.Draft202012Validator(schema)
        v.validate(self.manifest)
        bad = copy.deepcopy(self.manifest)
        bad["authorship"]["role"] = "owner"
        self.assertFalse(v.is_valid(bad))
        bad = copy.deepcopy(self.manifest)
        del bad["signature"]
        self.assertFalse(v.is_valid(bad))


class CliTests(unittest.TestCase):
    def test_cli_end_to_end(self):
        with tempfile.TemporaryDirectory() as tmp:
            j = lambda n: os.path.join(tmp, n)
            with open(j("prompt.txt"), "w") as fh:
                fh.write("a red circle on a gradient")
            self.assertEqual(aawp._cli(["keygen", "--out", j("k.json"),
                                        "--agent-id", "did:example:cli"]), 0)
            self.assertEqual(aawp._cli(["pubkey", j("k.json"), "--out", j("p.json")]), 0)
            with open(j("p.json")) as fh:
                self.assertNotIn("d", json.load(fh))
            self.assertEqual(aawp._cli(["demo-image", j("in.png")]), 0)
            self.assertEqual(aawp._cli([
                "inject", j("in.png"), j("out.png"), "--key", j("k.json"),
                "--agent-name", "CLI agent", "--model", '{"provider":"x","name":"y"}',
                "--prompt-file", j("prompt.txt"), "--manifest-out", j("m.json")]), 0)
            self.assertEqual(aawp._cli(["verify", j("out.png"), "--trust", j("p.json")]), 0)
            self.assertEqual(aawp._cli(["extract", j("out.png")]), 0)
            self.assertEqual(aawp._cli(["verify", j("in.png")]), 1)
            self.assertEqual(aawp._cli(["verify", j("prompt.txt")]), 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
