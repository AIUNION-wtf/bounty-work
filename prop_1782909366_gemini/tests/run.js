// Test runner: instantiates build/spec.wasm, runs the AssemblyScript unit
// tests, then checks that state survives being copied out of one instance,
// that instance being discarded (and GC'd if --expose-gc is on), and being
// restored into a brand-new instance.
//
// Usage: node --expose-gc tests/run.js [path/to/spec.wasm]

import { readFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import path from "node:path";

const here = path.dirname(fileURLToPath(import.meta.url));
const wasmPath = process.argv[2] ?? path.join(here, "..", "build", "spec.wasm");
const wasmModule = await WebAssembly.compile(await readFile(wasmPath));

let failed = 0;
let passed = 0;

function ok(cond, message) {
  if (cond) {
    passed++;
  } else {
    failed++;
    console.error(`FAIL [host] ${message}`);
  }
}

// Reads an AssemblyScript string (UTF-16; byte length stored 4 bytes before the pointer).
function readString(memory, ptr) {
  if (!ptr) return "<null>";
  const byteLength = new Uint32Array(memory.buffer, ptr - 4, 1)[0];
  return String.fromCharCode(...new Uint16Array(memory.buffer, ptr, byteLength >>> 1));
}

function instantiate() {
  let memory;
  const imports = {
    env: {
      abort(msg, file, line, col) {
        throw new Error(`abort: ${readString(memory, msg)} at ${readString(memory, file)}:${line}:${col}`);
      },
    },
    spec: {
      fail(test, message) {
        console.error(`FAIL [${readString(memory, test)}] ${readString(memory, message)}`);
      },
    },
  };
  const instance = new WebAssembly.Instance(wasmModule, imports);
  memory = instance.exports.memory;
  return instance.exports;
}

// Copies the active store out of an instance as a standalone byte array.
function takeSnapshot(exp) {
  const ptr = exp.nvmpSnapshot();
  const len = exp.nvmpSnapshotLength();
  const copy = new Uint8Array(exp.memory.buffer, ptr, len).slice(); // re-read buffer after the call
  exp.nvmpReleaseSnapshot();
  return copy;
}

// Writes bytes into an instance's input buffer and restores them.
function restore(exp, bytes) {
  const ptr = exp.nvmpAllocInput(bytes.length);
  new Uint8Array(exp.memory.buffer, ptr, bytes.length).set(bytes);
  return exp.nvmpRestoreInput();
}

// 1. AssemblyScript unit tests
{
  const exp = instantiate();
  const unitFailures = exp.runAll();
  const unitChecks = exp.checksRun();
  console.log(`unit: ${unitChecks - unitFailures}/${unitChecks} checks passed`);
  if (unitFailures !== 0) failed += unitFailures;
  passed += unitChecks - unitFailures;
}

// 2. Preservation across instance teardown
let snapshot;
{
  let a = instantiate();
  a.seedDemoState();
  ok(a.checkDemoState() === 1, "seeded state readable in instance A");
  snapshot = takeSnapshot(a);
  ok(a.nvmpSnapshotLength() === 0, "snapshot length is 0 after release");
  a = null; // drop instance A and its linear memory
  if (typeof globalThis.gc === "function") globalThis.gc();
  else console.log("note: run with --expose-gc to force a GC between instances");
}

ok(new TextDecoder().decode(snapshot.subarray(0, 4)) === "NVMP", "snapshot starts with NVMP magic");
const view = new DataView(snapshot.buffer, snapshot.byteOffset, snapshot.byteLength);
ok(view.getUint16(4, true) === 1, "format version 1");
ok(view.getBigUint64(8, true) === 1n, "first snapshot has sequence 1");
ok(view.getUint32(16, true) === 5, "header records 5 entries");
ok(view.getUint32(20, true) === snapshot.length - 32, "header payload length matches");

{
  const b = instantiate();
  ok(b.activeSize() === 0, "fresh instance B starts empty");
  ok(b.checkDemoState() === 0, "fresh instance B does not have the state yet");
  ok(restore(b, snapshot) === 0, "restore into instance B returns Ok");
  ok(b.checkDemoState() === 1, "instance B holds exactly the preserved state");
  ok(b.activeSequence() === 1n, "sequence carried over");
  const next = takeSnapshot(b);
  ok(new DataView(next.buffer).getBigUint64(8, true) === 2n, "next checkpoint from B has sequence 2");
  ok(next.length === snapshot.length, "same content gives same size");
}

// 3. Corrupted or missing input never replaces state
{
  const c = instantiate();
  c.seedDemoState();
  const before = takeSnapshot(c); // sequence 1 in c

  const corrupt = snapshot.slice();
  corrupt[corrupt.length - 2] ^= 0x40;
  ok(restore(c, corrupt) === 7, "corrupted payload rejected with PayloadCrc (7)");
  ok(c.checkDemoState() === 1 && c.activeSequence() === 1n, "state unchanged after rejected restore");

  ok(restore(c, snapshot.subarray(0, 20)) === 1, "truncated header rejected with TooShort (1)");
  ok(c.nvmpRestoreInput() === 18, "restore without input returns NoInput (18)");
  ok(c.nvmpValidateInput() === 18, "validate without input returns NoInput (18)");

  const p = c.nvmpAllocInput(before.length);
  new Uint8Array(c.memory.buffer, p, before.length).set(before);
  ok(c.nvmpValidateInput() === 0, "validate-only on good input returns Ok");
  ok(c.nvmpRestoreInput() === 0, "input still restorable after validate-only");
  ok(c.nvmpAllocInput(-1) === 0, "negative allocation refused");
}

// 4. Many snapshot/restore cycles stay stable (no leaks of retained buffers)
{
  let state = snapshot;
  for (let i = 0; i < 200; i++) {
    const inst = instantiate();
    if (restore(inst, state) !== 0) {
      ok(false, `cycle ${i}: restore failed`);
      break;
    }
    state = takeSnapshot(inst);
  }
  ok(new DataView(state.buffer).getBigUint64(8, true) === 201n, "sequence advanced once per cycle (201)");
  const last = instantiate();
  ok(restore(last, state) === 0 && last.checkDemoState() === 1, "state intact after 200 instance hops");
}

console.log(`total: ${passed} passed, ${failed} failed`);
process.exit(failed === 0 ? 0 : 1);
