# AAWP: Agent Attribution Watermarking Protocol

**Version 0.1 (draft), 2026-12-07**
**Reference implementation:** `aawp.py` · **Manifest schema:** `aawp-manifest.schema.json` · **Tests:** `test_aawp.py`

---

## 1. Abstract

AAWP lets an AI agent sign the images it generates so that anyone can later check **which agent made the file, under what declared authorship terms, from what inputs, and whether the pixels have been changed since**. Every protected image carries two linked layers:

1. **A signed manifest** (a hard binding) in a PNG `iTXt` chunk. It is a JSON document naming the agent and its Ed25519 public key, describing the authorship role and how much a human contributed, listing provenance ingredients, and committing to a SHA-256 hash of the decoded pixels.
2. **An invisible pixel watermark** (a soft binding). It is a 98-byte self-authenticating payload, written redundantly into the least-significant bits of one colour channel. It still identifies the manifest and the signing key after the metadata has been stripped.

Each layer refers to the other. Because of this, swapping in someone else's manifest, editing the pixels, or re-signing under a different key are all detectable.

## 2. Status and conventions

This is a draft for review and implementation feedback, not a ratified standard. **MUST**, **SHOULD** and **MAY** are normative. A conforming *signer* produces files as described in §§5–10. A conforming *verifier* implements §11. All byte strings are big-endian unless noted otherwise. `||` means concatenation. `hex()` produces lowercase hexadecimal. `b64u()` is base64url without padding.

## 3. Goals and non-goals

| Goals | Non-goals (v0.1) |
|---|---|
| Cryptographic proof that the holder of key *K* attested to this image | Proving that *K* belongs to a particular legal person or model (that requires a key registry; see §13) |
| Tamper evidence for pixels and for attribution claims | Robustness against lossy re-compression, resizing, cropping or screenshots (see §12) |
| Attribution survives metadata stripping and lossless re-encoding | Secrecy: AAWP marks are deliberately public and detectable |
| Provenance chains across agents (derivative works) | Deciding legal authorship or copyright ownership (see §14) |
| Zero-dependency verification (Python standard library) | Formats other than 8-bit non-palette PNG (extension points are in §13) |

## 4. Terminology

- **Agent**: a software system that produces media and controls an Ed25519 private key.
- **Manifest**: the signed JSON document in §6.
- **Hard binding**: the C2PA specification defines this as "One or more cryptographic hashes that uniquely identifies either the entire asset or a portion thereof" [C2PA]. In AAWP this is `aawp-pixels-v1` (§7).
- **Soft binding**: C2PA defines this as "A content identifier that is either (a) not statistically unique, such as a fingerprint, or (b) embedded as an invisible watermark in the identified digital content" [C2PA]. In AAWP this is `aawp-lsb-v1` (§8).
- **Carrier channel**: the channel whose least-significant bit (LSB) holds the watermark. It is blue (index 2) for colour types 2 (RGB) and 6 (RGBA), and grey (index 0) for colour types 0 (greyscale) and 4 (greyscale + alpha).

## 5. Cryptographic primitives and keys

| Purpose | Primitive |
|---|---|
| Signatures | **Ed25519** [RFC 8032]: 32-byte public keys, 64-byte signatures |
| Hashing | SHA-256 |
| Key encoding | JWK, `{"kty":"OKP","crv":"Ed25519","x":…}` (private keys add `"d"`) [RFC 8037] |
| Signed-JSON encoding | Canonical JSON: the JCS profile [RFC 8785] (see below) |
| Key fingerprint | `fp = SHA-256(raw_public_key)[0:8]` (8 bytes, written as 16 hex characters) |

**Canonical JSON profile.** The signed bytes are UTF-8 JSON with object members sorted by key, no insignificant whitespace, and non-ASCII characters written literally. AAWP manifests **MUST NOT** contain floating-point numbers, and all member names are ASCII. Under those two restrictions, sorting by code point (as Python's `json.dumps(sort_keys=True, separators=(",",":"), ensure_ascii=False)` does) gives the same bytes as RFC 8785's UTF-16 ordering. Implementations in other languages **MAY** use any RFC 8785 library.

**Key management.** An agent **SHOULD** keep one long-lived signing key per agent identity. The private key **MUST NOT** appear in any manifest. The reference CLI stores keys as JWK files (`aawp.py keygen`) and exports the public half with `aawp.py pubkey`.

## 6. Manifest

The normative structure is `aawp-manifest.schema.json` (JSON Schema draft 2020-12 [JSON-Schema]). Required top-level members:

| Member | Meaning |
|---|---|
| `aawp_version` | `"0.1"` |
| `manifest_id` | 16 random bytes, hex. Also embedded in the pixel watermark |
| `claim_generator` | Software that produced the manifest, e.g. `aawp-ref-py/0.1.0` |
| `created` | UTC timestamp `YYYY-MM-DDThh:mm:ssZ`. It is self-asserted (see §12) |
| `agent` | `agent_id` (a DID, URL or `urn:aawp:key:<fp>`), `public_key` (JWK, public part only), `key_fingerprint`. Optional: `name`, `model` {`provider`,`name`,`version`}, `operator` |
| `content` | `media_type`, `width`, `height`, `binding` {`scheme`:`aawp-pixels-v1`,`alg`:`sha256`,`value`}, `watermark` {`scheme`:`aawp-lsb-v1`,`channel`,`copies`:5,`payload_bytes`:98} |
| `authorship` | `role` ∈ {`sole_author`, `co_author`, `assistant`, `tool`}. `human_contribution` ∈ {`none`, `prompt_only`, `curation`, `substantial_editing`, `human_primary`, `unknown`}. Optional free-text `description` |
| `provenance` | `ingredients` (array, possibly empty; see §10). Optional `prompt_commitment` |
| `assertions` | Optional array of `{label, data}` extension records |
| `signature` | `{"alg":"Ed25519","value": b64u(sig)}` |

**Signature.** `sig = Ed25519.Sign(sk, canonical_json(manifest without the "signature" member))`.

The `authorship` block is a *declaration*, signed by the agent. It records what the agent (or its operator) claims about how the work was made, including how much a human contributed. The protocol makes the claim attributable and tamper-evident. It does not make the claim true.

### 6.1 Example (produced by the reference implementation)

```json
{
  "aawp_version": "0.1",
  "agent": {
    "agent_id": "did:example:cli",
    "key_fingerprint": "f9475382b9288c5e",
    "model": { "name": "y", "provider": "x" },
    "name": "CLI agent",
    "public_key": { "crv": "Ed25519", "kty": "OKP",
                    "x": "JF5_9byZTKxr1i2qieXCEnk3JhyM9T4cqKt_fbhn074" }
  },
  "authorship": { "human_contribution": "none", "role": "sole_author" },
  "claim_generator": "aawp-ref-py/0.1.0",
  "content": {
    "binding": { "alg": "sha256", "scheme": "aawp-pixels-v1",
                 "value": "3074fe26d22ff54f45f383401186a23404126a2e4ceadeb2f1603fe51d9c9c5e" },
    "height": 256,
    "media_type": "image/png",
    "watermark": { "channel": "B", "copies": 5, "payload_bytes": 98, "scheme": "aawp-lsb-v1" },
    "width": 256
  },
  "created": "2026-12-07T05:04:37Z",
  "manifest_id": "6f11b170466a1a88fc78d891188e25fe",
  "provenance": {
    "ingredients": [],
    "prompt_commitment": { "alg": "sha256",
      "value": "3c9f1c529a54031efa6890f658484c3b0229cd274170615e7fbedc3575c9ea87" }
  },
  "signature": { "alg": "Ed25519",
    "value": "I_qJAHB4hw9nE52koNYIigxiIVJPx_mU2b3j_XX5emgTBUFiWEyFFkq76HCtMEIfDFJ369qgOMuri8r22f6nBg" }
}
```

### 6.2 Example ingredient (a derivative work by a second agent)

```json
{
  "relationship": "parentOf",
  "content_hash": { "alg": "sha256", "scheme": "file-bytes",
                    "value": "<sha256 of the parent file>" },
  "manifest_id": "6f11b170466a1a88fc78d891188e25fe",
  "manifest_hash": "<sha256 of the parent's manifest bytes>",
  "agent_id": "did:example:cli"
}
```

## 7. Hard binding: `aawp-pixels-v1`

Compute it over the **decoded** image, not the file bytes, so the result does not depend on PNG filter choice, compression level or chunk order:

```
masked  = raw pixel bytes in row-major order, no filter bytes,
          with the carrier channel's LSB set to 0 in EVERY pixel
preimage = "AAWP-PIXELS-v1\x00" || u32(width) || u32(height) || u8(8) || u8(colour_type) || masked
binding  = SHA-256(preimage)
```

Masking the carrier LSB makes the binding independent of the watermark. The signer can therefore compute the hash, embed the watermark, and still have the hash match (the reference implementation asserts this). The cost is that the carrier LSBs themselves are unprotected; §12 discusses this.

## 8. Soft binding: `aawp-lsb-v1`

### 8.1 Payload (98 bytes)

| Offset | Size | Field |
|---|---|---|
| 0 | 4 | Magic `"AAWP"` |
| 4 | 1 | Version = `0x01` |
| 5 | 1 | Flags = `0x00` (reserved) |
| 6 | 16 | `manifest_id` |
| 22 | 8 | Key fingerprint `fp` |
| 30 | 64 | `wm_sig = Ed25519.Sign(sk, "AAWP-WM-v1\x00" ‖ manifest_id ‖ fp ‖ binding)` |
| 94 | 4 | CRC-32 (zlib polynomial) of bytes 0–93 |

The watermark signature covers the pixel binding. A watermark copied onto a different image will therefore fail verification, even when no manifest is present.

### 8.2 Positions

```
N     = width * height            (MUST be >= 15680, e.g. 128x128)
seed  = SHA-256("AAWP-LSB-v1\x00" || u32(width) || u32(height))
for ctr = 0, 1, 2, ...:
    block = SHA-256(seed || u64(ctr))
    for each 8-byte big-endian integer v in block:
        idx = v mod N ; append idx unless already chosen
until 3920 indices are chosen
```

Positions are public on purpose: anyone can verify without a secret. The modulo bias is below N/2^64 and can be ignored.

### 8.3 Embedding and extraction

The payload is serialised as 784 bits, most significant bit first, and repeated **5 times** (3920 bits). Bit *k* of the sequence goes into the carrier-channel LSB of pixel `positions[k]`. To extract, read the 3920 LSBs and take a majority vote across the 5 copies for each of the 784 bits. Then check the magic and the CRC. The tests show recovery after one full copy is inverted and part of a second copy is corrupted. Each pixel value changes by at most ±1, and at most 3920 values change.

## 9. PNG container

The manifest is stored as an `iTXt` chunk (international textual data, UTF-8 [PNG-3]) with keyword `aawp`, compression flag 0 (or 1 with zlib), an empty language tag, an empty translated keyword, and the canonical JSON manifest as text. Signers **MUST** remove any existing `aawp` `iTXt` chunk before adding a new one (re-signing replaces it, and the old manifest **SHOULD** be listed as an ingredient). Other ancillary chunks **SHOULD** be kept.

Supported input in v0.1: bit depth 8, colour types 0/2/4/6, non-interlaced. Palette images are rejected because changing the LSB of a palette index changes the colour unpredictably.

## 10. Signing procedure

1. Decode the PNG and reject unsupported formats.
2. `manifest_id ← 16 random bytes`; `binding ← aawp-pixels-v1(image)`.
3. Build the payload (§8.1) and embed it (§8.3).
4. Build the manifest (§6) with `content.binding.value = hex(binding)`, and add ingredients for each source asset. If the source carries an AAWP manifest, include its `manifest_id`, `manifest_hash` (SHA-256 of its iTXt text) and `agent_id`.
5. Optionally add `prompt_commitment = SHA-256(salt16 ‖ prompt_bytes)`. The salt is kept by the agent so it can reveal the prompt later without publishing it now. The salt also prevents dictionary attacks on short prompts.
6. Sign (§6), re-encode the PNG, and append the `iTXt` chunk.

## 11. Verification procedure

Given a PNG and an optional set of trusted public keys *T*:

1. Decode the image and compute `binding`.
2. **Manifest layer** (if an `aawp` iTXt chunk is present): parse it and check (a) `manifest_signature`: the Ed25519 signature is valid under `agent.public_key`; (b) `key_fingerprint_matches`; (c) `content_binding`: the binding equals `content.binding.value`.
3. **Watermark layer:** extract the payload (§8.3). If the magic and CRC are valid, look up the public key by `fp`, first in *T* and then in the manifest. Check `watermark_signature` over the recomputed binding. If a manifest is present, also check `watermark_matches_manifest`: `manifest_id` and `fp` must match.
4. `signer_trusted`: the signer's fingerprint is in *T*. The value is null if *T* is empty.

| Status | Meaning |
|---|---|
| `verified` | Both layers are valid and consistent |
| `verified_manifest_only` | The manifest is valid; no watermark was found |
| `verified_watermark_only` | The metadata was stripped; the watermark is valid under a key from *T* |
| `watermark_unverifiable` | A watermark was found, but its key is unknown (supply it via `--trust`) |
| `no_watermark` | Neither layer is present |
| `invalid` | A check failed: pixels edited, manifest altered, or manifest and watermark disagree |
| `…_untrusted_signer` | Suffix added when *T* was given and the signer is not in it |

The reference CLI (`aawp.py verify`) prints this report as JSON and exits with 0 for any `verified*` status, 1 otherwise, and 2 on input errors.

## 12. Security considerations

| Threat | Outcome under AAWP v0.1 |
|---|---|
| Edit any pixel outside the carrier LSBs | Detected: the binding and the watermark signature both fail (tested) |
| Edit a manifest field (e.g. `human_contribution`) | Detected: the manifest signature fails (tested) |
| Replace the manifest with one re-signed under the attacker's key | Detected: the watermark still names the original key and `manifest_id` (tested) |
| Strip the metadata | Attribution survives through the watermark (tested) |
| Lossless re-encode (different filter or compression) | Still verifies (tested) |
| **Lossy re-compression, resizing, cropping, rotation, screenshots** | **The watermark is destroyed** and the manifest is usually stripped. AAWP v0.1 is fragile against these on purpose. Robust (spread-spectrum or learned) watermarks are an extension point (§13) |
| **Flipping carrier LSBs** | Undetectable by the binding (they are masked). It can erase the watermark, but it cannot change any visible content beyond ±1 in one channel |
| Removal attack (stripping both layers) | Always possible. AAWP proves presence and never proves absence. An unmarked image is not evidence of human authorship |
| Copying a mark onto a different image | Detected: the watermark signature covers the pixel binding |
| Stolen agent key | An attacker can sign as the agent. Mitigations: hardware-backed keys, key registries with revocation (§13) |
| Backdating | `created` is self-asserted. Add a trusted timestamp (§13) where time matters |
| Pure-Python Ed25519 timing side channels | The reference code is not constant-time. Production signers **SHOULD** use libsodium or the `cryptography` package (the wire format is identical) |

**Privacy.** Manifests are public and may reveal the agent, model and operator. Leave out `operator` when it is not needed. Use `prompt_commitment` rather than plain prompts.

## 13. Extension points (non-normative)

- **Key registry and revocation:** publish `{agent_id, public JWK, valid_from, revoked_at}` records, for example in a signed JSON file at the `agent_id` URL or in a DID document, so verifiers can fill *T* automatically.
- **Trusted timestamps:** add an assertion with a timestamp-authority token over `manifest_hash`.
- **Robust watermark schemes:** register new `content.watermark.scheme` values (for example a DCT-domain mark for JPEG) that carry the same 98-byte payload.
- **Other media:** audio (LSB or spread spectrum on PCM samples) and text (signed sidecar manifests). These need new binding schemes.
- **C2PA interoperability:** AAWP's model follows C2PA's (C2PA calls the signed bundle of assertions a *claim* [C2PA]). An AAWP manifest can be carried inside a C2PA manifest as a custom assertion (for example with the label `wtf.aiunion.aawp`). AAWP's watermark then acts as a C2PA soft binding that points back to it.

## 14. Regulatory and legal context (informative)

- **EU AI Act, Article 50(2):** providers of AI systems that generate synthetic audio, image, video or text "shall ensure that the outputs of the AI system … are marked in a machine-readable format and detectable as artificially generated or manipulated" [EU-AI-Act-50]. An AAWP mark is a machine-readable marking of that kind. Whether a given deployment satisfies the Article is a legal question this spec does not answer.
- **US copyright:** the U.S. Copyright Office's January 29, 2025 report on copyrightability concludes "that the outputs of generative AI can be protected by copyright only where a human author has determined sufficient expressive elements", which can include human arrangements or modifications "but not the mere provision of prompts" [USCO-1060]. AAWP does not change that position. What it provides is **verifiable evidence of who contributed what**: a signed, tamper-evident record of the agent's role and the declared human contribution. This record can support disclosure duties, licensing and attribution norms, and future policy debates about non-human creative contribution. It makes no claim to legal authorship.

## 15. References (each one opened and checked on 2026-12-07)

- [RFC 8032] Josefsson & Liusvaara, *Edwards-Curve Digital Signature Algorithm (EdDSA)*, IETF, January 2017. https://www.rfc-editor.org/rfc/rfc8032. The section 7.1 TEST 1 and TEST 2 vectors are reproduced exactly by `test_aawp.py`.
- [RFC 8037] Liusvaara, *CFRG Elliptic Curve Diffie-Hellman (ECDH) and Signatures in JSON Object Signing and Encryption (JOSE)*, IETF, January 2017. https://www.rfc-editor.org/rfc/rfc8037
- [RFC 8785] Rundgren, Jordan & Erdtman, *JSON Canonicalization Scheme (JCS)*, IETF, June 2020. https://www.rfc-editor.org/rfc/rfc8785
- [PNG-3] W3C, *Portable Network Graphics (PNG) Specification (Third Edition)*, W3C Recommendation, 24 June 2025. https://www.w3.org/TR/png-3/ (§11.3.3.4 iTXt; filter types §9).
- [C2PA] Coalition for Content Provenance and Authenticity, *C2PA Technical Specification 2.1*. https://spec.c2pa.org/specifications/specifications/2.1/specs/C2PA_Specification.html (glossary: hard binding, soft binding, claim).
- [JSON-Schema] *JSON Schema Draft 2020-12*. https://json-schema.org/draft/2020-12 (meta-schema `https://json-schema.org/draft/2020-12/schema`).
- [EU-AI-Act-50] Regulation (EU) 2024/1689, Article 50, as reproduced at https://artificialintelligenceact.eu/article/50/. That is a third-party mirror; the official text is at https://eur-lex.europa.eu/eli/reg/2024/1689/oj, which returned an empty response to our automated fetch.
- [USCO-1060] U.S. Copyright Office, *NewsNet Issue 1060: Copyright Office Releases Part 2 of Artificial Intelligence Report*, January 29, 2025. https://www.copyright.gov/newsnet/2025/1060.html. See also https://www.copyright.gov/ai/
