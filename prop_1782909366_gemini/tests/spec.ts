// Unit tests for assembly/index.ts, written in AssemblyScript and compiled to
// build/spec.wasm. tests/run.js instantiates the module, calls runAll(), and
// then runs host-level preservation tests through the re-exported host ABI.

import {
  StateStore,
  ValueType,
  NvmpError,
  HEADER_SIZE,
  MAX_KEY_BYTES,
  MAX_ENTRIES,
  crc32,
  isValidUtf8,
  compareBytes,
  encodeContainer,
  validate,
  readSequence,
  selectLatest,
  activeState,
} from "../assembly/index";

export {
  nvmpSnapshot,
  nvmpSnapshotLength,
  nvmpReleaseSnapshot,
  nvmpAllocInput,
  nvmpValidateInput,
  nvmpRestoreInput,
} from "../assembly/index";

@external("spec", "fail")
declare function hostFail(test: string, message: string): void;

let current = "";
let failures = 0;
let checks = 0;

function check(cond: bool, message: string): void {
  checks++;
  if (!cond) {
    failures++;
    hostFail(current, message);
  }
}

function checkCode(actual: i32, expected: i32, message: string): void {
  check(actual == expected, message + " (expected " + expected.toString() + ", got " + actual.toString() + ")");
}

// --- helpers ---------------------------------------------------------------

function bytes(values: u8[]): Uint8Array {
  const out = new Uint8Array(values.length);
  for (let i = 0; i < values.length; i++) out[i] = values[i];
  return out;
}

function utf8(s: string): Uint8Array {
  return Uint8Array.wrap(String.UTF8.encode(s));
}

function sameBytes(a: Uint8Array, b: Uint8Array): bool {
  return compareBytes(a, b) == 0;
}

/** Recomputes the header CRC after a test edits header fields. */
function resealHeader(buf: Uint8Array): void {
  store<u32>(buf.dataStart + 28, crc32(buf, 0, 28));
}

/** Builds raw payload bytes so tests can frame malformed entries. */
class PayloadBuilder {
  data: u8[] = [];
  u8(v: u32): PayloadBuilder {
    this.data.push(<u8>v);
    return this;
  }
  u16(v: u32): PayloadBuilder {
    this.u8(v & 0xff);
    this.u8((v >>> 8) & 0xff);
    return this;
  }
  u32(v: u32): PayloadBuilder {
    this.u16(v & 0xffff);
    this.u16(v >>> 16);
    return this;
  }
  raw(b: Uint8Array): PayloadBuilder {
    for (let i = 0; i < b.length; i++) this.data.push(b[i]);
    return this;
  }
  entry(key: Uint8Array, type: u32, value: Uint8Array): PayloadBuilder {
    this.u16(<u32>key.length).raw(key).u8(type).u32(<u32>value.length).raw(value);
    return this;
  }
  build(): Uint8Array {
    return bytes(this.data);
  }
}

function frame(p: PayloadBuilder, count: u32): Uint8Array {
  return encodeContainer(p.build(), count, 1);
}

function sampleStore(): StateStore {
  const s = new StateStore();
  s.setString("goal", "keep notes consistent");
  s.setI64("step", 42);
  s.setF64("confidence", 0.875);
  s.setBool("paused", false);
  s.setNull("pending");
  s.setBytes("blob", bytes([0, 1, 2, 255]));
  return s;
}

// --- tests -----------------------------------------------------------------

function testCrc32(): void {
  check(crc32(utf8("123456789")) == 0xcbf43926, "standard check value for '123456789'");
  check(crc32(new Uint8Array(0)) == 0, "CRC of empty input is 0");
  check(crc32(utf8("xx123456789yy"), 2, 11) == 0xcbf43926, "sub-range CRC");
}

function testUtf8(): void {
  check(isValidUtf8(utf8("plain ascii")), "ascii");
  check(isValidUtf8(utf8("é € 😀")), "2-, 3- and 4-byte sequences");
  check(!isValidUtf8(bytes([0xc0, 0x80])), "overlong NUL rejected");
  check(!isValidUtf8(bytes([0xe0, 0x80, 0xaf])), "overlong 3-byte rejected");
  check(!isValidUtf8(bytes([0xed, 0xa0, 0x80])), "UTF-16 surrogate rejected");
  check(!isValidUtf8(bytes([0xf4, 0x90, 0x80, 0x80])), "code point above U+10FFFF rejected");
  check(!isValidUtf8(bytes([0xe2, 0x82])), "truncated sequence rejected");
  check(!isValidUtf8(bytes([0x80])), "stray continuation byte rejected");
  check(!isValidUtf8(bytes([0xff])), "invalid lead byte rejected");
}

function testRoundTripAllTypes(): void {
  const s = sampleStore();
  s.setI64("min", i64.MIN_VALUE);
  s.setI64("max", i64.MAX_VALUE);
  s.setF64("negzero", -0.0);
  s.setF64("inf", Infinity);
  s.setF64("nan", NaN);
  s.setString("empty", "");
  s.setString("ключ 🔑", "значение ✓");
  s.setBytes("nobytes", new Uint8Array(0));
  s.setBool("yes", true);

  const buf = s.serialize();
  check(<i64>buf.length == s.encodedSize(), "encodedSize matches serialized length");
  const r = StateStore.parse(buf);
  checkCode(r.error, NvmpError.Ok, "parse of fresh serialization");
  if (!r.ok) return;
  const t = r.store!;
  checkCode(t.size, s.size, "entry count preserved");
  check(t.getString("goal") == "keep notes consistent", "string value");
  check(t.getI64("step") == 42, "i64 value");
  check(t.getF64("confidence") == 0.875, "f64 value");
  check(t.getBool("paused", true) == false, "bool false");
  check(t.getBool("yes") == true, "bool true");
  checkCode(t.typeOf("pending"), ValueType.Null, "null type");
  const blob = t.getBytes("blob");
  check(blob != null && sameBytes(blob, bytes([0, 1, 2, 255])), "bytes value");
  check(t.getI64("min") == i64.MIN_VALUE, "i64 min");
  check(t.getI64("max") == i64.MAX_VALUE, "i64 max");
  const nz = t.getF64("negzero", 1);
  check(nz == 0 && 1 / nz < 0, "negative zero keeps its sign");
  check(t.getF64("inf") == Infinity, "infinity");
  check(isNaN(t.getF64("nan")), "NaN");
  check(t.getString("empty", "x") == "", "empty string");
  check(t.getString("ключ 🔑") == "значение ✓", "non-ASCII key and value");
  const nb = t.getBytes("nobytes");
  check(nb != null && nb.length == 0, "empty bytes");
  check(sameBytes(t.serialize(), buf), "re-serializing parsed store gives identical bytes");
}

function testCanonicalOrder(): void {
  const a = new StateStore();
  a.setI64("b", 2);
  a.setI64("a", 1);
  a.setI64("c", 3);
  const b = new StateStore();
  b.setI64("c", 3);
  b.setI64("a", 1);
  b.setI64("b", 2);
  check(sameBytes(a.serialize(), b.serialize()), "insertion order does not change bytes");

  // U+E000 is EE 80 80 and U+1F600 is F0 9F 98 80 in UTF-8. In UTF-16 the emoji
  // (D83D DE00) sorts first, so this checks we order by UTF-8 bytes.
  const u = new StateStore();
  u.setBool("😀", true);
  u.setBool("", true);
  const k = u.keys();
  check(k.length == 2 && k[0] == "" && k[1] == "😀", "keys sorted by UTF-8 byte order");
  checkCode(validate(u.serialize()), NvmpError.Ok, "UTF-8 ordered container validates");
}

function testEmptyStore(): void {
  const s = new StateStore();
  const buf = s.serialize();
  checkCode(buf.length, HEADER_SIZE, "empty store is header only");
  check(buf[0] == 0x4e && buf[1] == 0x56 && buf[2] == 0x4d && buf[3] == 0x50, "magic bytes spell NVMP");
  const r = StateStore.parse(buf);
  check(r.ok && r.store!.size == 0, "empty container parses to empty store");
}

function testOverwriteRemoveClear(): void {
  const s = new StateStore();
  s.setI64("k", 1);
  s.setString("k", "now a string");
  checkCode(s.size, 1, "overwrite keeps one entry");
  checkCode(s.typeOf("k"), ValueType.String, "overwrite changes type");
  check(s.getI64("k", -7) == -7, "typed getter falls back on type mismatch");
  check(s.getString("missing", "fb") == "fb", "fallback for missing key");
  check(s.getBytes("k") == null, "getBytes on non-bytes is null");
  check(s.remove("k"), "remove existing key");
  check(!s.remove("k"), "remove missing key returns false");
  checkCode(s.typeOf("k"), -1, "removed key reports -1");
  s.setBool("x", true);
  s.setBool("y", true);
  s.clear();
  checkCode(s.size, 0, "clear empties store");
}

function testBytesAreCopied(): void {
  const s = new StateStore();
  const src = bytes([1, 2, 3]);
  s.setBytes("b", src);
  src[0] = 99;
  const got = s.getBytes("b")!;
  check(got[0] == 1, "setBytes copies input");
  got[1] = 99;
  check(s.getBytes("b")![1] == 2, "getBytes returns a copy");
}

function testKeyValidation(): void {
  const s = new StateStore();
  check(!s.setI64("", 1), "empty key rejected");
  check(s.setI64("k".repeat(MAX_KEY_BYTES), 1), "key at MAX_KEY_BYTES accepted");
  check(!s.setI64("k".repeat(MAX_KEY_BYTES + 1), 1), "key over MAX_KEY_BYTES rejected");
  // 342 three-byte characters = 1026 bytes, though only 342 UTF-16 units.
  check(!s.setI64("€".repeat(342), 1), "limit counts UTF-8 bytes, not characters");
  check(!s.setI64("bad\uD800key", 1), "lone surrogate key rejected");
  check(!s.setString("ok", "bad\uDC00value"), "lone surrogate string value rejected");
  checkCode(s.size, 1, "rejected setters change nothing");
}

function testSequence(): void {
  const s = new StateStore();
  const first = s.checkpoint();
  const second = s.checkpoint();
  check(readSequence(first) == 1, "first checkpoint has sequence 1");
  check(readSequence(second) == 2, "second checkpoint has sequence 2");
  check(readSequence(new Uint8Array(4)) == 0, "short buffer reads sequence 0");
  const r = StateStore.parse(second);
  check(r.ok && r.store!.sequence == 2, "parse restores sequence");
  check(readSequence(r.store!.checkpoint()) == 3, "restored store continues the sequence");
}

function testHeaderErrors(): void {
  const good = sampleStore().serialize();

  checkCode(validate(new Uint8Array(10)), NvmpError.TooShort, "10-byte buffer");

  let b = good.slice();
  b[0] = 0x58;
  checkCode(validate(b), NvmpError.BadMagic, "wrong magic");

  b = good.slice();
  b[9] ^= 0x01;
  checkCode(validate(b), NvmpError.HeaderCrc, "sequence byte flipped without resealing");

  b = good.slice();
  store<u16>(b.dataStart + 4, 2);
  resealHeader(b);
  checkCode(validate(b), NvmpError.UnsupportedVersion, "version 2");

  b = good.slice();
  store<u16>(b.dataStart + 6, 1);
  resealHeader(b);
  checkCode(validate(b), NvmpError.BadFlags, "reserved flag set");

  b = good.slice();
  store<u32>(b.dataStart + 16, MAX_ENTRIES + 1);
  resealHeader(b);
  checkCode(validate(b), NvmpError.TooManyEntries, "entry count over limit");

  b = good.slice();
  store<u32>(b.dataStart + 20, 0xffffffff);
  resealHeader(b);
  checkCode(validate(b), NvmpError.PayloadTooLarge, "payload length over limit");

  const longer = new Uint8Array(good.length + 1);
  longer.set(good, 0);
  checkCode(validate(longer), NvmpError.LengthMismatch, "trailing byte after payload");
  checkCode(validate(good.slice(0, good.length - 1)), NvmpError.LengthMismatch, "payload cut short");

  b = good.slice();
  b[HEADER_SIZE + 3] ^= 0x20;
  checkCode(validate(b), NvmpError.PayloadCrc, "payload byte flipped");

  const r = StateStore.parse(b);
  check(!r.ok && r.store == null, "parse returns no store on error");
}

function testPayloadErrors(): void {
  const k = utf8("key");
  const one = bytes([1]);
  const eight = new Uint8Array(8);

  checkCode(validate(frame(new PayloadBuilder().u16(3).raw(k), 1)), NvmpError.TruncatedEntry, "entry ends after key");
  checkCode(validate(frame(new PayloadBuilder().u8(1), 1)), NvmpError.TruncatedEntry, "entry ends inside key length");
  checkCode(
    validate(frame(new PayloadBuilder().u16(3).raw(k).u8(ValueType.Bytes).u32(10).raw(one), 1)),
    NvmpError.TruncatedEntry,
    "value length past end",
  );
  checkCode(validate(frame(new PayloadBuilder().u16(50).raw(k), 1)), NvmpError.TruncatedEntry, "key length past end");
  checkCode(validate(frame(new PayloadBuilder().entry(new Uint8Array(0), ValueType.Null, new Uint8Array(0)), 1)), NvmpError.BadKey, "empty key");
  checkCode(validate(frame(new PayloadBuilder().u16(MAX_KEY_BYTES + 1), 1)), NvmpError.BadKey, "key length over limit");
  checkCode(validate(frame(new PayloadBuilder().entry(bytes([0x6b, 0xff]), ValueType.Null, new Uint8Array(0)), 1)), NvmpError.BadUtf8, "invalid UTF-8 key");

  const unsorted = new PayloadBuilder().entry(utf8("b"), ValueType.Bool, one).entry(utf8("a"), ValueType.Bool, one);
  checkCode(validate(frame(unsorted, 2)), NvmpError.KeyOrder, "keys out of order");
  const dup = new PayloadBuilder().entry(utf8("a"), ValueType.Bool, one).entry(utf8("a"), ValueType.Bool, one);
  checkCode(validate(frame(dup, 2)), NvmpError.KeyOrder, "duplicate keys");

  checkCode(validate(frame(new PayloadBuilder().entry(k, 6, one), 1)), NvmpError.BadType, "unknown type tag");
  checkCode(validate(frame(new PayloadBuilder().entry(k, ValueType.Null, one), 1)), NvmpError.BadValueLength, "null with a value");
  checkCode(validate(frame(new PayloadBuilder().entry(k, ValueType.Bool, bytes([1, 0])), 1)), NvmpError.BadValueLength, "bool of 2 bytes");
  checkCode(validate(frame(new PayloadBuilder().entry(k, ValueType.I64, bytes([1, 2, 3, 4])), 1)), NvmpError.BadValueLength, "i64 of 4 bytes");
  checkCode(validate(frame(new PayloadBuilder().entry(k, ValueType.F64, one), 1)), NvmpError.BadValueLength, "f64 of 1 byte");
  checkCode(validate(frame(new PayloadBuilder().entry(k, ValueType.Bool, bytes([2])), 1)), NvmpError.BadBool, "bool value 2");
  checkCode(validate(frame(new PayloadBuilder().entry(k, ValueType.String, bytes([0xed, 0xa0, 0x80])), 1)), NvmpError.BadUtf8, "surrogate inside string value");

  const twoEntries = new PayloadBuilder().entry(utf8("a"), ValueType.I64, eight).entry(utf8("b"), ValueType.I64, eight);
  checkCode(validate(frame(twoEntries, 1)), NvmpError.EntryCountMismatch, "count says 1, payload holds 2");
  const oneEntry = new PayloadBuilder().entry(utf8("a"), ValueType.I64, eight);
  checkCode(validate(frame(oneEntry, 2)), NvmpError.TruncatedEntry, "count says 2, payload holds 1");
  checkCode(validate(frame(oneEntry, 1)), NvmpError.Ok, "the same entry framed correctly is valid");
}

function testEveryTruncationAndByteFlipRejected(): void {
  const good = sampleStore().serialize();
  let accepted = 0;
  for (let n = 0; n < good.length; n++) {
    if (validate(good.slice(0, n)) == NvmpError.Ok) accepted++;
  }
  checkCode(accepted, 0, "no proper prefix validates");

  accepted = 0;
  for (let i = 0; i < good.length; i++) {
    for (let bit: u8 = 0; bit < 8; bit++) {
      const b = good.slice();
      b[i] ^= (<u8>1) << bit;
      if (validate(b) == NvmpError.Ok) accepted++;
    }
  }
  checkCode(accepted, 0, "no single-bit flip anywhere validates");
}

function testSelectLatest(): void {
  const s = sampleStore();
  const older = s.checkpoint();
  s.setI64("step", 43);
  const newer = s.checkpoint();
  checkCode(selectLatest(older, newer), 1, "newer slot b chosen");
  checkCode(selectLatest(newer, older), 0, "newer slot a chosen");
  checkCode(selectLatest(older, older), 0, "tie picks slot a");

  const torn = newer.slice(0, newer.length - 5);
  checkCode(selectLatest(older, torn), 0, "torn newer write falls back to older slot");
  const flipped = newer.slice();
  flipped[newer.length - 1] ^= 0xff;
  checkCode(selectLatest(flipped, older), 1, "corrupted newer write falls back to older slot");
  checkCode(selectLatest(torn, flipped), -1, "no valid slot");
  checkCode(selectLatest(null, newer), 1, "empty slot a");
  checkCode(selectLatest(null, null), -1, "both slots empty");
}

// --- entry points ----------------------------------------------------------

function run(name: string, fn: () => void): void {
  current = name;
  fn();
}

/** Runs every unit test; returns the number of failed checks. */
export function runAll(): i32 {
  failures = 0;
  checks = 0;
  run("crc32", testCrc32);
  run("utf8", testUtf8);
  run("roundTripAllTypes", testRoundTripAllTypes);
  run("canonicalOrder", testCanonicalOrder);
  run("emptyStore", testEmptyStore);
  run("overwriteRemoveClear", testOverwriteRemoveClear);
  run("bytesAreCopied", testBytesAreCopied);
  run("keyValidation", testKeyValidation);
  run("sequence", testSequence);
  run("headerErrors", testHeaderErrors);
  run("payloadErrors", testPayloadErrors);
  run("everyTruncationAndByteFlipRejected", testEveryTruncationAndByteFlipRejected);
  run("selectLatest", testSelectLatest);
  return failures;
}

export function checksRun(): i32 {
  return checks;
}

/** Puts known values into the active store (used by the host tests). */
export function seedDemoState(): void {
  const s = activeState();
  s.clear();
  s.setString("goal", "finish the report");
  s.setI64("step", 7);
  s.setF64("temperature", 0.25);
  s.setBool("awaitingReply", true);
  s.setBytes("embedding", bytes([10, 20, 30]));
}

/** 1 if the active store holds exactly the seeded values, else 0. */
export function checkDemoState(): i32 {
  const s = activeState();
  if (s.size != 5) return 0;
  if (s.getString("goal") != "finish the report") return 0;
  if (s.getI64("step") != 7) return 0;
  if (s.getF64("temperature") != 0.25) return 0;
  if (!s.getBool("awaitingReply")) return 0;
  const e = s.getBytes("embedding");
  if (e == null || !sameBytes(e, bytes([10, 20, 30]))) return 0;
  return 1;
}

export function activeSequence(): u64 {
  return activeState().sequence;
}

export function activeSize(): i32 {
  return activeState().size;
}
