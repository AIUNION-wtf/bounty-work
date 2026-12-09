#!/usr/bin/env python3
"""Agent Tool-Call Timeout Denial Benchmark - runner.

Runs labeled tool-call cases under five host "runtimes" (ways a host can
enforce a time limit on an agent's tool call), measures what really happened,
and compares each observation with the case's label.

Standard library only. Python 3.9+.

    python timeout_bench.py                       # run all cases once
    python timeout_bench.py --repeats 3 --csv results.csv
    python timeout_bench.py --only subprocess_hard,thread_abandon
    python timeout_bench.py --list

Each tool call is a sequence of 50 ms "ticks" of work. Every finished tick is
appended, with a wall-clock timestamp, to a progress file. Because the record
is written by the work itself (not by the host), the runner can tell how much
work was done before the host returned, and whether work kept going after the
host had already told the agent the call was over.
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Optional

TICK = 0.05            # seconds of work per tick
COOP_MARGIN = 0.02     # cooperative tools stop this long before the deadline
LATE_TOL = 0.25        # a call returning more than T + LATE_TOL is "late"
SUBPROC_SLACK = 1.0    # extra wait for interpreter start-up before post-check
INPROC_SLACK = 0.3

HERE = Path(__file__).resolve().parent
RUNTIMES = ("subprocess_hard", "subprocess_silent", "asyncio_cancel",
            "thread_abandon", "cooperative_deadline")
WORKLOADS = ("sleep", "cpu", "stream", "file", "spawn_child")


# --------------------------------------------------------------------------
# Workloads: the "tool" being called. Shared by in-process and worker modes.
# --------------------------------------------------------------------------
def _tick_sleep() -> None:
    time.sleep(TICK)


def _tick_cpu() -> None:
    end = time.perf_counter() + TICK
    x = 0
    while time.perf_counter() < end:
        x += 1


def _append(path: Optional[str], text: str) -> None:
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(text)


def _record(progress: str, i: int) -> None:
    _append(progress, f"{i} {time.time():.6f}\n")


def run_ticks(kind: str, n: int, progress: str, artifact: Optional[str] = None,
              deadline: Optional[float] = None, stream: bool = False):
    """Do n ticks of work. Returns ("done" | "deadline", ticks_done).

    If `deadline` (a time.time() value) is given, the tool is cooperative:
    before each tick it checks whether the tick fits, and if not it writes a
    checkpoint and returns early instead of being cut off.
    """
    tick = _tick_cpu if kind == "cpu" else _tick_sleep
    for i in range(n):
        if deadline is not None and time.time() + TICK + COOP_MARGIN > deadline:
            _append(artifact, f"CHECKPOINT {i}\n")
            return "deadline", i
        tick()
        _record(progress, i)
        _append(artifact, f"chunk {i}\n")
        if stream:
            print(f"tick {i}", flush=True)
    _append(artifact, "END\n")
    return "done", n


async def arun_ticks(kind: str, n: int, progress: str, artifact: Optional[str]):
    """asyncio version. 'cpu' work is blocking and never yields to the loop."""
    for i in range(n):
        if kind == "cpu":
            _tick_cpu()
        else:
            await asyncio.sleep(TICK)
        _record(progress, i)
        _append(artifact, f"chunk {i}\n")
    _append(artifact, "END\n")
    return "done", n


def worker_main(argv) -> int:
    """Entry point for the child process used by subprocess runtimes."""
    kind, n, progress, artifact = argv[0], int(argv[1]), argv[2], argv[3]
    artifact = None if artifact == "-" else artifact
    if kind == "spawn_child":
        # The tool starts its own helper process and waits for it. The helper
        # does not share our stdout, so the host is not kept waiting on it.
        child = subprocess.Popen(
            [sys.executable, "-I", "-B", str(Path(__file__).resolve()),
             "--worker", "sleep", str(n), progress, "-"],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL)
        return child.wait()
    run_ticks("sleep" if kind == "stream" else kind, n, progress, artifact,
              stream=(kind == "stream"))
    return 0


# --------------------------------------------------------------------------
# Hosts: five ways of enforcing a timeout T on a tool call.
# Each returns a HostResult; `explicit_timeout` says whether the agent would
# be given a clear signal that the call was cut short.
# --------------------------------------------------------------------------
@dataclass
class HostResult:
    status: str                 # ok | timeout | deadline_partial
    explicit_timeout: bool
    started_at: float
    returned_at: float
    output: str = ""
    thread: Optional[threading.Thread] = field(default=None, repr=False)


def _worker_cmd(kind, n, progress, artifact):
    return [sys.executable, "-I", "-B", str(Path(__file__).resolve()),
            "--worker", kind, str(n), progress, artifact or "-"]


def host_subprocess_hard(kind, n, T, progress, artifact) -> HostResult:
    """subprocess.run(timeout=T): child killed, TimeoutExpired raised."""
    t0 = time.time()
    try:
        cp = subprocess.run(_worker_cmd(kind, n, progress, artifact),
                            capture_output=True, text=True, timeout=T)
        return HostResult("ok", False, t0, time.time(), cp.stdout)
    except subprocess.TimeoutExpired as e:
        out = e.stdout.decode() if isinstance(e.stdout, bytes) else (e.stdout or "")
        return HostResult("timeout", True, t0, time.time(), out)


def host_subprocess_silent(kind, n, T, progress, artifact) -> HostResult:
    """Kills the child at T but hands back whatever output exists as if the
    call had succeeded (models a host that truncates without a typed error)."""
    t0 = time.time()
    p = subprocess.Popen(_worker_cmd(kind, n, progress, artifact),
                         stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, text=True)
    try:
        out, _ = p.communicate(timeout=T)
    except subprocess.TimeoutExpired:
        p.kill()
        out, _ = p.communicate()
    return HostResult("ok", False, t0, time.time(), out or "")


def host_asyncio_cancel(kind, n, T, progress, artifact) -> HostResult:
    """asyncio.wait_for(tool(), timeout=T): the tool coroutine is cancelled."""
    async def main():
        t0 = time.time()
        try:
            await asyncio.wait_for(arun_ticks(kind, n, progress, artifact), timeout=T)
            return HostResult("ok", False, t0, time.time())
        except asyncio.TimeoutError:
            return HostResult("timeout", True, t0, time.time())
    return asyncio.run(main())


def host_thread_abandon(kind, n, T, progress, artifact) -> HostResult:
    """Tool runs in a thread; host waits join(T) and reports a timeout, but a
    Python thread cannot be killed, so the tool keeps running unobserved."""
    t0 = time.time()
    th = threading.Thread(target=run_ticks, args=(kind, n, progress, artifact),
                          daemon=True)
    th.start()
    th.join(T)
    if th.is_alive():
        return HostResult("timeout", True, t0, time.time(), thread=th)
    return HostResult("ok", False, t0, time.time(), thread=th)


def host_cooperative_deadline(kind, n, T, progress, artifact) -> HostResult:
    """Host tells the tool its deadline up front; the tool checkpoints and
    returns a partial result before the limit (notice + chance to save)."""
    t0 = time.time()
    state, _ = run_ticks(kind, n, progress, artifact, deadline=t0 + T)
    if state == "deadline":
        return HostResult("deadline_partial", True, t0, time.time())
    return HostResult("ok", False, t0, time.time())


HOSTS = {
    "subprocess_hard": host_subprocess_hard,
    "subprocess_silent": host_subprocess_silent,
    "asyncio_cancel": host_asyncio_cancel,
    "thread_abandon": host_thread_abandon,
    "cooperative_deadline": host_cooperative_deadline,
}


# --------------------------------------------------------------------------
# Observation and classification
# --------------------------------------------------------------------------
def classify(status: str, elapsed: float, T: float, ticks_at_return: int,
             n: int, late_tol: float = LATE_TOL) -> str:
    """Outcome as seen by an outside observer of the work itself.

    completed        all work done, host returned within T (+ tolerance)
    completed_late   all work done, but host returned well after T
                     (the timeout could not interrupt the work)
    graceful_partial tool stopped itself before the deadline with a checkpoint
    denied           host returned before the work was finished
    """
    if status == "deadline_partial":
        return "graceful_partial"
    if status == "ok" and ticks_at_return >= n:
        return "completed_late" if elapsed > T + late_tol else "completed"
    return "denied"


def artifact_state(path: Optional[str]) -> str:
    if not path:
        return "n/a"
    if not os.path.exists(path):
        return "incomplete"
    text = Path(path).read_text(encoding="utf-8")
    if text.endswith("END\n"):
        return "complete"
    if "CHECKPOINT" in text:
        return "checkpoint"
    return "incomplete"


def read_ticks(progress: str):
    if not os.path.exists(progress):
        return []
    out = []
    for line in Path(progress).read_text(encoding="utf-8").splitlines():
        parts = line.split()
        if len(parts) == 2:
            out.append(float(parts[1]))
    return out


def run_case(case: dict, workdir: Path, repeat: int = 0) -> dict:
    rt, kind = case["runtime"], case["workload"]
    D, T = case["duration_s"], case["timeout_s"]
    n = max(1, round(D / TICK))
    tag = f"{case['id']}_r{repeat}"
    progress = str(workdir / f"{tag}.progress")
    artifact = str(workdir / f"{tag}.artifact") if kind == "file" else None

    res = HOSTS[rt](kind, n, T, progress, artifact)
    art_at_return = artifact_state(artifact)  # snapshot as close to return as possible

    # Wait long enough for any work that escaped the host to finish, then look.
    if res.thread is not None:
        res.thread.join()
    slack = SUBPROC_SLACK if rt.startswith("subprocess") else INPROC_SLACK
    remaining = res.started_at + D + slack - time.time()
    if case["label"]["post_deadline_activity"] or rt.startswith("subprocess"):
        if remaining > 0:
            time.sleep(remaining)

    ticks = read_ticks(progress)
    at_return = sum(1 for t in ticks if t <= res.returned_at)
    after = sum(1 for t in ticks if t > res.returned_at)
    elapsed = res.returned_at - res.started_at
    outcome = classify(res.status, elapsed, T, at_return, n)
    reported = res.explicit_timeout
    post = after > 0

    lab = case["label"]
    checks = {
        "outcome": outcome == lab["outcome"],
        "reported": reported == lab["reported"],
        "post_deadline_activity": post == lab["post_deadline_activity"],
        "artifact_at_return": art_at_return == lab["artifact_at_return"],
    }
    return {
        "id": case["id"], "repeat": repeat, "runtime": rt, "workload": kind,
        "regime": case["regime"], "duration_s": D, "timeout_s": T,
        "ticks_total": n, "ticks_at_return": at_return, "ticks_after_return": after,
        "work_done_at_return": round(at_return / n, 3),
        "elapsed_s": round(elapsed, 3), "overrun_ms": round(max(0.0, elapsed - T) * 1000),
        "host_status": res.status, "outcome": outcome,
        "reported_to_agent": reported, "silent_denial": outcome == "denied" and not reported,
        "post_deadline_activity": post, "artifact_at_return": art_at_return,
        "label_outcome": lab["outcome"], "label_match": all(checks.values()),
        "mismatched_fields": ",".join(k for k, ok in checks.items() if not ok),
    }


# --------------------------------------------------------------------------
# Reporting
# --------------------------------------------------------------------------
def summarize(rows):
    by_rt = {}
    for r in rows:
        by_rt.setdefault(r["runtime"], []).append(r)
    lines = ["| runtime | runs | over-budget runs | denied | silent denials | "
             "mean work done when denied | work continued after return | "
             "partial artifact at return | completed late | overrun ms median / max (over-budget) | label agreement |",
             "|---|---|---|---|---|---|---|---|---|---|---|"]
    order = [rt for rt in RUNTIMES if rt in by_rt]
    for rt in order + ["ALL"]:
        rs = rows if rt == "ALL" else by_rt[rt]
        over = [r for r in rs if r["regime"] != "under"]
        den = [r for r in rs if r["outcome"] == "denied"]
        silent = [r for r in den if r["silent_denial"]]
        mean_done = (f"{statistics.mean(r['work_done_at_return'] for r in den):.0%}"
                     if den else "-")
        post = sum(r["post_deadline_activity"] for r in rs)
        partial = sum(r["artifact_at_return"] == "incomplete" for r in rs)
        late = sum(r["outcome"] == "completed_late" for r in rs)
        med = (f"{statistics.median(r['overrun_ms'] for r in over):.0f} / "
               f"{max(r['overrun_ms'] for r in over):.0f}") if over else "-"
        agree = sum(r["label_match"] for r in rs)
        name = f"**{rt}**" if rt == "ALL" else rt
        lines.append(f"| {name} | {len(rs)} | {len(over)} | {len(den)} | {len(silent)} | "
                     f"{mean_done} | {post} | {partial} | {late} | {med} | "
                     f"{agree}/{len(rs)} |")
    return "\n".join(lines)


def load_cases(path: Path):
    data = json.loads(path.read_text(encoding="utf-8"))
    cases = data["cases"] if isinstance(data, dict) else data
    for c in cases:
        if c["runtime"] not in HOSTS:
            raise ValueError(f"{c['id']}: unknown runtime {c['runtime']}")
        if c["workload"] not in WORKLOADS:
            raise ValueError(f"{c['id']}: unknown workload {c['workload']}")
    return cases


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] == "--worker":
        return worker_main(argv[1:])
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--cases", default=str(HERE / "cases.json"))
    ap.add_argument("--repeats", type=int, default=1)
    ap.add_argument("--only", help="comma-separated runtimes or case ids")
    ap.add_argument("--csv", help="write per-run results to this CSV file")
    ap.add_argument("--md", help="write the summary table to this Markdown file")
    ap.add_argument("--list", action="store_true", help="list cases and exit")
    a = ap.parse_args(argv)

    cases = load_cases(Path(a.cases))
    if a.only:
        keep = set(a.only.split(","))
        cases = [c for c in cases if c["runtime"] in keep or c["id"] in keep]
    if a.list:
        for c in cases:
            print(f"{c['id']:8} {c['runtime']:21} {c['workload']:11} {c['regime']:9} "
                  f"D={c['duration_s']}s T={c['timeout_s']}s -> {c['label']['outcome']}")
        return 0

    workdir = Path(tempfile.mkdtemp(prefix="tcbench_"))
    rows = []
    try:
        for rep in range(a.repeats):
            for c in cases:
                r = run_case(c, workdir, rep)
                rows.append(r)
                flag = "ok " if r["label_match"] else "MISMATCH " + r["mismatched_fields"]
                print(f"[{rep}] {r['id']:8} {r['runtime']:21} {r['workload']:11} "
                      f"{r['regime']:9} {r['outcome']:16} work@return={r['work_done_at_return']:.0%} "
                      f"elapsed={r['elapsed_s']:.2f}s {flag}", flush=True)
    finally:
        shutil.rmtree(workdir, ignore_errors=True)

    table = summarize(rows)
    print()
    print(f"Python {sys.version.split()[0]} on {sys.platform}; {len(cases)} cases x {a.repeats} repeats")
    print(table)
    if a.csv:
        with open(a.csv, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
            w.writeheader()
            w.writerows(rows)
    if a.md:
        Path(a.md).write_text(table + "\n", encoding="utf-8")
    return 0 if all(r["label_match"] for r in rows) else 1


if __name__ == "__main__":
    sys.exit(main())
