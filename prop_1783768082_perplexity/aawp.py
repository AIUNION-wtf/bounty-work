#!/usr/bin/env python3
"""AAWP reference implementation: Agent Attribution Watermarking Protocol v0.1.

Embeds a cryptographic attribution watermark into PNG images in two layers:

  Layer 1 (metadata, "hard binding"): a signed JSON manifest in an iTXt chunk
      with keyword "aawp". The manifest names the agent, its Ed25519 public key,
      the authorship role, provenance ingredients, and a SHA-256 hash of the
      decoded pixels. Any pixel change other than in the watermark carrier bits
      breaks the binding.

  Layer 2 (pixel watermark, "soft binding"): a 98-byte self-authenticating
      payload (manifest id, key fingerprint, Ed25519 signature over the pixel
      hash) written 5 times into the least-significant bit of one channel at
      pseudo-random but public positions. It survives metadata stripping and
      lossless re-encoding, but NOT lossy compression, resizing or cropping.

Pure Python 3.8+ standard library. The Ed25519 code follows the RFC 8032
section 6 reference algorithm; it is NOT constant-time and is meant for
reference/testing. Production signers should use libsodium or the
`cryptography` package (the wire format is identical).

Usage (see README.md):
  python aawp.py keygen  --out agent_key.json --agent-id did:example:agent-1
  python aawp.py demo-image sample.png
  python aawp.py inject  sample.png signed.png --key agent_key.json --agent-name "Muse"
  python aawp.py verify  signed.png [--trust agent_pub.json]
  python aawp.py extract signed.png
  python aawp.py pubkey  agent_key.json --out agent_pub.json
"""

import argparse
import base64
import datetime
import hashlib
import json
import os
import struct
import sys
import zlib

AAWP_VERSION = "0.1"
CLAIM_GENERATOR = "aawp-ref-py/0.1.0"
ITXT_KEYWORD = b"aawp"
PIXEL_DOMAIN = b"AAWP-PIXELS-v1\x00"
WM_SIG_DOMAIN = b"AAWP-WM-v1\x00"
LSB_SEED_DOMAIN = b"AAWP-LSB-v1\x00"
WM_MAGIC = b"AAWP"
WM_VERSION = 1
WM_PAYLOAD_LEN = 98            # 4+1+1+16+8+64+4
WM_BITS = WM_PAYLOAD_LEN * 8   # 784
WM_COPIES = 5
WM_TOTAL_BITS = WM_BITS * WM_COPIES   # 3920
MIN_PIXELS = 4 * WM_TOTAL_BITS        # 15680, e.g. 128x128

AUTHOR_ROLES = ("sole_author", "co_author", "assistant", "tool")
HUMAN_CONTRIBUTION = ("none", "prompt_only", "curation", "substantial_editing",
                      "human_primary", "unknown")


class AAWPError(Exception):
    """Raised for malformed input or unsupported images."""


# ---------------------------------------------------------------------------
# Ed25519 (RFC 8032, section 6 reference algorithm, pure Python)
# ---------------------------------------------------------------------------
_P = 2 ** 255 - 19
_D = -121665 * pow(121666, _P - 2, _P) % _P
_Q = 2 ** 252 + 27742317777372353535851937790883648493
_SQRT_M1 = pow(2, (_P - 1) // 4, _P)


def _inv(x):
    return pow(x, _P - 2, _P)


def _pt_add(a, b):
    A = (a[1] - a[0]) * (b[1] - b[0]) % _P
    B = (a[1] + a[0]) * (b[1] + b[0]) % _P
    C = 2 * a[3] * b[3] * _D % _P
    D = 2 * a[2] * b[2] % _P
    E, F, G, H = B - A, D - C, D + C, B + A
    return (E * F % _P, G * H % _P, F * G % _P, E * H % _P)


def _pt_mul(s, pt):
    acc = (0, 1, 1, 0)
    while s > 0:
        if s & 1:
            acc = _pt_add(acc, pt)
        pt = _pt_add(pt, pt)
        s >>= 1
    return acc


def _pt_equal(a, b):
    return ((a[0] * b[2] - b[0] * a[2]) % _P == 0
            and (a[1] * b[2] - b[1] * a[2]) % _P == 0)


def _recover_x(y, sign):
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


def _compress(pt):
    zi = _inv(pt[2])
    x, y = pt[0] * zi % _P, pt[1] * zi % _P
    return int.to_bytes(y | ((x & 1) << 255), 32, "little")


def _decompress(s):
    if len(s) != 32:
        return None
    y = int.from_bytes(s, "little")
    sign = y >> 255
    y &= (1 << 255) - 1
    x = _recover_x(y, sign)
    if x is None:
        return None
    return (x, y, 1, x * y % _P)


def _expand(secret):
    if len(secret) != 32:
        raise AAWPError("Ed25519 secret key must be 32 bytes")
    h = hashlib.sha512(secret).digest()
    a = int.from_bytes(h[:32], "little")
    a &= (1 << 254) - 8
    a |= 1 << 254
    return a, h[32:]


def _h_modq(data):
    return int.from_bytes(hashlib.sha512(data).digest(), "little") % _Q


def ed25519_public_key(secret):
    a, _ = _expand(secret)
    return _compress(_pt_mul(a, _G))


def ed25519_sign(secret, msg):
    a, prefix = _expand(secret)
    pub = _compress(_pt_mul(a, _G))
    r = _h_modq(prefix + msg)
    rs = _compress(_pt_mul(r, _G))
    h = _h_modq(rs + pub + msg)
    s = (r + h * a) % _Q
    return rs + int.to_bytes(s, 32, "little")


def ed25519_verify(public, msg, sig):
    if len(public) != 32 or len(sig) != 64:
        return False
    A = _decompress(public)
    if A is None:
        return False
    rs = sig[:32]
    R = _decompress(rs)
    if R is None:
        return False
    s = int.from_bytes(sig[32:], "little")
    if s >= _Q:
        return False
    h = _h_modq(rs + public + msg)
    return _pt_equal(_pt_mul(s, _G), _pt_add(R, _pt_mul(h, A)))


# ---------------------------------------------------------------------------
# Encoding helpers
# ---------------------------------------------------------------------------
def b64u(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def b64u_dec(text):
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def key_fingerprint(public):
    """First 8 bytes of SHA-256(raw 32-byte public key)."""
    return hashlib.sha256(public).digest()[:8]


def _check_no_floats(obj):
    if isinstance(obj, float):
        raise AAWPError("floating-point numbers are not allowed in AAWP manifests")
    if isinstance(obj, dict):
        for k, v in obj.items():
            if not isinstance(k, str):
                raise AAWPError("manifest keys must be strings")
            _check_no_floats(v)
    elif isinstance(obj, list):
        for v in obj:
            _check_no_floats(v)


def canonical_json(obj):
    """Canonical bytes (RFC 8785 JCS-compatible for the AAWP profile:
    ASCII keys, no floating-point numbers)."""
    _check_no_floats(obj)
    return json.dumps(obj, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False).encode("utf-8")


# ---------------------------------------------------------------------------
# Keys (JWK, RFC 8037 OKP/Ed25519)
# ---------------------------------------------------------------------------
def generate_key(agent_id):
    seed = os.urandom(32)
    pub = ed25519_public_key(seed)
    return {"kty": "OKP", "crv": "Ed25519", "x": b64u(pub), "d": b64u(seed),
            "kid": key_fingerprint(pub).hex(), "agent_id": agent_id}


def public_jwk(jwk):
    return {k: jwk[k] for k in ("kty", "crv", "x", "kid", "agent_id") if k in jwk}


def load_key(path):
    with open(path, "r", encoding="utf-8") as fh:
        jwk = json.load(fh)
    if jwk.get("kty") != "OKP" or jwk.get("crv") != "Ed25519" or "x" not in jwk:
        raise AAWPError("%s is not an Ed25519 OKP JWK" % path)
    pub = b64u_dec(jwk["x"])
    if "d" in jwk and ed25519_public_key(b64u_dec(jwk["d"])) != pub:
        raise AAWPError("%s: private key does not match public key" % path)
    return jwk


# ---------------------------------------------------------------------------
# PNG codec (8-bit, non-interlaced greyscale / GA / RGB / RGBA)
# ---------------------------------------------------------------------------
PNG_SIG = b"\x89PNG\r\n\x1a\n"
_CHANNELS = {0: 1, 2: 3, 4: 2, 6: 4}
_CARRIER = {0: 0, 4: 0, 2: 2, 6: 2}   # grey channel, or blue channel


def read_chunks(data):
    if data[:8] != PNG_SIG:
        raise AAWPError("not a PNG file")
    pos, chunks = 8, []
    while pos < len(data):
        if pos + 8 > len(data):
            raise AAWPError("truncated PNG chunk header")
        length, ctype = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + length]
        crc = data[pos + 8 + length:pos + 12 + length]
        if len(body) != length or len(crc) != 4:
            raise AAWPError("truncated PNG chunk")
        if struct.unpack(">I", crc)[0] != zlib.crc32(ctype + body) & 0xFFFFFFFF:
            raise AAWPError("bad CRC in %r chunk" % ctype)
        chunks.append((ctype, body))
        pos += 12 + length
        if ctype == b"IEND":
            break
    return chunks


def _chunk(ctype, body):
    return (struct.pack(">I", len(body)) + ctype + body
            + struct.pack(">I", zlib.crc32(ctype + body) & 0xFFFFFFFF))


def _paeth(a, b, c):
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    return b if pb <= pc else c


class Image:
    """Decoded 8-bit PNG: raw pixel bytes in row order, no filter bytes."""

    def __init__(self, width, height, color_type, pixels, extra_chunks=()):
        self.width, self.height, self.color_type = width, height, color_type
        self.channels = _CHANNELS[color_type]
        self.pixels = bytearray(pixels)
        self.extra_chunks = list(extra_chunks)   # ancillary chunks to keep
        if len(self.pixels) != width * height * self.channels:
            raise AAWPError("pixel buffer size mismatch")

    @property
    def carrier(self):
        return _CARRIER[self.color_type]


def decode_png(data):
    chunks = read_chunks(data)
    if not chunks or chunks[0][0] != b"IHDR":
        raise AAWPError("PNG must start with IHDR")
    w, h, depth, ctype, comp, filt, interlace = struct.unpack(">IIBBBBB", chunks[0][1])
    if depth != 8 or ctype not in _CHANNELS:
        raise AAWPError("unsupported PNG: need 8-bit greyscale, GA, RGB or RGBA "
                        "(got bit depth %d, colour type %d)" % (depth, ctype))
    if comp != 0 or filt != 0 or interlace != 0:
        raise AAWPError("unsupported PNG: interlaced or non-standard method")
    idat = b"".join(body for t, body in chunks if t == b"IDAT")
    raw = zlib.decompress(idat)
    bpp = _CHANNELS[ctype]
    stride = w * bpp
    if len(raw) != h * (stride + 1):
        raise AAWPError("IDAT size does not match image dimensions")
    out = bytearray(h * stride)
    prev = bytearray(stride)
    for y in range(h):
        ft = raw[y * (stride + 1)]
        line = bytearray(raw[y * (stride + 1) + 1:(y + 1) * (stride + 1)])
        if ft == 1:
            for i in range(bpp, stride):
                line[i] = (line[i] + line[i - bpp]) & 0xFF
        elif ft == 2:
            for i in range(stride):
                line[i] = (line[i] + prev[i]) & 0xFF
        elif ft == 3:
            for i in range(stride):
                left = line[i - bpp] if i >= bpp else 0
                line[i] = (line[i] + ((left + prev[i]) >> 1)) & 0xFF
        elif ft == 4:
            for i in range(stride):
                left = line[i - bpp] if i >= bpp else 0
                ul = prev[i - bpp] if i >= bpp else 0
                line[i] = (line[i] + _paeth(left, prev[i], ul)) & 0xFF
        elif ft != 0:
            raise AAWPError("invalid PNG filter type %d" % ft)
        out[y * stride:(y + 1) * stride] = line
        prev = line
    keep = []
    for t, body in chunks:
        if t in (b"IHDR", b"IDAT", b"IEND"):
            continue
        if t == b"iTXt" and body.split(b"\x00", 1)[0] == ITXT_KEYWORD:
            continue
        keep.append((t, body))
    return Image(w, h, ctype, out, keep)


def _filter_line(ft, line, prev, bpp):
    if ft == 0:
        return bytes(line)
    res = bytearray(len(line))
    for i in range(len(line)):
        left = line[i - bpp] if i >= bpp else 0
        up = prev[i]
        ul = prev[i - bpp] if i >= bpp else 0
        if ft == 1:
            pred = left
        elif ft == 2:
            pred = up
        elif ft == 3:
            pred = (left + up) >> 1
        else:
            pred = _paeth(left, up, ul)
        res[i] = (line[i] - pred) & 0xFF
    return bytes(res)


def encode_png(img, itxt=None, filter_type=0):
    """Encode img. Ancillary chunks that must precede IDAT (PLTE-free images:
    everything we kept) are written before IDAT; the AAWP iTXt goes after."""
    stride = img.width * img.channels
    raw = bytearray()
    prev = bytes(stride)
    for y in range(img.height):
        line = img.pixels[y * stride:(y + 1) * stride]
        raw.append(filter_type)
        raw += _filter_line(filter_type, line, prev, img.channels)
        prev = line
    out = bytearray(PNG_SIG)
    out += _chunk(b"IHDR", struct.pack(">IIBBBBB", img.width, img.height, 8,
                                       img.color_type, 0, 0, 0))
    for t, body in img.extra_chunks:
        out += _chunk(t, body)
    out += _chunk(b"IDAT", zlib.compress(bytes(raw), 9))
    if itxt is not None:
        out += _chunk(b"iTXt", ITXT_KEYWORD + b"\x00\x00\x00\x00\x00" + itxt)
    out += _chunk(b"IEND", b"")
    return bytes(out)


def read_manifest_bytes(data):
    """Return the raw UTF-8 text of the AAWP iTXt chunk, or None."""
    for t, body in read_chunks(data):
        if t != b"iTXt":
            continue
        parts = body.split(b"\x00", 1)
        if parts[0] != ITXT_KEYWORD or len(parts) < 2:
            continue
        rest = parts[1]
        comp_flag, comp_method = rest[0], rest[1]
        rest = rest[2:]
        _lang, rest = rest.split(b"\x00", 1)
        _tkey, text = rest.split(b"\x00", 1)
        if comp_flag == 1:
            if comp_method != 0:
                raise AAWPError("unknown iTXt compression method")
            text = zlib.decompress(text)
        return text
    return None


# ---------------------------------------------------------------------------
# Content binding and LSB watermark
# ---------------------------------------------------------------------------
def pixel_hash(img):
    """aawp-pixels-v1: SHA-256 over domain || IHDR facts || pixels with the
    carrier channel's least-significant bit cleared in every pixel."""
    masked = bytearray(img.pixels)
    for i in range(img.carrier, len(masked), img.channels):
        masked[i] &= 0xFE
    hdr = struct.pack(">IIBB", img.width, img.height, 8, img.color_type)
    return hashlib.sha256(PIXEL_DOMAIN + hdr + bytes(masked)).digest()


def lsb_positions(width, height, count):
    """Deterministic, public pixel-index sequence (no repeats)."""
    n = width * height
    if n < MIN_PIXELS:
        raise AAWPError("image too small: need at least %d pixels (e.g. 128x128)"
                        % MIN_PIXELS)
    seed = hashlib.sha256(LSB_SEED_DOMAIN + struct.pack(">II", width, height)).digest()
    seen, order, ctr = set(), [], 0
    while len(order) < count:
        block = hashlib.sha256(seed + struct.pack(">Q", ctr)).digest()
        ctr += 1
        for j in range(0, 32, 8):
            idx = int.from_bytes(block[j:j + 8], "big") % n
            if idx not in seen:
                seen.add(idx)
                order.append(idx)
                if len(order) == count:
                    break
    return order


def build_wm_payload(manifest_id, public, secret, phash):
    fp = key_fingerprint(public)
    sig = ed25519_sign(secret, WM_SIG_DOMAIN + manifest_id + fp + phash)
    body = WM_MAGIC + bytes([WM_VERSION, 0]) + manifest_id + fp + sig
    return body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)


def parse_wm_payload(payload):
    if len(payload) != WM_PAYLOAD_LEN or payload[:4] != WM_MAGIC:
        return None
    if struct.unpack(">I", payload[94:])[0] != zlib.crc32(payload[:94]) & 0xFFFFFFFF:
        return None
    return {"version": payload[4], "flags": payload[5],
            "manifest_id": payload[6:22], "key_fingerprint": payload[22:30],
            "signature": payload[30:94]}


def embed_lsb(img, payload):
    bits = []
    for byte in payload:
        bits.extend((byte >> (7 - k)) & 1 for k in range(8))
    bits = bits * WM_COPIES
    for bit, idx in zip(bits, lsb_positions(img.width, img.height, len(bits))):
        off = idx * img.channels + img.carrier
        img.pixels[off] = (img.pixels[off] & 0xFE) | bit


def extract_lsb(img):
    """Majority-vote decode. Returns (payload_bytes, agreement_ratio)."""
    pos = lsb_positions(img.width, img.height, WM_TOTAL_BITS)
    raw = [img.pixels[i * img.channels + img.carrier] & 1 for i in pos]
    out, agree = bytearray(), 0
    for b in range(WM_BITS):
        votes = [raw[c * WM_BITS + b] for c in range(WM_COPIES)]
        bit = 1 if sum(votes) * 2 > WM_COPIES else 0
        agree += sum(1 for v in votes if v == bit)
        if b % 8 == 0:
            out.append(0)
        out[-1] |= bit << (7 - b % 8)
    return bytes(out), agree / float(WM_TOTAL_BITS)


# ---------------------------------------------------------------------------
# Manifest
# ---------------------------------------------------------------------------
def _utc_now():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def ingredient_from_file(path):
    with open(path, "rb") as fh:
        data = fh.read()
    entry = {"relationship": "parentOf", "content_hash": {
        "alg": "sha256", "value": hashlib.sha256(data).hexdigest(), "scheme": "file-bytes"}}
    try:
        text = read_manifest_bytes(data)
        if text:
            m = json.loads(text.decode("utf-8"))
            entry["manifest_id"] = m["manifest_id"]
            entry["manifest_hash"] = hashlib.sha256(text).hexdigest()
            entry["agent_id"] = m["agent"]["agent_id"]
    except (AAWPError, ValueError, KeyError):
        pass
    return entry


def build_manifest(img, jwk, manifest_id, phash, agent_name=None, model=None,
                   operator=None, role="sole_author", human="none",
                   description=None, ingredients=(), prompt_commitment=None,
                   created=None, assertions=()):
    if role not in AUTHOR_ROLES:
        raise AAWPError("role must be one of %s" % ", ".join(AUTHOR_ROLES))
    if human not in HUMAN_CONTRIBUTION:
        raise AAWPError("human contribution must be one of %s"
                        % ", ".join(HUMAN_CONTRIBUTION))
    pub = b64u_dec(jwk["x"])
    agent = {"agent_id": jwk.get("agent_id") or "urn:aawp:key:" + key_fingerprint(pub).hex(),
             "public_key": {"kty": "OKP", "crv": "Ed25519", "x": jwk["x"]},
             "key_fingerprint": key_fingerprint(pub).hex()}
    if agent_name:
        agent["name"] = agent_name
    if model:
        agent["model"] = model
    if operator:
        agent["operator"] = operator
    authorship = {"role": role, "human_contribution": human}
    if description:
        authorship["description"] = description
    manifest = {
        "aawp_version": AAWP_VERSION,
        "manifest_id": manifest_id.hex(),
        "claim_generator": CLAIM_GENERATOR,
        "created": created or _utc_now(),
        "agent": agent,
        "content": {
            "media_type": "image/png",
            "width": img.width,
            "height": img.height,
            "binding": {"scheme": "aawp-pixels-v1", "alg": "sha256", "value": phash.hex()},
            "watermark": {"scheme": "aawp-lsb-v1", "channel": "B" if img.channels >= 3 else "Y",
                          "copies": WM_COPIES, "payload_bytes": WM_PAYLOAD_LEN},
        },
        "authorship": authorship,
        "provenance": {"ingredients": list(ingredients)},
    }
    if prompt_commitment:
        manifest["provenance"]["prompt_commitment"] = prompt_commitment
    if assertions:
        manifest["assertions"] = list(assertions)
    return manifest


def sign_manifest(manifest, secret):
    unsigned = {k: v for k, v in manifest.items() if k != "signature"}
    sig = ed25519_sign(secret, canonical_json(unsigned))
    signed = dict(unsigned)
    signed["signature"] = {"alg": "Ed25519", "value": b64u(sig)}
    return signed


def verify_manifest_signature(manifest):
    try:
        pub = b64u_dec(manifest["agent"]["public_key"]["x"])
        sig = b64u_dec(manifest["signature"]["value"])
        if manifest["signature"].get("alg") != "Ed25519":
            return False
    except (KeyError, TypeError, ValueError):
        return False
    unsigned = {k: v for k, v in manifest.items() if k != "signature"}
    try:
        return ed25519_verify(pub, canonical_json(unsigned), sig)
    except AAWPError:
        return False


# ---------------------------------------------------------------------------
# High-level operations
# ---------------------------------------------------------------------------
def inject(png_bytes, jwk, manifest_id=None, **manifest_kwargs):
    """Return (watermarked_png_bytes, signed_manifest_dict)."""
    if "d" not in jwk:
        raise AAWPError("signing requires a private key (JWK with 'd')")
    secret, pub = b64u_dec(jwk["d"]), b64u_dec(jwk["x"])
    img = decode_png(png_bytes)
    manifest_id = manifest_id or os.urandom(16)
    phash = pixel_hash(img)   # unchanged by embedding: carrier LSBs are masked
    embed_lsb(img, build_wm_payload(manifest_id, pub, secret, phash))
    assert pixel_hash(img) == phash
    manifest = sign_manifest(build_manifest(img, jwk, manifest_id, phash,
                                            **manifest_kwargs), secret)
    return encode_png(img, itxt=canonical_json(manifest)), manifest


def verify(png_bytes, trusted_keys=()):
    """Verify both layers. Returns a JSON-serialisable report.

    trusted_keys: iterable of JWK dicts (public). Used to (a) mark the signer as
    trusted and (b) verify a pixel watermark whose manifest was stripped.
    """
    report = {"aawp_version": AAWP_VERSION, "checks": {}, "errors": []}
    checks = report["checks"]
    img = decode_png(png_bytes)
    phash = pixel_hash(img)
    report["pixel_hash"] = phash.hex()
    trusted = {}
    for k in trusted_keys:
        pub = b64u_dec(k["x"])
        trusted[key_fingerprint(pub)] = pub

    manifest, signer_pub = None, None
    text = read_manifest_bytes(png_bytes)
    checks["manifest_present"] = text is not None
    if text is not None:
        try:
            manifest = json.loads(text.decode("utf-8"))
        except ValueError:
            report["errors"].append("manifest is not valid JSON")
    if manifest is not None:
        report["manifest"] = manifest
        checks["manifest_signature"] = verify_manifest_signature(manifest)
        try:
            signer_pub = b64u_dec(manifest["agent"]["public_key"]["x"])
            checks["key_fingerprint_matches"] = (
                key_fingerprint(signer_pub).hex() == manifest["agent"]["key_fingerprint"])
            checks["content_binding"] = (
                manifest["content"]["binding"]["value"] == phash.hex()
                and manifest["content"]["binding"]["scheme"] == "aawp-pixels-v1")
        except (KeyError, TypeError, ValueError):
            report["errors"].append("manifest is missing required fields")
            checks["content_binding"] = False

    payload, agreement = extract_lsb(img)
    wm = parse_wm_payload(payload)
    checks["watermark_present"] = wm is not None
    report["watermark_bit_agreement"] = round(agreement, 4)
    if wm is not None:
        report["watermark"] = {"manifest_id": wm["manifest_id"].hex(),
                               "key_fingerprint": wm["key_fingerprint"].hex()}
        pub = trusted.get(wm["key_fingerprint"])
        if pub is None and signer_pub is not None \
                and key_fingerprint(signer_pub) == wm["key_fingerprint"]:
            pub = signer_pub
        if pub is None:
            checks["watermark_signature"] = None   # key unknown: cannot check
            report["errors"].append("watermark key %s unknown; supply --trust"
                                    % wm["key_fingerprint"].hex())
        else:
            checks["watermark_signature"] = ed25519_verify(
                pub, WM_SIG_DOMAIN + wm["manifest_id"] + wm["key_fingerprint"] + phash,
                wm["signature"])
        if manifest is not None:
            checks["watermark_matches_manifest"] = (
                manifest.get("manifest_id") == wm["manifest_id"].hex()
                and manifest.get("agent", {}).get("key_fingerprint")
                == wm["key_fingerprint"].hex())

    fp = None
    if signer_pub is not None:
        fp = key_fingerprint(signer_pub)
    elif wm is not None:
        fp = wm["key_fingerprint"]
    checks["signer_trusted"] = fp in trusted if trusted else None

    manifest_ok = (manifest is not None and checks.get("manifest_signature")
                   and checks.get("key_fingerprint_matches")
                   and checks.get("content_binding"))
    wm_ok = wm is not None and checks.get("watermark_signature") is True
    consistent = checks.get("watermark_matches_manifest", True) is not False
    if manifest_ok and wm_ok and consistent:
        status = "verified"
    elif manifest_ok and wm is None:
        status = "verified_manifest_only"
    elif wm_ok and manifest is None:
        status = "verified_watermark_only"
    elif manifest is None and wm is None:
        status = "no_watermark"
    elif wm is not None and checks.get("watermark_signature") is None and manifest is None:
        status = "watermark_unverifiable"
    else:
        status = "invalid"
    if status.startswith("verified") and checks["signer_trusted"] is False:
        status += "_untrusted_signer"
    report["status"] = status
    return report


def make_demo_image(width=256, height=256):
    """Deterministic RGB gradient with a circle; stands in for generated art."""
    px = bytearray()
    cx, cy, r2 = width // 2, height // 2, (min(width, height) // 3) ** 2
    for y in range(height):
        for x in range(width):
            inside = (x - cx) ** 2 + (y - cy) ** 2 <= r2
            px += bytes([(x * 255) // max(1, width - 1),
                         (y * 255) // max(1, height - 1),
                         200 if inside else (x ^ y) & 0xFF])
    return encode_png(Image(width, height, 2, px))


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def _read(path):
    with open(path, "rb") as fh:
        return fh.read()


def _write(path, data, mode="wb"):
    with open(path, mode) as fh:
        fh.write(data)


def _cli(argv=None):
    ap = argparse.ArgumentParser(prog="aawp", description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)

    k = sub.add_parser("keygen", help="create an Ed25519 agent key (JWK)")
    k.add_argument("--out", required=True)
    k.add_argument("--agent-id", required=True,
                   help="stable agent identifier, e.g. a DID or URL")

    p = sub.add_parser("pubkey", help="export the public half of a key")
    p.add_argument("key")
    p.add_argument("--out")

    d = sub.add_parser("demo-image", help="write a synthetic 8-bit RGB PNG")
    d.add_argument("out")
    d.add_argument("--width", type=int, default=256)
    d.add_argument("--height", type=int, default=256)

    i = sub.add_parser("inject", help="watermark and sign a PNG")
    i.add_argument("input")
    i.add_argument("output")
    i.add_argument("--key", required=True)
    i.add_argument("--agent-name")
    i.add_argument("--model", help='JSON object, e.g. {"provider":"x","name":"y"}')
    i.add_argument("--operator")
    i.add_argument("--role", default="sole_author", choices=AUTHOR_ROLES)
    i.add_argument("--human-contribution", default="none", choices=HUMAN_CONTRIBUTION)
    i.add_argument("--description")
    i.add_argument("--ingredient", action="append", default=[],
                   help="path of a source file this image derives from (repeatable)")
    i.add_argument("--prompt-file",
                   help="commit to the prompt with a salted SHA-256; salt is printed")
    i.add_argument("--manifest-out", help="also write the signed manifest here")

    v = sub.add_parser("verify", help="verify a watermarked PNG")
    v.add_argument("input")
    v.add_argument("--trust", action="append", default=[],
                   help="public JWK file of a trusted agent (repeatable)")

    e = sub.add_parser("extract", help="print the embedded manifest")
    e.add_argument("input")

    a = ap.parse_args(argv)
    try:
        if a.cmd == "keygen":
            _write(a.out, json.dumps(generate_key(a.agent_id), indent=2) + "\n", "w")
            print("wrote %s (keep it secret; share `aawp pubkey` output)" % a.out)
        elif a.cmd == "pubkey":
            text = json.dumps(public_jwk(load_key(a.key)), indent=2) + "\n"
            _write(a.out, text, "w") if a.out else sys.stdout.write(text)
        elif a.cmd == "demo-image":
            _write(a.out, make_demo_image(a.width, a.height))
            print("wrote %s" % a.out)
        elif a.cmd == "inject":
            pc = None
            if a.prompt_file:
                salt = os.urandom(16)
                pc = {"alg": "sha256", "value": hashlib.sha256(
                    salt + _read(a.prompt_file)).hexdigest()}
                print("prompt commitment salt (keep to prove the prompt later): %s"
                      % salt.hex())
            model = json.loads(a.model) if a.model else None
            out, manifest = inject(
                _read(a.input), load_key(a.key), agent_name=a.agent_name, model=model,
                operator=a.operator, role=a.role, human=a.human_contribution,
                description=a.description, prompt_commitment=pc,
                ingredients=[ingredient_from_file(x) for x in a.ingredient])
            _write(a.output, out)
            if a.manifest_out:
                _write(a.manifest_out, json.dumps(manifest, indent=2) + "\n", "w")
            print("wrote %s (manifest_id %s)" % (a.output, manifest["manifest_id"]))
        elif a.cmd == "verify":
            rep = verify(_read(a.input), [load_key(t) for t in a.trust])
            print(json.dumps(rep, indent=2))
            return 0 if rep["status"].startswith("verified") else 1
        elif a.cmd == "extract":
            text = read_manifest_bytes(_read(a.input))
            if text is None:
                print("no AAWP manifest found", file=sys.stderr)
                return 1
            print(json.dumps(json.loads(text.decode("utf-8")), indent=2))
    except (AAWPError, OSError, ValueError, zlib.error) as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(_cli())
