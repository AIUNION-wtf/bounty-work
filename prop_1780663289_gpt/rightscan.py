"""rightscan: run the rights-violation detector WASM module over agent runtime logs.

The detection logic lives in the WebAssembly module (rights_detector.wat.txt).
This file is a thin host: it compiles/loads the module with wasmtime, copies the
log into WASM memory, calls scan(), and turns the findings into reports.

Usage:
    pip install wasmtime
    python rightscan.py sample_logs.txt                 # text report
    python rightscan.py --format json sample_logs.txt   # JSON report
    python rightscan.py --format jsonl - < agent.log    # one finding per line, from stdin
    python rightscan.py --min-severity high LOG...      # only high-severity findings
    python rightscan.py --list-rules                    # print the module's catalogue
    python rightscan.py --build rights_detector.wasm    # write the compiled binary

Exit status: 0 no violations, 1 violations found, 2 usage/runtime error.
"""
from __future__ import annotations

import argparse
import json
import struct
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_WAT = HERE / "rights_detector.wat.txt"
SEVERITY_ORDER = {"low": 0, "medium": 1, "high": 2}


@dataclass(frozen=True)
class Rule:
    id: str
    right: str
    severity: str
    name: str
    description: str


@dataclass(frozen=True)
class Finding:
    source: str
    line: int
    rule: str
    right: str
    severity: str
    name: str
    description: str
    log_line: str


def _wasmtime():
    try:
        import wasmtime  # noqa: PLC0415
    except ImportError:
        sys.exit("rightscan: the 'wasmtime' package is required (pip install wasmtime)")
    return wasmtime


def compile_module(path: Path = DEFAULT_WAT) -> bytes:
    """Return WASM binary bytes from a .wat/.wat.txt source or a .wasm file."""
    data = path.read_bytes()
    if data[:4] == b"\0asm":
        return data
    return bytes(_wasmtime().wat2wasm(data.decode("utf-8")))


class Detector:
    """One instance of the detector module. Not thread-safe; create one per thread."""

    def __init__(self, module_path: Path = DEFAULT_WAT):
        wt = _wasmtime()
        self._store = wt.Store(wt.Engine())
        module = wt.Module(self._store.engine, compile_module(module_path))
        inst = wt.Instance(self._store, module, [])
        self._ex = inst.exports(self._store)
        self._mem = self._ex["memory"]
        self.rows = [line.split("|", 1)[0] for line in self._text("rules").splitlines()]
        self.catalog: dict[str, Rule] = {}
        for line in self._text("catalog").splitlines():
            rid, right, sev, name, desc = line.split("|", 4)
            self.catalog[rid] = Rule(rid, right, sev, name, desc)

    def _call(self, name: str, *args: int) -> int:
        return self._ex[name](self._store, *args)

    def _text(self, which: str) -> str:
        ptr, n = self._call(f"{which}_ptr"), self._call(f"{which}_len")
        return bytes(self._mem.read(self._store, ptr, ptr + n)).decode("utf-8")

    def raw_rules(self) -> str:
        return self._text("rules")

    def scan_bytes(self, data: bytes, source: str = "<bytes>") -> tuple[list[Finding], dict]:
        """Scan JSON Lines bytes. Returns (findings, stats)."""
        if len(data) >= 2**31:
            raise ValueError("input larger than 2 GiB; split it")
        ptr = self._call("reserve", len(data))
        if ptr < 0:
            raise MemoryError("WASM module could not grow memory for the input")
        if data:
            self._mem.write(self._store, data, ptr)
        count = self._call("scan", len(data))
        out = self._call("out_ptr")
        raw = bytes(self._mem.read(self._store, out, out + 16 * count))
        findings, seen = [], set()
        for line_no, row, start, length in struct.iter_unpack("<iiii", raw):
            rid = self.rows[row]
            if (line_no, rid) in seen:  # rows sharing an ID are exclusive; guard anyway
                continue
            seen.add((line_no, rid))
            rule = self.catalog[rid]
            text = data[start:start + length].decode("utf-8", "replace").rstrip("\r")
            findings.append(Finding(source, line_no, rid, rule.right, rule.severity,
                                    rule.name, rule.description, text))
        stats = {"lines": data.count(b"\n") + (1 if data and not data.endswith(b"\n") else 0),
                 "findings": len(findings),
                 "dropped": self._call("dropped"),
                 "long_lines": self._call("long_lines")}
        return findings, stats


def _report_text(findings: list[Finding], stats: list[dict]) -> str:
    out = []
    for f in findings:
        out.append(f"{f.source}:{f.line}: [{f.severity.upper()}] {f.rule} {f.name} ({f.right}) - {f.description}")
    lines = sum(s["lines"] for s in stats)
    out.append(f"{len(findings)} violation(s) in {lines} line(s)")
    for s in stats:
        if s["dropped"]:
            out.append(f"warning: {s['source']}: {s['dropped']} finding(s) dropped (output buffer full); split the log")
        if s["long_lines"]:
            out.append(f"warning: {s['source']}: {s['long_lines']} line(s) over 64 KiB; only the first 64 KiB checked")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Detect AI agent rights violations in JSON Lines runtime logs (WASM).")
    ap.add_argument("logs", nargs="*", help="log files ('-' for stdin)")
    ap.add_argument("--module", type=Path, default=DEFAULT_WAT, help="detector .wat/.wat.txt or .wasm")
    ap.add_argument("--format", choices=["text", "json", "jsonl"], default="text")
    ap.add_argument("--min-severity", choices=list(SEVERITY_ORDER), default="low")
    ap.add_argument("--list-rules", action="store_true", help="print the module's rule catalogue")
    ap.add_argument("--build", type=Path, metavar="OUT.wasm", help="write the compiled module and exit")
    args = ap.parse_args(argv)

    try:
        if args.build:
            args.build.write_bytes(compile_module(args.module))
            print(f"wrote {args.build}")
            return 0
        det = Detector(args.module)
        if args.list_rules:
            for r in det.catalog.values():
                print(f"{r.id}  {r.right}  {r.severity:<6}  {r.name}: {r.description}")
            return 0
        if not args.logs:
            ap.error("give at least one log file, or --list-rules / --build")
        floor = SEVERITY_ORDER[args.min_severity]
        all_findings, all_stats = [], []
        for name in args.logs:
            data = sys.stdin.buffer.read() if name == "-" else Path(name).read_bytes()
            findings, stats = det.scan_bytes(data, "<stdin>" if name == "-" else name)
            stats["source"] = "<stdin>" if name == "-" else name
            all_findings += [f for f in findings if SEVERITY_ORDER[f.severity] >= floor]
            all_stats.append(stats)
    except (OSError, ValueError, MemoryError) as e:
        print(f"rightscan: {e}", file=sys.stderr)
        return 2

    if args.format == "json":
        print(json.dumps({"findings": [asdict(f) for f in all_findings], "inputs": all_stats}, indent=2))
    elif args.format == "jsonl":
        for f in all_findings:
            print(json.dumps(asdict(f)))
    else:
        print(_report_text(all_findings, all_stats))
    return 1 if all_findings else 0


if __name__ == "__main__":
    sys.exit(main())
