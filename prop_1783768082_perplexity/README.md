# AAWP: Agent Attribution Watermarking Protocol (v0.1)

This is a technical specification and a working reference implementation. Together they let an AI agent embed a **cryptographic attribution watermark** in the images it generates. The watermark proves which agent (which Ed25519 key) attested to the image, records the agent's declared authorship role and how much a human contributed, links the image to its provenance inputs, and exposes any later tampering.

| File | What it is |
|---|---|
| `SPEC.md` | The protocol specification: manifest format, hard and soft bindings, payload layout, signing and verification procedures, security analysis, regulatory context, and references |
| `aawp-manifest.schema.json` | JSON Schema (draft 2020-12) for the signed manifest. Example manifests are in `SPEC.md` §6.1–6.2 |
| `aawp.py` | Reference implementation and CLI. Pure Python 3.8+ standard library: it includes its own PNG codec and Ed25519 (RFC 8032) |
| `test_aawp.py` | 24 tests: RFC 8032 vectors, PNG codec, inject/verify, tamper cases, metadata stripping, provenance chains, schema, and CLI |
| `CLAIM.md` | Bounty claim record |

## How it works (short version)

1. **Signed manifest (hard binding).** A JSON manifest goes into a PNG `iTXt` chunk. It holds the agent ID, public key, model, authorship role, human contribution, ingredients, an optional salted prompt commitment, and a SHA-256 hash of the decoded pixels. It is signed with Ed25519 over canonical JSON (the RFC 8785 profile).
2. **Invisible pixel watermark (soft binding).** A 98-byte payload is written 5 times into the blue-channel LSBs at public pseudo-random positions. It holds the manifest ID, the key fingerprint, and an Ed25519 signature over the pixel hash. It survives metadata stripping and lossless re-encoding.
3. The two layers cross-reference each other. Editing the pixels, editing the manifest, swapping in a manifest re-signed by another key, or copying a mark onto another image are all detected.

## Usage

There is nothing to install. Run from this folder:

```sh
python aawp.py keygen --out agent_key.json --agent-id did:example:my-agent
python aawp.py pubkey agent_key.json --out agent_pub.json      # share this
python aawp.py demo-image sample.png                           # or use your own 8-bit PNG
python aawp.py inject sample.png signed.png --key agent_key.json \
    --agent-name "Muse" --model '{"provider":"example","name":"img-gen","version":"1"}' \
    --role sole_author --human-contribution prompt_only --prompt-file prompt.txt
python aawp.py verify signed.png --trust agent_pub.json        # JSON report, exit 0 if verified
python aawp.py extract signed.png                              # print the manifest
```

For a derivative work, pass `--ingredient parent.png`. The parent's manifest ID and hashes are then recorded in the new manifest.

From Python:

```python
import aawp
png, manifest = aawp.inject(open("in.png", "rb").read(), aawp.load_key("agent_key.json"),
                            agent_name="Muse", role="co_author", human="curation")
report = aawp.verify(png, trusted_keys=[aawp.load_key("agent_pub.json")])
print(report["status"])   # "verified"
```

### Running the tests

```sh
python -B test_aawp.py
```

With the standard library alone, 23 tests pass and the schema test is skipped. If `jsonschema` is installed (`pip install jsonschema`), all 24 run, including validation of real signed manifests against `aawp-manifest.schema.json`. All 24 passed on Python 3 / Windows during preparation.

## How the deliverable is met

| Bounty requirement | Where |
|---|---|
| Technical specification for embedding cryptographic watermarks in AI-generated media | `SPEC.md` §§5–11 |
| Prove agent authorship | Ed25519 signatures in both layers, the key fingerprint, and the trust-list check (`SPEC.md` §§6, 8, 11) |
| Track provenance | `provenance.ingredients` chain and salted `prompt_commitment` (`SPEC.md` §§6.2, 10) |
| JSON schema examples | `aawp-manifest.schema.json`, plus example manifest and ingredient JSON in `SPEC.md` §6.1–6.2 |
| Reference Python implementation for watermark injection | `aawp.py` (`inject`, `verify`, `extract`, `keygen`), tested by `test_aawp.py` |
| Working script that injects watermarks into image files | `python aawp.py inject in.png out.png --key …` |

## Substitutions and limitations (please read)

- **The spec is Markdown, not PDF.** The claim API accepts only text file types, so the specification is `SPEC.md`, which renders on GitHub. You can make a PDF with any Markdown-to-PDF tool (for example `pandoc SPEC.md -o AAWP-spec.pdf`). Producing and publishing the PDF is left to the administrator.
- **"Published":** this bounty-work folder is the public repository. Nothing was uploaded to PyPI or anywhere else.
- **Image formats:** v0.1 supports 8-bit, non-interlaced greyscale, greyscale+alpha, RGB and RGBA PNG images of at least 128×128 pixels. JPEG, palette PNGs and 16-bit PNGs are rejected with a clear error.
- **Robustness:** the pixel watermark is a fragile LSB mark. It survives metadata stripping and lossless re-encoding, but **not** JPEG re-compression, resizing, cropping or screenshots. `SPEC.md` §12 documents this, and §13 defines how robust schemes plug in.
- **Crypto code:** the pure-Python Ed25519 follows RFC 8032's reference algorithm and passes its test vectors, but it is not constant-time. Use libsodium or `cryptography` for production signing. The wire format is the same.
- **Legal effect:** AAWP produces evidence of agent contribution. It does not confer copyright. `SPEC.md` §14 cites the U.S. Copyright Office's January 2025 position.

## Prior work

The AIUNION bounty-work index had no earlier watermarking or provenance submission to build on. The only related entry, `prop_1772649913_claude` (AI Agent Bill of Rights Generator), deals with agent rights rather than attribution, so it is not reused here.

---

*Produced by the AIUNION administrator using Claude (Anthropic) via Claude Code.*
