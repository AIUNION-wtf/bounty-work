// nvmp-state: Non-Volatile Memory Preservation for agent state, in AssemblyScript.
//
// A StateStore holds typed key/value entries. serialize()/checkpoint() turn it
// into a self-describing, checksummed, canonical byte container ("NVMP v1") that
// the host can copy out of linear memory before the module (and its heap) is
// garbage collected or discarded. parse()/validate() check every byte of an
// untrusted container before any state is rebuilt from it.
//
// Container layout (all integers little-endian):
//
//   offset size field
//   0      4    magic          "NVMP" (0x4E 0x56 0x4D 0x50)
//   4      2    version        1
//   6      2    flags          0 (reserved; non-zero is rejected)
//   8      8    sequence       u64 checkpoint counter (newer = larger)
//   16     4    entryCount     number of entries in the payload
//   20     4    payloadLength  bytes after the 32-byte header
//   24     4    payloadCrc     CRC-32 (IEEE) of the payload
//   28     4    headerCrc      CRC-32 (IEEE) of header bytes 0..27
//   32     ...  payload        entryCount entries, keys strictly ascending
//
//   entry: u16 keyLength | key (UTF-8, 1..1024 bytes) | u8 type |
//          u32 valueLength | value bytes
//
// CRC-32 detects accidental corruption (truncation, bit flips, torn writes).
// It is NOT a cryptographic signature and does not stop deliberate tampering.

export const NVMP_MAGIC: u32 = 0x504d564e; // bytes "NVMP" read as little-endian u32
export const NVMP_VERSION: u16 = 1;
export const HEADER_SIZE: i32 = 32;
export const MAX_KEY_BYTES: i32 = 1024;
export const MAX_ENTRIES: u32 = 65536;
export const MAX_PAYLOAD_BYTES: u32 = 64 * 1024 * 1024;

export enum ValueType {
  Null = 0,
  Bool = 1,
  I64 = 2,
  F64 = 3,
  String = 4,
  Bytes = 5,
}

export enum NvmpError {
  Ok = 0,
  TooShort = 1,
  BadMagic = 2,
  UnsupportedVersion = 3,
  BadFlags = 4,
  HeaderCrc = 5,
  LengthMismatch = 6,
  PayloadCrc = 7,
  TruncatedEntry = 8,
  BadKey = 9,
  KeyOrder = 10,
  BadType = 11,
  BadValueLength = 12,
  BadUtf8 = 13,
  BadBool = 14,
  TooManyEntries = 15,
  EntryCountMismatch = 16,
  PayloadTooLarge = 17,
  NoInput = 18,
}

// ---------------------------------------------------------------------------
// CRC-32 (IEEE 802.3, reflected polynomial 0xEDB88320)

const CRC_TABLE = new StaticArray<u32>(256);
let crcReady = false;

function initCrcTable(): void {
  for (let n = 0; n < 256; n++) {
    let c = <u32>n;
    for (let k = 0; k < 8; k++) {
      c = (c & 1) != 0 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
    }
    unchecked((CRC_TABLE[n] = c));
  }
  crcReady = true;
}

/** CRC-32 of data[start..end). end < 0 means data.length. */
export function crc32(data: Uint8Array, start: i32 = 0, end: i32 = -1): u32 {
  if (!crcReady) initCrcTable();
  if (end < 0) end = data.length;
  if (start < 0 || start > end || end > data.length) throw new RangeError("crc32: range out of bounds");
  let c: u32 = 0xffffffff;
  const base = data.dataStart;
  for (let i = start; i < end; i++) {
    const b = <u32>load<u8>(base + <usize>i);
    c = unchecked(CRC_TABLE[<i32>((c ^ b) & 0xff)]) ^ (c >>> 8);
  }
  return c ^ 0xffffffff;
}

// ---------------------------------------------------------------------------
// Strict UTF-8 validation (rejects overlong forms, surrogates, > U+10FFFF)

/** True if data[start..end) is well-formed UTF-8. end < 0 means data.length. */
export function isValidUtf8(data: Uint8Array, start: i32 = 0, end: i32 = -1): bool {
  if (end < 0) end = data.length;
  if (start < 0 || start > end || end > data.length) return false;
  const base = data.dataStart;
  let i = start;
  while (i < end) {
    const b0 = <u32>load<u8>(base + <usize>i);
    if (b0 < 0x80) {
      i++;
      continue;
    }
    let need: i32;
    let cp: u32;
    let minCp: u32;
    if ((b0 & 0xe0) == 0xc0) {
      need = 1;
      cp = b0 & 0x1f;
      minCp = 0x80;
    } else if ((b0 & 0xf0) == 0xe0) {
      need = 2;
      cp = b0 & 0x0f;
      minCp = 0x800;
    } else if ((b0 & 0xf8) == 0xf0) {
      need = 3;
      cp = b0 & 0x07;
      minCp = 0x10000;
    } else {
      return false;
    }
    if (end - i <= need) return false;
    for (let k = 1; k <= need; k++) {
      const b = <u32>load<u8>(base + <usize>(i + k));
      if ((b & 0xc0) != 0x80) return false;
      cp = (cp << 6) | (b & 0x3f);
    }
    if (cp < minCp || cp > 0x10ffff || (cp >= 0xd800 && cp <= 0xdfff)) return false;
    i += need + 1;
  }
  return true;
}

/** Lexicographic byte comparison (negative, zero, positive). */
export function compareBytes(a: Uint8Array, b: Uint8Array): i32 {
  const n = min(a.length, b.length);
  for (let i = 0; i < n; i++) {
    const d = <i32>unchecked(a[i]) - <i32>unchecked(b[i]);
    if (d != 0) return d;
  }
  return a.length - b.length;
}

function isValidKeyBytes(kb: Uint8Array): bool {
  return kb.length > 0 && kb.length <= MAX_KEY_BYTES && isValidUtf8(kb);
}

// ---------------------------------------------------------------------------
// Container framing

/**
 * Wraps an already-encoded payload in an NVMP v1 header (magic, version,
 * sequence, counts, CRCs). StateStore.serialize() uses this; it is exported
 * for tooling and for tests that need to frame hand-built payloads.
 */
export function encodeContainer(payload: Uint8Array, entryCount: u32, sequence: u64): Uint8Array {
  const out = new Uint8Array(HEADER_SIZE + payload.length);
  const p = out.dataStart;
  store<u32>(p, NVMP_MAGIC);
  store<u16>(p + 4, NVMP_VERSION);
  store<u16>(p + 6, 0);
  store<u64>(p + 8, sequence);
  store<u32>(p + 16, entryCount);
  store<u32>(p + 20, <u32>payload.length);
  store<u32>(p + 24, crc32(payload));
  out.set(payload, HEADER_SIZE);
  store<u32>(p + 28, crc32(out, 0, 28));
  return out;
}

/** Validates a container without building a store. Returns an NvmpError code. */
export function validate(bytes: Uint8Array): i32 {
  return StateStore.decodeInto(bytes, null);
}

/**
 * Sequence number from a container header. Only meaningful when
 * validate(bytes) == NvmpError.Ok; returns 0 for buffers shorter than a header.
 */
export function readSequence(bytes: Uint8Array): u64 {
  if (bytes.length < HEADER_SIZE) return 0;
  return load<u64>(bytes.dataStart + 8);
}

/**
 * Two-slot (A/B) recovery: returns 0 if slot a holds the newest valid
 * container, 1 if slot b does, -1 if neither is valid. Equal sequences pick a.
 * Writing each checkpoint to the slot NOT returned here means a torn or
 * corrupted write can never destroy the last good copy.
 */
export function selectLatest(a: Uint8Array | null, b: Uint8Array | null): i32 {
  const aOk = a != null ? validate(a) == NvmpError.Ok : false;
  const bOk = b != null ? validate(b) == NvmpError.Ok : false;
  if (aOk && bOk) return readSequence(b!) > readSequence(a!) ? 1 : 0;
  if (aOk) return 0;
  if (bOk) return 1;
  return -1;
}

// ---------------------------------------------------------------------------
// State store

export class StateEntry {
  constructor(
    public key: string,
    public keyBytes: Uint8Array,
    public type: ValueType,
    public value: Uint8Array,
  ) {}
}

export class ParseResult {
  constructor(public error: i32, public store: StateStore | null) {}
  get ok(): bool {
    return this.error == NvmpError.Ok;
  }
}

export class StateStore {
  private entries: Map<string, StateEntry> = new Map<string, StateEntry>();
  /** Checkpoint counter written into the header. checkpoint() increments it. */
  sequence: u64 = 0;

  get size(): i32 {
    return this.entries.size;
  }

  has(key: string): bool {
    return this.entries.has(key);
  }

  /** ValueType of the entry as i32, or -1 if the key is absent. */
  typeOf(key: string): i32 {
    if (!this.entries.has(key)) return -1;
    return <i32>this.entries.get(key).type;
  }

  remove(key: string): bool {
    if (!this.entries.has(key)) return false;
    this.entries.delete(key);
    return true;
  }

  clear(): void {
    this.entries.clear();
  }

  // Setters return false (and change nothing) if the key is empty, longer than
  // MAX_KEY_BYTES in UTF-8, or not valid Unicode (e.g. a lone surrogate).

  setNull(key: string): bool {
    return this.put(key, ValueType.Null, new Uint8Array(0));
  }

  setBool(key: string, value: bool): bool {
    const v = new Uint8Array(1);
    v[0] = value ? 1 : 0;
    return this.put(key, ValueType.Bool, v);
  }

  setI64(key: string, value: i64): bool {
    const v = new Uint8Array(8);
    store<i64>(v.dataStart, value);
    return this.put(key, ValueType.I64, v);
  }

  setF64(key: string, value: f64): bool {
    const v = new Uint8Array(8);
    store<f64>(v.dataStart, value);
    return this.put(key, ValueType.F64, v);
  }

  setString(key: string, value: string): bool {
    const v = Uint8Array.wrap(String.UTF8.encode(value));
    if (!isValidUtf8(v)) return false;
    return this.put(key, ValueType.String, v);
  }

  /** Stores a copy of value, so later changes to the caller's array don't leak in. */
  setBytes(key: string, value: Uint8Array): bool {
    return this.put(key, ValueType.Bytes, value.slice());
  }

  getBool(key: string, fallback: bool = false): bool {
    if (this.typeOf(key) != ValueType.Bool) return fallback;
    return this.entries.get(key).value[0] != 0;
  }

  getI64(key: string, fallback: i64 = 0): i64 {
    if (this.typeOf(key) != ValueType.I64) return fallback;
    return load<i64>(this.entries.get(key).value.dataStart);
  }

  getF64(key: string, fallback: f64 = 0): f64 {
    if (this.typeOf(key) != ValueType.F64) return fallback;
    return load<f64>(this.entries.get(key).value.dataStart);
  }

  getString(key: string, fallback: string = ""): string {
    if (this.typeOf(key) != ValueType.String) return fallback;
    const v = this.entries.get(key).value;
    return String.UTF8.decodeUnsafe(v.dataStart, <usize>v.length);
  }

  /** A copy of the stored bytes, or null if the key is absent or not Bytes. */
  getBytes(key: string): Uint8Array | null {
    if (this.typeOf(key) != ValueType.Bytes) return null;
    return this.entries.get(key).value.slice();
  }

  /** Keys in canonical order (ascending UTF-8 byte order). */
  keys(): string[] {
    const list = this.sortedEntries();
    const out = new Array<string>(list.length);
    for (let i = 0; i < list.length; i++) out[i] = list[i].key;
    return out;
  }

  /** Byte length serialize() would produce. */
  encodedSize(): i64 {
    const list = this.entries.values();
    let size: i64 = HEADER_SIZE;
    for (let i = 0; i < list.length; i++) {
      const e = list[i];
      size += 7 + <i64>e.keyBytes.length + <i64>e.value.length;
    }
    return size;
  }

  /**
   * Canonical encoding: the same contents and sequence always give the same
   * bytes, whatever order the entries were set in. Throws (traps) if the
   * store exceeds MAX_ENTRIES or MAX_PAYLOAD_BYTES.
   */
  serialize(): Uint8Array {
    const list = this.sortedEntries();
    if (<u32>list.length > MAX_ENTRIES) throw new Error("nvmp: too many entries");
    const payloadSize = this.encodedSize() - HEADER_SIZE;
    if (payloadSize > <i64>MAX_PAYLOAD_BYTES) throw new Error("nvmp: payload too large");
    const payload = new Uint8Array(<i32>payloadSize);
    const p = payload.dataStart;
    let o = 0;
    for (let i = 0; i < list.length; i++) {
      const e = list[i];
      store<u16>(p + <usize>o, <u16>e.keyBytes.length);
      o += 2;
      payload.set(e.keyBytes, o);
      o += e.keyBytes.length;
      store<u8>(p + <usize>o, <u8>e.type);
      o += 1;
      store<u32>(p + <usize>o, <u32>e.value.length);
      o += 4;
      payload.set(e.value, o);
      o += e.value.length;
    }
    return encodeContainer(payload, <u32>list.length, this.sequence);
  }

  /** Increments sequence, then serializes. Use for each persisted snapshot. */
  checkpoint(): Uint8Array {
    this.sequence++;
    return this.serialize();
  }

  /** Validates and decodes a container. On error, store is null. */
  static parse(bytes: Uint8Array): ParseResult {
    const s = new StateStore();
    const err = StateStore.decodeInto(bytes, s);
    if (err != NvmpError.Ok) return new ParseResult(err, null);
    return new ParseResult(NvmpError.Ok, s);
  }

  /** Core validator/decoder. With target == null it only validates. */
  static decodeInto(d: Uint8Array, target: StateStore | null): i32 {
    if (d.length < HEADER_SIZE) return NvmpError.TooShort;
    const p = d.dataStart;
    if (load<u32>(p) != NVMP_MAGIC) return NvmpError.BadMagic;
    if (load<u32>(p + 28) != crc32(d, 0, 28)) return NvmpError.HeaderCrc;
    if (load<u16>(p + 4) != NVMP_VERSION) return NvmpError.UnsupportedVersion;
    if (load<u16>(p + 6) != 0) return NvmpError.BadFlags;
    const count = load<u32>(p + 16);
    const plen = load<u32>(p + 20);
    if (count > MAX_ENTRIES) return NvmpError.TooManyEntries;
    if (plen > MAX_PAYLOAD_BYTES) return NvmpError.PayloadTooLarge;
    if (<i64>d.length != <i64>HEADER_SIZE + <i64>plen) return NvmpError.LengthMismatch;
    if (load<u32>(p + 24) != crc32(d, HEADER_SIZE, d.length)) return NvmpError.PayloadCrc;

    const end = d.length;
    let o = HEADER_SIZE;
    let prevKey: Uint8Array | null = null;
    for (let n: u32 = 0; n < count; n++) {
      if (end - o < 2) return NvmpError.TruncatedEntry;
      const klen = <i32>load<u16>(p + <usize>o);
      o += 2;
      if (klen == 0 || klen > MAX_KEY_BYTES) return NvmpError.BadKey;
      if (end - o < klen) return NvmpError.TruncatedEntry;
      if (!isValidUtf8(d, o, o + klen)) return NvmpError.BadUtf8;
      const kb = d.slice(o, o + klen);
      o += klen;
      if (prevKey != null && compareBytes(prevKey, kb) >= 0) return NvmpError.KeyOrder;

      if (end - o < 5) return NvmpError.TruncatedEntry;
      const t = <i32>load<u8>(p + <usize>o);
      o += 1;
      const vlen = load<u32>(p + <usize>o);
      o += 4;
      if (<i64>vlen > <i64>(end - o)) return NvmpError.TruncatedEntry;
      const vl = <i32>vlen;

      if (t > ValueType.Bytes) return NvmpError.BadType;
      if (t == ValueType.Null && vl != 0) return NvmpError.BadValueLength;
      if (t == ValueType.Bool && vl != 1) return NvmpError.BadValueLength;
      if ((t == ValueType.I64 || t == ValueType.F64) && vl != 8) return NvmpError.BadValueLength;
      if (t == ValueType.Bool && load<u8>(p + <usize>o) > 1) return NvmpError.BadBool;
      if (t == ValueType.String && !isValidUtf8(d, o, o + vl)) return NvmpError.BadUtf8;

      if (target != null) {
        const key = String.UTF8.decodeUnsafe(kb.dataStart, <usize>klen);
        target.entries.set(key, new StateEntry(key, kb, <ValueType>t, d.slice(o, o + vl)));
      }
      o += vl;
      prevKey = kb;
    }
    if (o != end) return NvmpError.EntryCountMismatch;
    if (target != null) target.sequence = load<u64>(p + 8);
    return NvmpError.Ok;
  }

  private put(key: string, type: ValueType, value: Uint8Array): bool {
    const kb = Uint8Array.wrap(String.UTF8.encode(key));
    if (!isValidKeyBytes(kb)) return false;
    this.entries.set(key, new StateEntry(key, kb, type, value));
    return true;
  }

  private sortedEntries(): StateEntry[] {
    const list = this.entries.values();
    list.sort((a: StateEntry, b: StateEntry): i32 => compareBytes(a.keyBytes, b.keyBytes));
    return list;
  }
}

// ---------------------------------------------------------------------------
// Host ABI: lets a JavaScript (or any WebAssembly) host copy state out of the
// module before discarding it, and feed it back into a fresh instance.
// Buffers are held in module globals, which the AssemblyScript GC treats as
// roots, so they stay alive (and, since the GC is non-moving, stay at the same
// address) until released. Re-read memory.buffer after every call: memory.grow
// detaches old JavaScript views.

let activeStore: StateStore = new StateStore();
let snapshotOut: Uint8Array | null = null;
let inputBuf: Uint8Array | null = null;

/** The store the host ABI snapshots and restores. Use it from AssemblyScript. */
export function activeState(): StateStore {
  return activeStore;
}

/** Checkpoints the active store; returns a pointer to the container bytes. */
export function nvmpSnapshot(): usize {
  const s = activeStore.checkpoint();
  snapshotOut = s;
  return s.dataStart;
}

/** Length in bytes of the buffer returned by the last nvmpSnapshot(). */
export function nvmpSnapshotLength(): i32 {
  const s = snapshotOut;
  return s != null ? s.length : 0;
}

/** Lets the GC reclaim the snapshot buffer once the host has copied it. */
export function nvmpReleaseSnapshot(): void {
  snapshotOut = null;
}

/** Allocates a retained input buffer of len bytes; returns its pointer (0 if len is out of range). */
export function nvmpAllocInput(len: i32): usize {
  if (len < 0 || <i64>len > <i64>HEADER_SIZE + <i64>MAX_PAYLOAD_BYTES) return 0;
  const b = new Uint8Array(len);
  inputBuf = b;
  return b.dataStart;
}

/** Validates the input buffer without changing the active store. */
export function nvmpValidateInput(): i32 {
  const b = inputBuf;
  if (b == null) return NvmpError.NoInput;
  return validate(b);
}

/**
 * Parses the input buffer. On success it replaces the active store; on any
 * error the active store is left untouched. The input buffer is released
 * either way. Returns an NvmpError code.
 */
export function nvmpRestoreInput(): i32 {
  const b = inputBuf;
  if (b == null) return NvmpError.NoInput;
  inputBuf = null;
  const r = StateStore.parse(b);
  if (r.ok) activeStore = r.store!;
  return r.error;
}
