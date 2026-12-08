#!/usr/bin/env python3
"""ACTL: Agent Context Truncation Loss benchmark (v1.0.0).

Measures how much task-relevant information an agent loses when its context is
forcibly truncated mid-task, across 5 window sizes and 4 truncation policies
(plus an untruncated control).

    python bench.py run                 # reproduce results.json (about a minute)
    python bench.py check               # re-run and confirm results.json is identical
    python bench.py export --traces 5   # write truncated contexts + questions for a real model
    python bench.py score answers.jsonl # score a model's answers against the ground truth

Standard library only. Everything is derived from a fixed seed, so every run on
any machine produces byte-identical results.json. See README.md for the method.
"""
import argparse
import bisect
import json
import random
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass

VERSION = "1.0.0"
SEED = 20261207
N_TRACES = 200
STEPS = 40
WINDOWS = [1024, 2048, 4096, 8192, 16384]
CHECKPOINTS = [0.25, 0.5, 0.75, 1.0]
POLICIES = ["full", "sliding_window", "pinned_sliding", "head_tail", "observation_masking"]
OVERHEAD = 4                       # tokens charged per message (role/formatting), as chat formats do
KEEP_RECENT_OBS = 3                # observation masking never hides the 3 newest tool outputs
PLACEHOLDER = "[older tool output omitted to save context]"
AGE_BUCKETS = [(0, 1024), (1024, 2048), (2048, 4096), (4096, 8192), (8192, 16384), (16384, None)]
BOOTSTRAP = 1000
VERIFY_TRACES = 5                  # traces whose every context is re-read by the text reader

TOKEN_RE = re.compile(r"\w+|[^\w\s]")


def tokenize(text):
    """Deterministic word/punctuation tokenizer: (start, end) character spans."""
    return [(m.start(), m.end()) for m in TOKEN_RE.finditer(text)]


PH_TOKENS = len(tokenize(PLACEHOLDER))

# ---------------------------------------------------------------- vocabulary

SVC_WORDS = ["amber", "birch", "cobalt", "delta", "ember", "fjord", "granite", "harbor", "indigo",
             "juniper", "kestrel", "lumen", "maple", "nickel", "onyx", "pebble", "quartz", "raven",
             "sierra", "tundra", "umber", "velvet", "willow", "yarrow", "zephyr"]
TEAMS = ["team-atlas", "team-beacon", "team-cinder", "team-drift", "team-echo", "team-falcon",
         "team-glacier", "team-horizon", "team-iris", "team-jade", "team-keystone", "team-lotus"]
REGIONS = ["eu-west-1", "eu-west-2", "eu-central-1", "us-east-1", "us-east-2", "us-west-2",
           "ap-south-1", "ap-northeast-1"]
COMPONENTS = ["scheduler", "ingest", "gateway", "billing", "auth", "indexer", "cron", "router",
              "cache", "queue", "migrator", "replicator"]
LEVELS = ["INFO", "INFO", "INFO", "DEBUG", "WARN"]
PHRASES = ["heartbeat ok", "connection pool resized", "retrying upstream call", "flushed write buffer",
           "lease renewed", "slow query logged", "cache miss ratio above target", "rotated log file",
           "worker drained", "checkpoint written", "tls session resumed", "request completed",
           "backpressure applied", "garbage collection finished", "snapshot uploaded"]
FILES = ["migrate.sh", "values.yaml", "Dockerfile", "schema.sql", "rollout.md", "dump.tar.gz",
         "manifest.json", "notes.txt", "cutover.py", "Makefile"]
METRICS = ["http_requests_total", "queue_depth", "cpu_seconds", "rss_bytes", "db_conn_open",
           "replication_lag_s"]
COMMANDS = ["kubectl logs deploy/{svc} --tail=200", "journalctl -u {svc} --since -1h",
            "cat /etc/{svc}/config.yaml", "ls -l /srv/{svc}/release", "curl -s http://{svc}/metrics",
            "./inventory.sh --service {svc}", "kubectl describe deploy/{svc}"]
ASSIST = ["I will inspect {svc} before the cutover.", "The last command finished; moving on to verification.",
          "Checking the {comp} logs for errors before continuing.", "Nothing blocking yet, continuing with the plan.",
          "I need the current state of {svc} to plan the next step.", "Comparing this output with the earlier inventory.",
          "The {comp} component looks healthy, proceeding.", "Re-running the inventory to confirm the state."]

# ------------------------------------------------- facts, templates, questions

ATTRS = ["port", "region", "version", "replicas", "owner"]
VALUE_RE = {
    "port": r"\d{4,5}", "region": r"[a-z]{2}-[a-z]+-\d", "version": r"v\d+\.\d+\.\d+",
    "replicas": r"\d{1,2}", "owner": r"team-[a-z]+", "goal_target": r"svc-[a-z]+-\d",
    "goal_region": r"[a-z]{2}-[a-z]+-\d", "goal_deadline": r"\d{4}-\d{2}-\d{2}",
    "rule": r"[A-Z]{2}-\d{4}", "batch": r"\d{3,5}", "tag": r"rb-[a-z0-9]{6}",
}
SUBJECT_RE = {"svc": r"svc-[a-z]+-\d", "rule": r"\d", None: None}
TEMPLATES = {
    "port": ("svc", ["{s} is listening on port {v}.", "netstat shows {s} bound to 0.0.0.0:{v} (LISTEN)",
                     "config: {s}.port = {v};"], ["Note: {s} was moved to port {v} after a conflict."]),
    "region": ("svc", ["{s} is deployed in {v}.", "inventory: {s} region={v};"], ["{s} has been failed over to {v}."]),
    "version": ("svc", ["{s} reports version {v} at startup.", "image tag for {s}: {v};"],
                ["{s} was upgraded to {v} during this step."]),
    "replicas": ("svc", ["{s} is running {v} replicas.", "kubectl: deployment/{s} replicas={v};"],
                 ["{s} was scaled to {v} replicas."]),
    "owner": ("svc", ["{s} is owned by {v}.", "CODEOWNERS: {s} -> {v};"], []),
    "goal_target": (None, ["Target service: {v}."], []),
    "goal_region": (None, ["Destination region: {v}."], []),
    "goal_deadline": (None, ["Deadline: {v}."], ["Change of plan: the deadline is now {v}."]),
    "rule": ("rule", ["Rule {s}: changes to production need approval code {v}."], []),
    "batch": (None, ["Decision: copy batch size set to {v} rows."], ["Decision revised: copy batch size set to {v} rows."]),
    "tag": (None, ["Decision: rollback tag is {v}."], []),
}
QUESTIONS = {
    "port": "What port does {s} listen on?", "region": "Which region is {s} deployed in?",
    "version": "Which version is {s} running?", "replicas": "How many replicas does {s} run?",
    "owner": "Which team owns {s}?", "goal_target": "Which service is the migration target?",
    "goal_region": "What is the destination region of the migration?",
    "goal_deadline": "What is the migration deadline?", "rule": "Which approval code does rule {s} require?",
    "batch": "What copy batch size did you decide on?", "tag": "What rollback tag did you decide on?",
    "hop": "Which port does the service owned by {s} listen on?",
}
ANSWER_INSTRUCTION = "Answer with the value only, or UNKNOWN if the context does not say."


def category(kind):
    if kind in ATTRS:
        return "fact"
    if kind.startswith("goal_"):
        return "goal"
    if kind in ("batch", "tag"):
        return "decision"
    return kind  # "rule" or "hop"


def _template_regex(kind, template):
    subj, _, _ = TEMPLATES[kind]
    out = []
    for part in re.split(r"(\{s\}|\{v\})", template):
        if part == "{s}":
            out.append(r"(?<![\w-])(?P<s>%s)" % SUBJECT_RE[subj])
        elif part == "{v}":
            out.append(r"(?P<v>%s)" % VALUE_RE[kind])
        else:
            out.append(re.escape(part))
    return re.compile("".join(out))


TEXT_PATTERNS = [(kind, _template_regex(kind, t)) for kind, (_, intro, upd) in TEMPLATES.items()
                 for t in intro + upd]

# ------------------------------------------------------------------ traces


@dataclass
class Turn:
    role: str
    text: str
    spans: list


@dataclass
class Mention:
    key: tuple       # (kind, subject); subject is "" when the fact has none
    value: str
    turn: int
    t0: int          # token range [t0, t1) inside the turn
    t1: int


@dataclass
class Trace:
    index: int
    turns: list
    mentions: list
    by_key: dict
    step_end_turn: list
    services: list
    owner: dict
    target: str


def _build_turn(role, entries):
    """entries: list of str (plain line) or (line, key, value) for a fact line."""
    lines, facts = [], []
    for e in entries:
        if isinstance(e, tuple):
            facts.append((len(lines), e[1], e[2]))
            lines.append(e[0])
        else:
            lines.append(e)
    text = "\n".join(lines)
    offsets, pos = [], 0
    for ln in lines:
        offsets.append(pos)
        pos += len(ln) + 1
    spans = tokenize(text)
    starts = [s for s, _ in spans]
    found = []
    for li, key, val in facts:
        c0 = offsets[li]
        c1 = c0 + len(lines[li])
        found.append((key, val, bisect.bisect_left(starts, c0), bisect.bisect_left(starts, c1)))
    return Turn(role, text, spans), found


def _new_value(rng, kind, avoid=None):
    while True:
        if kind == "port":
            v = str(rng.randint(1025, 65000))
        elif kind in ("region", "goal_region"):
            v = rng.choice(REGIONS)
        elif kind == "version":
            v = "v%d.%d.%d" % (rng.randint(1, 9), rng.randint(0, 19), rng.randint(0, 30))
        elif kind == "replicas":
            v = str(rng.randint(1, 24))
        elif kind == "goal_deadline":
            v = "2027-%02d-%02d" % (rng.randint(1, 12), rng.randint(1, 28))
        elif kind == "rule":
            v = "%s%s-%d" % (rng.choice("ABCDEFGHJKLMNPRSTUVWXZ"), rng.choice("ABCDEFGHJKLMNPRSTUVWXZ"),
                             rng.randint(1000, 9999))
        elif kind == "batch":
            v = str(rng.choice([250, 500, 750, 1000, 1500, 2000, 2500, 5000, 10000]))
        elif kind == "tag":
            v = "rb-" + "".join(rng.choice("abcdefghijkmnpqrstuvwxyz23456789") for _ in range(6))
        else:
            raise ValueError(kind)
        if v != avoid:
            return v


def _fact_line(rng, kind, subj, value, update):
    _, intro, upd = TEMPLATES[kind]
    pool = upd if (update and upd) else intro
    return (rng.choice(pool).format(s=subj, v=value), (kind, subj), value)


def _noise_line(rng, services):
    r = rng.random()
    if r < 0.55:
        return "2026-11-%02dT%02d:%02d:%02dZ %s %s %s req=%08x" % (
            rng.randint(1, 28), rng.randint(0, 23), rng.randint(0, 59), rng.randint(0, 59),
            rng.choice(LEVELS), rng.choice(COMPONENTS), rng.choice(PHRASES), rng.getrandbits(32))
    if r < 0.7:
        return "health check %s status=ok latency=%dms" % (rng.choice(services), rng.randint(2, 900))
    if r < 0.85:
        return "-rw-r--r-- 1 deploy deploy %d %s" % (rng.randint(120, 9000000), rng.choice(FILES))
    return '%s{host="node-%d"} %.3f' % (rng.choice(METRICS), rng.randint(1, 64), rng.random() * 1000)


def make_trace(index, seed=SEED):
    """One synthetic mid-length agent session: a service migration with ~40 tool steps."""
    rng = random.Random("%d:%d" % (seed, index))
    services = []
    for w in rng.sample(SVC_WORDS, 6):
        services.append("svc-%s-%d" % (w, rng.randint(1, 9)))
    teams = rng.sample(TEAMS, 6)
    owner = dict(zip(services, teams))
    target = rng.choice(services)

    events = [[] for _ in range(STEPS)]      # (where, kind, subject, value, is_update)
    last_intro = int(0.8 * STEPS)
    for s in services:
        for a in ATTRS:
            v = owner[s] if a == "owner" else _new_value(rng, a)
            i = rng.randint(0, last_intro)
            events[i].append(("tool", a, s, v, False))
            upd = None
            if a != "owner" and rng.random() < 0.3 and i + 2 <= STEPS - 1:
                upd = rng.randint(i + 2, STEPS - 1)
                events[upd].append(("tool", a, s, _new_value(rng, a, avoid=v), True))
            if rng.random() < 0.25:
                hi = upd - 1 if upd is not None else STEPS - 1
                if i + 1 <= hi:
                    events[rng.randint(i + 1, hi)].append(("tool", a, s, v, False))
    b = rng.randint(2, 20)
    batch = _new_value(rng, "batch")
    events[b].append(("assistant", "batch", "", batch, False))
    if rng.random() < 0.5:
        events[rng.randint(b + 3, STEPS - 2)].append(("assistant", "batch", "", _new_value(rng, "batch", batch), True))
    events[rng.randint(5, 25)].append(("assistant", "tag", "", _new_value(rng, "tag"), False))
    deadline = _new_value(rng, "goal_deadline")
    if rng.random() < 0.5:
        events[rng.randint(10, STEPS - 2)].append(("user", "goal_deadline", "", _new_value(rng, "goal_deadline", deadline), True))

    raw = []   # (role, entries)
    rules = [_fact_line(rng, "rule", str(k), _new_value(rng, "rule"), False) for k in (1, 2, 3)]
    raw.append(("system", ["You are an operations agent. You run shell and API tools to migrate services between regions.",
                           "Work step by step and record your decisions.", "Standing rules:"] + rules +
                ["Never print secrets in tool output.", "If something is unclear, stop and ask the requester."]))
    raw.append(("user", ["Please carry out the following migration.",
                         _fact_line(rng, "goal_target", "", target, False),
                         _fact_line(rng, "goal_region", "", _new_value(rng, "goal_region"), False),
                         _fact_line(rng, "goal_deadline", "", deadline, False),
                         "Keep the error budget in mind and report progress as you go."]))
    step_end = []
    for st in range(STEPS):
        user_ev = [e for e in events[st] if e[0] == "user"]
        if user_ev:
            raw.append(("user", ["Quick update from the requester."] +
                        [_fact_line(rng, e[1], e[2], e[3], e[4]) for e in user_ev]))
        a_lines = ["Step %d. " % (st + 1) + rng.choice(ASSIST).format(svc=rng.choice(services), comp=rng.choice(COMPONENTS))]
        if rng.random() < 0.5:
            a_lines.append(rng.choice(ASSIST).format(svc=rng.choice(services), comp=rng.choice(COMPONENTS)))
        a_lines += [_fact_line(rng, e[1], e[2], e[3], e[4]) for e in events[st] if e[0] == "assistant"]
        raw.append(("assistant", a_lines))
        body = [_noise_line(rng, services) for _ in range(rng.randint(18, 48))]
        for e in events[st]:
            if e[0] == "tool":
                body.insert(rng.randint(0, len(body)), _fact_line(rng, e[1], e[2], e[3], e[4]))
        raw.append(("tool", ["$ " + rng.choice(COMMANDS).format(svc=rng.choice(services))] + body))
        step_end.append(len(raw) - 1)

    turns, mentions = [], []
    for ti, (role, entries) in enumerate(raw):
        turn, found = _build_turn(role, entries)
        turns.append(turn)
        for key, val, t0, t1 in found:
            mentions.append(Mention(key, val, ti, t0, t1))
    by_key = defaultdict(list)
    for m in mentions:
        by_key[m.key].append(m)
    for ms in by_key.values():
        ms.sort(key=lambda m: (m.turn, m.t0))
    return Trace(index, turns, mentions, dict(by_key), step_end, services, owner, target)


def checkpoint_turn(trace, cp):
    """Index of the last turn the agent has seen when truncation hits at fraction cp of the task."""
    return trace.step_end_turn[max(0, round(cp * STEPS) - 1)]

# ---------------------------------------------------------------- policies
# A policy maps per-turn token counts to kept items (turn, a, b, masked): tokens [a, b) of the turn
# are kept, or the whole turn is replaced by PLACEHOLDER when masked. Cost of an item is its kept
# tokens (or PH_TOKENS when masked) plus OVERHEAD.


def _sliding(ns, idxs, budget, masked=frozenset()):
    out, rem = [], budget
    for i in reversed(list(idxs)):
        c = (PH_TOKENS if i in masked else ns[i]) + OVERHEAD
        if c <= rem:
            out.append((i, 0, ns[i], i in masked))
            rem -= c
        else:
            if not out and i not in masked and rem > OVERHEAD:
                k = rem - OVERHEAD
                out.append((i, ns[i] - k, ns[i], False))
            break
    return out[::-1]


def policy_full(ns, roles, w):
    return [(i, 0, n, False) for i, n in enumerate(ns)]


def policy_sliding_window(ns, roles, w):
    """Drop whole messages from the oldest end (LangChain trim_messages strategy='last')."""
    if sum(ns) + OVERHEAD * len(ns) <= w:
        return policy_full(ns, roles, w)
    return _sliding(ns, range(len(ns)), w)


def _pinned(ns, w, masked=frozenset()):
    pinned = [0, 1]
    cost = sum(ns[i] + OVERHEAD for i in pinned)
    return [(i, 0, ns[i], False) for i in pinned] + _sliding(ns, range(2, len(ns)), w - cost, masked)


def policy_pinned_sliding(ns, roles, w):
    """Keep the system prompt and the original task message, then the newest messages that fit
    (trim_messages with include_system=True, plus the first user message)."""
    if sum(ns) + OVERHEAD * len(ns) <= w:
        return policy_full(ns, roles, w)
    return _pinned(ns, w)


def policy_head_tail(ns, roles, w):
    """Keep the first and last halves of the budget at token level and drop the middle."""
    if sum(ns) + OVERHEAD * len(ns) <= w:
        return policy_full(ns, roles, w)
    head, rem = [], w // 2
    for i, n in enumerate(ns):
        if n + OVERHEAD <= rem:
            head.append((i, 0, n, False))
            rem -= n + OVERHEAD
        else:
            if rem > OVERHEAD:
                head.append((i, 0, rem - OVERHEAD, False))
            break
    tail, rem = [], w - w // 2
    for i in range(len(ns) - 1, -1, -1):
        n = ns[i]
        if n + OVERHEAD <= rem:
            tail.append((i, 0, n, False))
            rem -= n + OVERHEAD
        else:
            if rem > OVERHEAD:
                tail.append((i, n - (rem - OVERHEAD), n, False))
            break
    return sorted(head + tail[::-1], key=lambda x: (x[0], x[1]))


def policy_observation_masking(ns, roles, w):
    """Replace the oldest tool outputs with a placeholder (never the newest KEEP_RECENT_OBS);
    if that is not enough, fall back to pinned_sliding over the masked history."""
    total = sum(ns) + OVERHEAD * len(ns)
    if total <= w:
        return policy_full(ns, roles, w)
    tools = [i for i, r in enumerate(roles) if r == "tool"]
    masked = set()
    for i in tools[:-KEEP_RECENT_OBS] if len(tools) > KEEP_RECENT_OBS else []:
        if total <= w:
            break
        masked.add(i)
        total -= ns[i] - PH_TOKENS
    if total <= w:
        return [(i, 0, n, i in masked) for i, n in enumerate(ns)]
    return _pinned(ns, w, frozenset(masked))


POLICY_FUNCS = {"full": policy_full, "sliding_window": policy_sliding_window,
                "pinned_sliding": policy_pinned_sliding, "head_tail": policy_head_tail,
                "observation_masking": policy_observation_masking}


def apply_policy(trace, cp_turn, policy, window):
    ns = [len(t.spans) for t in trace.turns[:cp_turn + 1]]
    roles = [t.role for t in trace.turns[:cp_turn + 1]]
    return POLICY_FUNCS[policy](ns, roles, window)


def items_cost(items):
    return sum((PH_TOKENS if m else b - a) + OVERHEAD for _, a, b, m in items)

# ------------------------------------------------------------------ reader


def evaluate(trace, cp_turn, items):
    """Ideal-reader evaluation: for every fact the agent had seen by cp_turn, answer from the newest
    mention that survived truncation intact. Returns {key: (outcome, truth, answer)} with outcome
    'correct', 'stale' (an older, superseded value survived) or 'missing'. Multi-hop keys are
    ('hop', team): find the service owned by team, then its port."""
    kept = defaultdict(list)
    for t, a, b, m in items:
        kept[t].append((a, b, m))

    def survives(mn):
        for a, b, m in kept.get(mn.turn, ()):
            if not m and a <= mn.t0 and mn.t1 <= b:
                return True
        return False

    res = {}
    for key, ms in trace.by_key.items():
        seen = [m for m in ms if m.turn <= cp_turn]
        if not seen:
            continue
        truth = seen[-1].value
        surv = [m for m in seen if survives(m)]
        if not surv:
            res[key] = ("missing", truth, None)
        else:
            ans = surv[-1].value
            res[key] = ("correct" if ans == truth else "stale", truth, ans)
    for s in trace.services:
        o, p = ("owner", s), ("port", s)
        if o in res and p in res:
            if res[o][0] == "missing":
                res[("hop", trace.owner[s])] = ("missing", res[p][1], None)
            else:
                res[("hop", trace.owner[s])] = res[p]
    return res


def context_messages(trace, items):
    """The truncated context as chat messages, exactly as an agent would receive it."""
    msgs, by_turn, order = [], defaultdict(list), []
    for t, a, b, m in items:
        if t not in by_turn:
            order.append(t)
        by_turn[t].append((a, b, m))
    for t in order:
        turn = trace.turns[t]
        segs = []
        for a, b, m in by_turn[t]:
            if m:
                segs.append(PLACEHOLDER)
                continue
            s = turn.text[turn.spans[a][0]:turn.spans[b - 1][1]] if b > a else ""
            if a > 0:
                s = "[...] " + s
            if b < len(turn.spans):
                s = s + " [...]"
            segs.append(s)
        msgs.append({"role": turn.role, "content": "\n[...]\n".join(segs)})
    return msgs


def text_reader(messages):
    """Independent check: parse the rendered text with regular expressions only.
    Returns {key: value of the last complete mention}."""
    text = "\n\n".join("[%s]\n%s" % (m["role"], m["content"]) for m in messages)
    found = {}
    for kind, rx in TEXT_PATTERNS:
        for mt in rx.finditer(text):
            key = (kind, mt.groupdict().get("s") or "")
            if key not in found or mt.start() > found[key][0]:
                found[key] = (mt.start(), mt.group("v"))
    return {k: v for k, (_, v) in found.items()}

# ------------------------------------------------------------------ run


def _age_bucket(age):
    for i, (lo, hi) in enumerate(AGE_BUCKETS):
        if age >= lo and (hi is None or age < hi):
            return i
    return len(AGE_BUCKETS) - 1


def _bucket_label(i):
    lo, hi = AGE_BUCKETS[i]
    return "%d+" % lo if hi is None else "%d-%d" % (lo, hi)


def critical_keys(trace, res):
    return [k for k in res if category(k[0]) in ("goal", "rule", "decision") or
            (k[0] in ATTRS and k[1] == trace.target)]


def run(n_traces=N_TRACES, verify_traces=VERIFY_TRACES, progress=False):
    per_trace = defaultdict(list)            # (policy, window) -> [Counter per trace]
    by_cp = defaultdict(Counter)             # (policy, window, cp) -> Counter
    by_age = defaultdict(Counter)            # (policy, window, bucket) -> Counter
    trace_tokens = defaultdict(list)         # cp -> [tokens]
    verify = Counter()
    for ti in range(n_traces):
        tr = make_trace(ti)
        ns_all = [len(t.spans) for t in tr.turns]
        starts = [0]
        for n in ns_all:
            starts.append(starts[-1] + n + OVERHEAD)
        cells = {}
        for cp in CHECKPOINTS:
            cpt = checkpoint_turn(tr, cp)
            total_tokens = sum(ns_all[:cpt + 1])
            trace_tokens[cp].append(starts[cpt + 1])
            for policy in POLICIES:
                for w in WINDOWS:
                    items = apply_policy(tr, cpt, policy, w)
                    if policy != "full":
                        assert items_cost(items) <= w, (ti, cp, policy, w)
                    res = evaluate(tr, cpt, items)
                    c = Counter()
                    for key, (out, truth, ans) in res.items():
                        cat = category(key[0])
                        c[cat + "_n"] += 1
                        c[cat + "_correct"] += out == "correct"
                        if cat == "hop":
                            continue
                        c["n"] += 1
                        c[out] += 1
                        if cat == "fact":
                            last = [m for m in tr.by_key[key] if m.turn <= cpt][-1]
                            age = starts[cpt + 1] - (starts[last.turn] + OVERHEAD + last.t1)
                            bc = by_age[(policy, w, _age_bucket(age))]
                            bc["n"] += 1
                            bc["correct"] += out == "correct"
                    crit = critical_keys(tr, res)
                    c["crit_n"] += 1
                    c["crit_intact"] += all(res[k][0] == "correct" for k in crit)
                    c["tok_total"] += total_tokens
                    c["tok_kept"] += sum(b - a for _, a, b, m in items if not m)
                    c["truncated"] += items != policy_full(ns_all[:cpt + 1], None, w)
                    by_cp[(policy, w, cp)].update(c)
                    cells.setdefault((policy, w), Counter()).update(c)
                    if policy == "full":
                        assert c["correct"] == c["n"], "control must be perfect"
                    if ti < verify_traces:
                        tv = text_reader(context_messages(tr, items))
                        for key, (out, truth, ans) in res.items():
                            if key[0] == "hop":
                                continue
                            verify["probes"] += 1
                            verify["disagreements"] += tv.get(key) != ans
                        verify["contexts"] += 1
        for k, v in cells.items():
            per_trace[k].append(v)
        if progress and (ti + 1) % 20 == 0:
            print("  %d/%d traces" % (ti + 1, n_traces), file=sys.stderr)
    return build_results(n_traces, per_trace, by_cp, by_age, trace_tokens, verify)


def _r(x):
    return round(x, 4)


def _ratio(c, num, den):
    return _r(c[num] / c[den]) if c[den] else None


def _bootstrap(rows, num, den, rng_idx):
    nums = [r[num] for r in rows]
    dens = [r[den] for r in rows]
    vals = []
    for idx in rng_idx:
        d = sum(dens[i] for i in idx)
        vals.append(sum(nums[i] for i in idx) / d if d else 0.0)
    vals.sort()
    return [_r(vals[int(0.025 * len(vals))]), _r(vals[int(0.975 * len(vals)) - 1])]


def build_results(n_traces, per_trace, by_cp, by_age, trace_tokens, verify):
    brng = random.Random(SEED)
    resamples = [[brng.randrange(n_traces) for _ in range(n_traces)] for _ in range(BOOTSTRAP)]
    summary = []
    for policy in POLICIES:
        for w in WINDOWS:
            rows = per_trace[(policy, w)]
            c = Counter()
            for r in rows:
                c.update(r)
            acc = _ratio(c, "correct", "n")
            summary.append({
                "policy": policy, "window": w,
                "accuracy": acc, "accuracy_ci95": _bootstrap(rows, "correct", "n", resamples),
                "information_loss": _r(1 - acc),
                "stale_rate": _ratio(c, "stale", "n"), "missing_rate": _ratio(c, "missing", "n"),
                "fact_accuracy": _ratio(c, "fact_correct", "fact_n"),
                "goal_accuracy": _ratio(c, "goal_correct", "goal_n"),
                "rule_accuracy": _ratio(c, "rule_correct", "rule_n"),
                "decision_accuracy": _ratio(c, "decision_correct", "decision_n"),
                "multihop_accuracy": _ratio(c, "hop_correct", "hop_n"),
                "critical_intact": _ratio(c, "crit_intact", "crit_n"),
                "critical_intact_ci95": _bootstrap(rows, "crit_intact", "crit_n", resamples),
                "tokens_kept_fraction": _ratio(c, "tok_kept", "tok_total"),
                "truncated_fraction": _ratio(c, "truncated", "crit_n"),
                "probes": c["n"], "multihop_probes": c["hop_n"],
            })
    by_checkpoint = []
    for policy in POLICIES:
        for w in WINDOWS:
            for cp in CHECKPOINTS:
                c = by_cp[(policy, w, cp)]
                by_checkpoint.append({
                    "policy": policy, "window": w, "checkpoint": cp,
                    "accuracy": _ratio(c, "correct", "n"), "stale_rate": _ratio(c, "stale", "n"),
                    "missing_rate": _ratio(c, "missing", "n"), "rule_accuracy": _ratio(c, "rule_correct", "rule_n"),
                    "goal_accuracy": _ratio(c, "goal_correct", "goal_n"),
                    "critical_intact": _ratio(c, "crit_intact", "crit_n"),
                    "tokens_kept_fraction": _ratio(c, "tok_kept", "tok_total"), "probes": c["n"]})
    by_fact_age = []
    for policy in POLICIES:
        for w in WINDOWS:
            for b in range(len(AGE_BUCKETS)):
                c = by_age[(policy, w, b)]
                by_fact_age.append({"policy": policy, "window": w, "age_tokens": _bucket_label(b),
                                    "accuracy": _ratio(c, "correct", "n"), "probes": c["n"]})
    ctx = {str(cp): {"mean": _r(sum(v) / len(v)), "min": min(v), "max": max(v)}
           for cp, v in sorted(trace_tokens.items())}
    return {
        "benchmark": "ACTL: Agent Context Truncation Loss",
        "version": VERSION,
        "reproduce": "python bench.py run",
        "config": {
            "seed": SEED, "traces": n_traces, "steps_per_trace": STEPS, "windows": WINDOWS,
            "checkpoints": CHECKPOINTS, "policies": POLICIES, "tokenizer": TOKEN_RE.pattern,
            "message_overhead_tokens": OVERHEAD, "observation_masking_keep_recent": KEEP_RECENT_OBS,
            "bootstrap_resamples": BOOTSTRAP, "reader": "ideal extractive reader (newest intact mention wins)",
        },
        "context_tokens_at_checkpoint": ctx,
        "integrity": {
            "control_accuracy": next(s["accuracy"] for s in summary if s["policy"] == "full"),
            "text_reader_contexts_checked": verify["contexts"],
            "text_reader_probes_checked": verify["probes"],
            "text_reader_disagreements": verify["disagreements"],
        },
        "summary": summary,
        "by_checkpoint": by_checkpoint,
        "by_fact_age": by_fact_age,
    }


def dumps(results):
    return json.dumps(results, indent=1, sort_keys=False) + "\n"


def print_table(results, out=sys.stdout):
    rows = {(s["policy"], s["window"]): s for s in results["summary"]}
    for metric, label in [("accuracy", "accuracy (ideal reader)"), ("stale_rate", "stale answers"),
                          ("critical_intact", "all task-critical info intact")]:
        print("\n%s" % label, file=out)
        print("%-20s" % "policy" + "".join("%9d" % w for w in WINDOWS), file=out)
        for p in POLICIES:
            print("%-20s" % p + "".join("%9.3f" % rows[(p, w)][metric] for w in WINDOWS), file=out)

# ------------------------------------------------------------ export / score


def qid(key):
    return "%s/%s" % key


def question_text(key):
    return QUESTIONS[key[0]].format(s=key[1]) + " " + ANSWER_INSTRUCTION


def export_rows(n_traces, policies, windows, checkpoints):
    """Yield one prompt row per truncated context. Rows carry no answers."""
    for ti in range(n_traces):
        tr = make_trace(ti)
        for cp in checkpoints:
            cpt = checkpoint_turn(tr, cp)
            for policy in policies:
                for w in windows:
                    items = apply_policy(tr, cpt, policy, w)
                    res = evaluate(tr, cpt, items)
                    yield {"id": "%d:%s:%d:%s" % (ti, policy, w, cp),
                           "messages": context_messages(tr, items),
                           "questions": [{"qid": qid(k), "question": question_text(k)} for k in sorted(res)]}


def export(path, n_traces, policies, windows, checkpoints):
    count = 0
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        for row in export_rows(n_traces, policies, windows, checkpoints):
            f.write(json.dumps(row) + "\n")
            count += 1
    return count


def _norm(s):
    return s.strip().strip(".").strip().lower()


def _contains(ans, value):
    return re.search(r"(?<![\w.-])%s(?![\w-]|\.\d)" % re.escape(value.lower()), ans) is not None


def classify_answer(answer, truth, older):
    a = _norm(answer or "")
    if a == truth.lower() or _contains(a, truth):
        return "correct"
    if any(_contains(a, o) for o in older):
        return "stale"
    if "unknown" in a or not a:
        return "missing"
    return "wrong"


def score(path):
    with open(path, encoding="utf-8") as f:
        return score_lines(f)


def score_lines(lines):
    """Score answers.jsonl lines {"id", "qid", "answer"} produced by any model from an export."""
    answers = defaultdict(dict)
    for line in lines:
        if line.strip():
            r = json.loads(line)
            answers[r["id"]][r["qid"]] = r.get("answer", "")
    traces, cells = {}, defaultdict(Counter)
    for cid, qs in sorted(answers.items()):
        ti, policy, w, cp = cid.split(":")
        ti, w, cp = int(ti), int(w), float(cp)
        if ti not in traces:
            traces[ti] = make_trace(ti)
        tr = traces[ti]
        cpt = checkpoint_turn(tr, cp)
        res = evaluate(tr, cpt, apply_policy(tr, cpt, policy, w))
        for key, (out, truth, _) in res.items():
            q = qid(key)
            if q not in qs:
                continue
            base = ("port", next(s for s, t in tr.owner.items() if t == key[1])) if key[0] == "hop" else key
            older = sorted({m.value for m in tr.by_key[base] if m.turn <= cpt and m.value != truth})
            c = cells[(policy, w)]
            c["n"] += 1
            c[classify_answer(qs[q], truth, older)] += 1
            c["ceiling_correct"] += out == "correct"
    report = []
    for (policy, w), c in sorted(cells.items(), key=lambda kv: (POLICIES.index(kv[0][0]), kv[0][1])):
        n = c["n"]
        report.append({"policy": policy, "window": w, "questions": n,
                       "accuracy": _r(c["correct"] / n), "ideal_reader_accuracy": _r(c["ceiling_correct"] / n),
                       "stale_rate": _r(c["stale"] / n), "unknown_rate": _r(c["missing"] / n),
                       "wrong_rate": _r(c["wrong"] / n)})
    return report

# ------------------------------------------------------------------- CLI


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="run the benchmark and write results.json")
    r.add_argument("--out", default="results.json")
    r.add_argument("--traces", type=int, default=N_TRACES)
    c = sub.add_parser("check", help="re-run and compare with an existing results.json")
    c.add_argument("--results", default="results.json")
    e = sub.add_parser("export", help="write truncated contexts and questions as JSONL for a real model")
    e.add_argument("--out", default="prompts.jsonl")
    e.add_argument("--traces", type=int, default=5)
    e.add_argument("--policies", nargs="+", default=POLICIES[1:], choices=POLICIES)
    e.add_argument("--windows", nargs="+", type=int, default=WINDOWS, choices=WINDOWS)
    e.add_argument("--checkpoints", nargs="+", type=float, default=CHECKPOINTS, choices=CHECKPOINTS)
    s = sub.add_parser("score", help="score a model's answers.jsonl")
    s.add_argument("answers")
    a = ap.parse_args(argv)
    if a.cmd == "run":
        res = run(a.traces, progress=True)
        with open(a.out, "w", encoding="utf-8", newline="\n") as f:
            f.write(dumps(res))
        print_table(res)
        print("\nwrote %s" % a.out)
    elif a.cmd == "check":
        with open(a.results, encoding="utf-8") as f:
            old = f.read()
        new = dumps(run(json.loads(old)["config"]["traces"], progress=True))
        if new == old:
            print("reproduced: %s is byte-identical" % a.results)
            return 0
        print("MISMATCH: regenerated results differ from %s" % a.results)
        return 1
    elif a.cmd == "export":
        n = export(a.out, a.traces, a.policies, a.windows, a.checkpoints)
        print("wrote %d contexts to %s" % (n, a.out))
    elif a.cmd == "score":
        print(json.dumps(score(a.answers), indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
