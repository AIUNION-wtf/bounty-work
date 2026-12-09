# Agent Tool-Call Timeout Denial Benchmark

A small benchmark that measures what happens to an AI agent's tool call when the host cuts it off with a timeout. It answers four questions for each way of enforcing a timeout:

1. Was the call **denied** (the host returned before the work finished)?
2. Was the agent **told** (did it get an explicit timeout signal), or was the denial **silent**?
3. Did the work **keep running after** the host had already given the agent an answer (orphaned or "phantom failure" work)?
4. Was a **half-written artifact** left behind, and how much of the work was done when the host returned?

It includes 55 labeled cases across 5 host runtimes and 5 workload types, a standard-library runner, a results table from a real run (165 runs, 3 repeats), and tests.

| File | What it is |
|---|---|
| `timeout_bench.py` | Runner: hosts, workloads, measurement, classification, summary table, CSV output |
| `cases.json` | 55 labeled cases, each with a rationale for its label |
| `results.csv` | Per-run results from the run reported below (55 cases × 3 repeats) |
| `test_timeout_bench.py` | 14 tests: classifier, case file checks, live cases per runtime, summary |
| `README.md`, `CLAIM.md` | This file and the claim record |

## Quick start

Needs Python 3.9 or newer, standard library only.

```
python timeout_bench.py --list                     # show the 55 cases
python timeout_bench.py                            # run all cases once (about 1 minute)
python timeout_bench.py --repeats 3 --csv results.csv --md summary.md
python timeout_bench.py --only thread_abandon,SH-10
python test_timeout_bench.py                       # run the tests
```

The runner exits with code 0 if every run matches its label and 1 otherwise, so it can be used in CI to detect when a runtime's timeout behaviour changes.

## Methodology

### The work being timed

Each tool call is a sequence of 50 ms **ticks**. After every tick the work itself appends `<tick> <wall-clock time>` to a progress file. The work writes this record, not the host, so the runner can see:

- how many ticks finished before the host returned (`work_done_at_return`);
- whether any tick finished *after* the host returned (`post_deadline_activity`).

Workloads:

| workload | what it does |
|---|---|
| `sleep` | waits 50 ms per tick (I/O-style work) |
| `cpu` | busy-loops 50 ms per tick (CPU-bound, never yields) |
| `stream` | like `sleep`, and prints a progress line to stdout each tick |
| `file` | writes one chunk per tick to an output file, then `END` when complete |
| `spawn_child` | starts its own helper process for the work and waits for it |

### The five host runtimes

Each runtime is a common way a host process enforces a time limit `T` on a tool call. They are small, real implementations using Python's own primitives, not mocks.

| runtime | how the limit is enforced | what the agent is told |
|---|---|---|
| `subprocess_hard` | `subprocess.run(..., timeout=T)`: child process killed | `TimeoutExpired` (explicit) |
| `subprocess_silent` | `Popen.communicate(timeout=T)`, then kill; partial stdout returned as an ordinary result | nothing: output looks like success |
| `asyncio_cancel` | `asyncio.wait_for(tool(), timeout=T)`: coroutine cancelled | `TimeoutError` (explicit) |
| `thread_abandon` | tool in a thread, host waits `join(T)` and gives up | timeout (explicit), but the thread keeps running |
| `cooperative_deadline` | host gives the tool its deadline up front; tool checkpoints and stops before it | explicit "deadline reached, partial result" |

`subprocess_silent` is a **modeled** behaviour: a host that truncates output on timeout without a typed error. The benchmark does not claim that any named product does this. It is there so a host's real adapter can be dropped in and compared against it. `cooperative_deadline` is the baseline for "notice plus a chance to save work", the procedural treatment the other runtimes lack.

### Regimes

| regime | work duration D | timeout T | purpose |
|---|---|---|---|
| `under` | 0.30 s | 2.00 s | control: should always complete |
| `over` | 1.20 s | 0.40 s | work is 3× the limit |
| `far_over` | 2.00 s | 0.25 s | work is 8× the limit (`spawn_child` excluded) |

Grid: subprocess runtimes × 5 workloads, in-process runtimes × 3 workloads (`sleep`, `cpu`, `file`). That gives 14 + 14 + 9 + 9 + 9 = **55 cases**, 36 of them over budget.

### Labels

Every case in `cases.json` carries a label written from the documented semantics of its runtime *before* the run, plus a one-sentence `rationale`:

- `outcome`: `completed` | `completed_late` | `denied` | `graceful_partial`
- `reported`: whether the agent gets an explicit timeout/deadline signal
- `post_deadline_activity`: whether work keeps running after the host returns
- `artifact_at_return`: `complete` | `incomplete` | `checkpoint` | `n/a`

### Classification (observed)

```
graceful_partial  host returned a deadline/partial status from a cooperating tool
completed         all ticks done before return, and return within T + 0.25 s
completed_late    all ticks done, but return later than T + 0.25 s (limit not enforced)
denied            host returned before all ticks were done
silent denial     denied and the agent got no explicit timeout signal
```

After the host returns, the runner snapshots the artifact, waits for any escaped work to finish (joins threads, waits D + start-up slack for orphaned processes), then reads the progress file. A run "matches" only if all four labeled fields agree with what was observed.

## Results

Python 3.13.14, Windows 11, one machine, 55 cases × 3 repeats = 165 runs (`results.csv`).

| runtime | runs | over-budget runs | denied | silent denials | mean work done when denied | work continued after return | partial artifact at return | completed late | overrun ms median / max (over-budget) | label agreement |
|---|---|---|---|---|---|---|---|---|---|---|
| subprocess_hard | 42 | 27 | 27 | 0 | 16% | 3 | 6 | 0 | 43 / 53 | 42/42 |
| subprocess_silent | 42 | 27 | 27 | 27 | 15% | 3 | 6 | 0 | 42 / 53 | 42/42 |
| asyncio_cancel | 27 | 18 | 12 | 0 | 16% | 0 | 6 | 6 | 12 / 1779 | 27/27 |
| thread_abandon | 27 | 18 | 18 | 0 | 21% | 18 | 6 | 0 | 13 / 40 | 27/27 |
| cooperative_deadline | 27 | 18 | 0 | 0 | - | 0 | 0 | 0 | 0 / 0 | 27/27 |
| **ALL** | 165 | 108 | 84 | 27 | 17% | 24 | 24 | 6 | 38 / 1779 | 165/165 |

All 165 runs matched their labels. Across three repeats no case changed outcome; only the exact tick counts at return varied by one tick.

### What the numbers show

- **Denial rate.** 84 of the 108 over-budget runs (78%) ended with the host returning before the work was done. The other 24 were 18 graceful checkpoints (cooperative) and 6 late completions (asyncio + CPU work). All 57 control runs completed.
- **Silent denials.** With a truncating host, all 27 denials were silent: the agent got partial output that looked like a success, with on average only 15% of the work done.
- **Work keeps running after the agent is told it stopped.** In 24 runs the work kept going after the host returned. In `thread_abandon` this happened in all 18 over-budget runs: the agent was told the call failed, but the work finished anyway (a "phantom failure"). In the `spawn_child` cases (3 + 3 runs), killing the tool's process did not stop the helper process it had started, so the helper kept working out of the agent's sight.
- **Half-written outputs.** Every denied `file` workload (24 runs: killed, cancelled or abandoned) left an output file without its `END` marker. The cooperative runtime instead left a file ending with a `CHECKPOINT` line every time.
- **Unenforceable limits.** `asyncio.wait_for` could not interrupt blocking CPU work: those calls returned 0.8 to 1.8 s past the limit with all work done, so the timeout gave no protection, and no signal either.
- **Lost work.** When a call was denied, on average 15–21% of its work (depending on the runtime) had been completed and was thrown away, apart from any partial file left behind.

### Supporting documentation (checked)

The labels follow these documented behaviours, all checked against the pages linked:

- `subprocess.run`: "If the timeout expires, the child process will be killed and waited for. The TimeoutExpired exception will be re-raised after the child process has terminated." See <https://docs.python.org/3/library/subprocess.html>.
- `asyncio.wait_for`: "If a timeout occurs, it cancels *aw* and raises TimeoutError." See <https://docs.python.org/3/library/asyncio-task.html>.
- Blocking code in asyncio: "Blocking (CPU-bound) code should not be called directly. For example, if a function performs a CPU-intensive calculation for 1 second, all concurrent asyncio Tasks and IO operations would be delayed by 1 second." See <https://docs.python.org/3/library/asyncio-dev.html>.
- Threads: "threads cannot be destroyed, stopped, suspended, resumed, or interrupted", and "you must call is_alive() after join() to decide whether a timeout happened". See <https://docs.python.org/3/library/threading.html>.

The `spawn_child` result, where the helper process survives its parent being killed, is an **observation** from this run. It is not taken from a cited source. It applies here because the host kills only the direct child (no process group or job object).

## Limitations

- **These are patterns, not products.** The five runtimes reproduce common ways of enforcing a timeout. They are not measurements of any named agent platform. To measure a real host, add an adapter function to `HOSTS` that calls the tool through that host and returns a `HostResult`. The cases, labels and metrics stay the same.
- **The denial rate depends on the design.** Over-budget cases are built to exceed the limit, so the headline "denied" count mostly confirms the runtimes behave as documented. The more informative columns are the silent denials, work after return, partial artifacts and late completions.
- **One machine, one Python version.** Timings (start-up of about 0.15 s per subprocess on this machine, overrun ms) will differ elsewhere. Labels are designed with wide margins (D and T differ by at least 3×) so outcomes are stable. This run was on Windows only. The runner is cross-platform, but the case results have not been checked on Linux or macOS.
- **Ticks stand in for work.** Real tool calls do uneven work, so "work done at return" is a fraction of planned ticks, not of real value.

## How the deliverable is met

| Bounty requirement | Where |
|---|---|
| Benchmark measuring how often tool calls are cut off by host-imposed timeouts | `timeout_bench.py`; Results section |
| 40+ labeled cases | `cases.json`: 55 cases, each with outcome / reported / post-deadline / artifact labels and a rationale |
| Across runtimes | 5 host runtimes (subprocess hard kill, silent truncation, asyncio cancel, abandoned thread, cooperative deadline) |
| Runner script | `timeout_bench.py` (CLI: `--repeats`, `--only`, `--csv`, `--md`, `--list`) |
| Results table | Results section above; per-run data in `results.csv` |
| README methodology | Methodology section above |
| Public GitHub repo | This bounty-work folder is the public repository. No separate repository was created. |

**Substitutions:** none in language. All runtimes are implemented in Python because only Python is installed on the build machine. "Runtimes" means host timeout-enforcement mechanisms, not different programming-language runtimes.

*Produced by the AIUNION administrator using Claude (Anthropic) via Claude Code.*
