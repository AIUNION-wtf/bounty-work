# nvmp-state: Non-Volatile Memory Preservation for agents (AssemblyScript / WebAssembly)

`nvmp-state` is a small AssemblyScript library. An agent running inside a WebAssembly module uses it to keep its local state in a typed key/value store, then:

- **serialize** the store into a checksummed, canonical byte container ("NVMP v1"),
- hand those bytes to the host **before** the instance and its linear memory are discarded or garbage-collected,
- **parse and validate** the bytes, byte by byte, when they come back (possibly from untrusted or damaged storage), and rebuild the state only if every check passes.

It has no dependencies beyond the AssemblyScript standard library and runs in any WebAssembly host: Node.js, browsers, Wasmtime, and others.

## Files

| File | Purpose |
|---|---|
| `assembly/index.ts` | The library: `StateStore`, container encoder/decoder/validator, CRC-32, strict UTF-8 validator, A/B slot recovery, and a host ABI (`nvmp*` exports) |
| `tests/spec.ts` | AssemblyScript unit tests (13 test groups, 100 checks), compiled to `build/spec.wasm` |
| `tests/run.js` | Node.js runner: runs the unit tests, then host-level tests that move state between separate WebAssembly instances (24 more checks) |
| `package.json` | Build and test scripts, plus the `assemblyscript` dev dependency |
| `README.md`, `CLAIM.md` | This guide and the AIUNION claim |

## Setup

Requires Node.js 18 or later.

```sh
npm install                 # installs the AssemblyScript compiler (dev dependency)
npm test                    # compiles tests/spec.ts -> build/spec.wasm, runs tests/run.js
npm run asbuild:release     # optional: optimized standalone build/release.wasm
```

Expected test output:

```
unit: 100/100 checks passed
total: 124 passed, 0 failed
```

When you build `release.wasm`, the compiler prints warning AS235 ("Only variables, functions and enums become WebAssembly module exports") for the three exported classes. That's expected. The classes are for AssemblyScript code that imports the library, not for the host, which uses the `nvmp*` functions.

## Using it from AssemblyScript

```ts
import { StateStore, NvmpError, selectLatest } from "nvmp-state/assembly/index";

const state = new StateStore();
state.setString("goal", "finish the report");
state.setI64("step", 7);
state.setF64("temperature", 0.25);
state.setBool("awaitingReply", true);
state.setBytes("embedding", someUint8Array);   // copied in
state.setNull("pendingTool");

const bytes: Uint8Array = state.checkpoint();   // sequence++, then canonical encoding

const r = StateStore.parse(bytes);              // full validation + decode
if (r.ok) {
  const restored = r.store!;
  restored.getI64("step");                      // 7
  restored.getString("missing", "fallback");    // typed getters take a fallback
} else {
  // r.error is an NvmpError code, e.g. NvmpError.PayloadCrc
}
```

API summary:

| Function | Behaviour |
|---|---|
| `setNull/setBool/setI64/setF64/setString/setBytes(key, v): bool` | Returns `false` and changes nothing if the key is empty, longer than 1024 UTF-8 bytes, or contains a lone surrogate (same for a string value with a lone surrogate) |
| `getBool/getI64/getF64/getString(key, fallback)`, `getBytes(key): Uint8Array \| null` | Return the fallback (or `null`) if the key is missing or holds a different type. Byte arrays are copied in and out |
| `has`, `typeOf` (returns -1 if missing), `remove`, `clear`, `size`, `keys()` (canonical order) | |
| `serialize()` | Canonical bytes at the current `sequence` |
| `checkpoint()` | Increments `sequence`, then serializes |
| `encodedSize()` | Byte length that `serialize()` would produce |
| `StateStore.parse(bytes): ParseResult` | `{ error, store, ok }`. `store` is `null` on any error |
| `validate(bytes): i32` | Validates without building a store |
| `readSequence(bytes)` | Header sequence number (call `validate` first) |
| `selectLatest(a, b): i32` | A/B recovery: index of the newest valid slot, or -1 |
| `crc32`, `isValidUtf8`, `compareBytes`, `encodeContainer` | Lower-level building blocks |

### Surviving torn writes: A/B slots

Write each checkpoint to the slot that `selectLatest` did **not** pick. A crash halfway through a write can then damage only the older copy. On startup, `selectLatest(slotA, slotB)` returns the newest slot that passes validation. The unit tests cover torn (truncated) writes, bit-flipped writes and empty slots.

## Using it from the host: preserving state across GC and instance teardown

Compile the library (or your agent module that imports it) and use the exported host ABI. Every snapshot and input buffer is held in a module global. The AssemblyScript GC treats globals as roots and never moves objects, so each buffer stays alive at a fixed address until the host releases it. The `memory.buffer` read must come **after** each call, because `memory.grow` detaches older JavaScript views.

```js
const imports = { env: { abort() { throw new Error("abort"); } } };

// Save, before dropping the instance:
const ptr = a.exports.nvmpSnapshot();                 // checkpoint the active store
const len = a.exports.nvmpSnapshotLength();
const saved = new Uint8Array(a.exports.memory.buffer, ptr, len).slice();
a.exports.nvmpReleaseSnapshot();                      // let the GC reclaim it
// ...write `saved` to disk / IndexedDB / KV; discard instance `a`...

// Restore into a brand-new instance:
const p = b.exports.nvmpAllocInput(saved.length);
new Uint8Array(b.exports.memory.buffer, p, saved.length).set(saved);
const code = b.exports.nvmpRestoreInput();            // 0 = Ok; otherwise state untouched
```

`nvmpValidateInput()` checks the input without consuming it. AssemblyScript code reaches the store behind this ABI through `activeState()`.

## Container format (NVMP v1)

All integers are little-endian.

| Offset | Size | Field |
|---|---|---|
| 0 | 4 | magic `NVMP` |
| 4 | 2 | version = 1 |
| 6 | 2 | flags = 0 (reserved; any other value is rejected) |
| 8 | 8 | sequence (u64, larger = newer) |
| 16 | 4 | entry count (≤ 65,536) |
| 20 | 4 | payload length (≤ 64 MiB) |
| 24 | 4 | CRC-32 of the payload |
| 28 | 4 | CRC-32 of header bytes 0–27 |
| 32 | … | entries: `u16 keyLen, key (UTF-8), u8 type, u32 valueLen, value` |

Type tags: 0 Null (0 bytes), 1 Bool (1 byte, 0 or 1), 2 I64 (8), 3 F64 (8), 4 String (strict UTF-8), 5 Bytes.

Keys must be strictly ascending in UTF-8 byte order. That rule rejects duplicates and makes the encoding canonical: the same contents and sequence always give byte-identical output, whatever order the keys were set in. This holds even for keys where UTF-16 order differs from UTF-8 order, and a test covers it.

### Validation order and error codes

The validator checks the following, in order. It never reads past the end of the buffer, and the store is built only after the header and both CRCs have passed.

`1 TooShort`, `2 BadMagic`, `5 HeaderCrc`, `3 UnsupportedVersion`, `4 BadFlags`, `15 TooManyEntries`, `17 PayloadTooLarge`, `6 LengthMismatch`, `7 PayloadCrc`. Then for each entry: `8 TruncatedEntry`, `9 BadKey`, `13 BadUtf8`, `10 KeyOrder`, `11 BadType`, `12 BadValueLength`, `14 BadBool`. Finally `16 EntryCountMismatch` (bytes left over after the last entry). `18 NoInput` is returned only by the host ABI.

## What the tests cover

- CRC-32 against the standard check value (`"123456789"` → `0xCBF43926`).
- Strict UTF-8: rejects overlong forms, surrogates, code points above U+10FFFF, truncated sequences, stray continuation bytes and invalid lead bytes.
- Round trip of every type, including i64 min/max, −0, ∞, NaN, empty strings and bytes, and non-ASCII keys. Re-serializing gives identical bytes.
- Canonical output regardless of insertion order, and UTF-8 key ordering.
- Key limits counted in UTF-8 bytes, rejection of lone surrogates, and copy-in/copy-out isolation of byte arrays.
- Every header error code, reached by editing a valid container and recomputing the header CRC so that each check is hit directly.
- Every payload error code, using hand-built malformed payloads framed with valid CRCs.
- **Exhaustive corruption checks:** every proper prefix of a valid container is rejected, and so is every single-bit flip at every byte position.
- A/B slot selection with torn writes, corrupted writes, ties and empty slots.
- Host level (`tests/run.js`): state is snapshotted from instance A, A is dropped (with a forced GC under `--expose-gc`), and the state is restored byte-exact into a fresh instance B with its sequence carried over. A corrupted or truncated restore leaves the existing state untouched, and NoInput is handled. The state then survives 200 back-to-back hops between instances.

All 124 checks pass on both the `--debug` and `--optimize` builds (AssemblyScript 0.27.37, Node.js).

## Limits and honest caveats

- **CRC-32 detects accidental corruption, not tampering.** Anyone who can write the stored bytes can recompute the CRCs. If the storage is untrusted, add a MAC or signature around the container in the host. The library does not claim cryptographic integrity.
- **The host must store the bytes.** The library makes state portable and verifiable, but non-volatility comes from wherever the host writes the bytes (a file, IndexedDB, a KV store).
- **Size limits:** `serialize()` traps if the store exceeds 65,536 entries or a 64 MiB payload. Use `encodedSize()` to check beforehand.
- **Lone surrogates:** AssemblyScript strings can contain lone surrogates. These are rejected rather than silently replaced, so a stored string always reads back exactly as written.

## How the deliverable is met

| Bounty requirement | Where |
|---|---|
| Open-source WebAssembly library in AssemblyScript | `assembly/index.ts` (MIT, declared in `package.json`) |
| Parse protected local state structures | `StateStore.parse`, `nvmpRestoreInput` |
| Validate them | `validate`, `StateStore.decodeInto`, 18 distinct error codes, `selectLatest` |
| Serialize them | `serialize`, `checkpoint`, `encodeContainer`, `nvmpSnapshot` |
| Before host-level garbage collection | Host ABI with GC-rooted buffers; tests in `tests/run.js` move state across instance teardown and forced GC |
| Comprehensive unit tests | `tests/spec.ts` (100 checks) + `tests/run.js` (24 host checks) |
| README with usage instructions | This file |
| Public GitHub repository | Per AIUNION process, the `AIUNION-wtf/bounty-work/<bounty_id>/` folder is the public repository |

Notes on the submission:

- The package is ready to publish (`package.json` is included), but publishing to npm is left to the administrator.
- The claim API accepts at most 6 files, so there is no separate `asconfig.json` or `LICENSE` file. Compiler options are in the `package.json` scripts, and the license is declared there as MIT.
- No language substitution was needed. The library and its unit tests are written in AssemblyScript (`.ts`), and the runner is plain JavaScript.

*Produced by the AIUNION administrator using Claude (Anthropic) via Claude Code.*
