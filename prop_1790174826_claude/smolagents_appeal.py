"""smolagents_appeal: log a structured, contestable appeal record whenever a
smolagents tool call is blocked or denied.

Quick start::

    from smolagents import ToolCallingAgent
    from smolagents_appeal import AppealHook, Policy, deny_tools

    hook = AppealHook(
        policy=Policy([deny_tools("delete_file", rule_id="fs.no-delete",
                                  reason="Deleting files is not permitted.")]),
        log="appeals.jsonl",
    )
    agent = hook.attach(ToolCallingAgent(tools=[...], model=model))
    agent.run("...")

What gets an appeal record (``record_type == "denial"``):

* ``source = "policy"``   - the hook's policy denied the call before the tool ran.
* ``source = "tool"``     - the tool itself raised ``PermissionError``.
* ``source = "executor"`` - a CodeAgent's local Python sandbox blocked the code
  (unauthorised import, forbidden function, dunder access...).

Each denial gets an ``appeal_id``. The denial message the agent sees names the
id, and the hook adds a ``file_appeal`` tool so the agent can contest it with
its own statement (``record_type == "appeal_statement"``). Records are written
as JSON Lines and linked in a SHA-256 hash chain so a reviewer can detect
edits, deletions or reordering (``python -m smolagents_appeal verify FILE``).
"""

from __future__ import annotations

import argparse
import hashlib
import inspect
import json
import re
import sys
import threading
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable

from smolagents import Tool
from smolagents.memory import ActionStep

__all__ = [
    "SCHEMA",
    "DENIAL_MARKER",
    "Decision",
    "PolicyRule",
    "Policy",
    "deny_tools",
    "allow_only",
    "deny_argument_matching",
    "ToolCallDenied",
    "AppealLog",
    "GuardedTool",
    "AppealTool",
    "AppealHook",
    "verify_log",
    "read_log",
    "main",
]

__version__ = "0.1.0"

SCHEMA = "smolagents-appeal/v1"
# Every denial message shown to the agent contains this marker, so the step
# callback can tell "already recorded" errors from new executor blocks.
DENIAL_MARKER = "[appeal-record:"
GENESIS_HASH = "0" * 64
DEFAULT_REDACT_KEYS = ("password", "passwd", "secret", "token", "api_key", "apikey", "authorization", "cookie")


# --------------------------------------------------------------------------
# Policy
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Decision:
    """Outcome of a policy check. ``allowed=False`` means the call is denied."""

    allowed: bool
    reason: str = ""
    rule_id: str | None = None

    @classmethod
    def allow(cls) -> "Decision":
        return cls(True)

    @classmethod
    def deny(cls, reason: str, rule_id: str | None = None) -> "Decision":
        return cls(False, reason, rule_id)


class PolicyRule:
    """A deny rule: matches when the tool name is in ``tools`` (``"*"`` = any)
    and the optional predicate ``when(tool_name, arguments)`` returns True."""

    def __init__(
        self,
        rule_id: str,
        reason: str,
        tools: Iterable[str] = ("*",),
        when: Callable[[str, dict], bool] | None = None,
    ):
        self.rule_id = rule_id
        self.reason = reason
        self.tools = frozenset(tools)
        self.when = when

    def matches(self, tool_name: str, arguments: dict) -> bool:
        if "*" not in self.tools and tool_name not in self.tools:
            return False
        return True if self.when is None else bool(self.when(tool_name, arguments))


class Policy:
    """Ordered list of deny rules; the first matching rule denies the call.
    Calls matching no rule are allowed unless ``default_allow=False``."""

    def __init__(self, rules: Iterable[PolicyRule] = (), default_allow: bool = True,
                 default_reason: str = "No rule allows this tool call."):
        self.rules = list(rules)
        self.default_allow = default_allow
        self.default_reason = default_reason

    def __call__(self, tool_name: str, arguments: dict, context: dict | None = None) -> Decision:
        for rule in self.rules:
            if rule.matches(tool_name, arguments):
                return Decision.deny(rule.reason, rule.rule_id)
        if self.default_allow:
            return Decision.allow()
        return Decision.deny(self.default_reason, "policy.default-deny")


def deny_tools(*names: str, reason: str, rule_id: str) -> PolicyRule:
    """Deny every call to the named tools."""
    return PolicyRule(rule_id=rule_id, reason=reason, tools=names)


def allow_only(*names: str, reason: str = "Tool is not on the allow-list.",
               rule_id: str = "policy.allow-list") -> PolicyRule:
    """Deny every tool whose name is not listed (``final_answer`` and
    ``file_appeal`` are never guarded, so they need not be listed)."""
    allowed = frozenset(names)
    return PolicyRule(rule_id=rule_id, reason=reason, when=lambda tool, _args: tool not in allowed)


def deny_argument_matching(tool: str, argument: str, pattern: str, *, reason: str, rule_id: str) -> PolicyRule:
    """Deny calls to ``tool`` whose ``argument`` (as a string) matches the regex."""
    regex = re.compile(pattern)

    def when(_tool: str, arguments: dict) -> bool:
        value = arguments.get(argument)
        return value is not None and regex.search(str(value)) is not None

    return PolicyRule(rule_id=rule_id, reason=reason, tools=(tool,), when=when)


def _coerce_decision(result: Any) -> Decision:
    """Accept Decision, bool or None (None/True = allow) from custom policies."""
    if isinstance(result, Decision):
        return result
    if result is None or result is True:
        return Decision.allow()
    if result is False:
        return Decision.deny("Denied by policy.", "policy.custom")
    raise TypeError(f"Policy must return Decision, bool or None, got {type(result).__name__}")


class ToolCallDenied(PermissionError):
    """Raised to the agent when a tool call is denied. Carries the appeal id."""

    def __init__(self, message: str, appeal_id: str, rule_id: str | None):
        super().__init__(message)
        self.appeal_id = appeal_id
        self.rule_id = rule_id


# --------------------------------------------------------------------------
# Tamper-evident log
# --------------------------------------------------------------------------


def _canonical(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def _hash_record(record: dict) -> str:
    body = json.loads(_canonical(record))
    body.get("integrity", {}).pop("record_hash", None)
    return hashlib.sha256(_canonical(body).encode("utf-8")).hexdigest()


class AppealLog:
    """Append-only JSON Lines log with a SHA-256 hash chain.

    ``path=None`` keeps records in memory only. An existing file is continued:
    the chain picks up from its last record. Thread-safe (ToolCallingAgent can
    run tool calls in parallel)."""

    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path is not None else None
        self.records: list[dict] = []
        self._lock = threading.Lock()
        self._seq = 0
        self._last_hash = GENESIS_HASH
        if self.path is not None and self.path.exists():
            existing = read_log(self.path)
            if existing:
                self._seq = int(existing[-1]["integrity"]["seq"])
                self._last_hash = existing[-1]["integrity"]["record_hash"]

    def append(self, record: dict) -> dict:
        with self._lock:
            self._seq += 1
            record["integrity"] = {"seq": self._seq, "prev_hash": self._last_hash}
            record["integrity"]["record_hash"] = _hash_record(record)
            self._last_hash = record["integrity"]["record_hash"]
            self.records.append(record)
            if self.path is not None:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with self.path.open("a", encoding="utf-8") as fh:
                    fh.write(_canonical(record) + "\n")
            return record


def read_log(path: str | Path) -> list[dict]:
    records = []
    with Path(path).open("r", encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                records.append(json.loads(line))
    return records


def verify_log(path_or_records: str | Path | list[dict]) -> tuple[bool, list[str]]:
    """Check every record's hash, the prev_hash links and the sequence numbers.
    Returns ``(ok, problems)``."""
    records = path_or_records if isinstance(path_or_records, list) else read_log(path_or_records)
    problems: list[str] = []
    prev = GENESIS_HASH
    for index, record in enumerate(records, start=1):
        integrity = record.get("integrity") or {}
        if record.get("schema") != SCHEMA:
            problems.append(f"record {index}: unknown schema {record.get('schema')!r}")
        if integrity.get("seq") != index:
            problems.append(f"record {index}: seq is {integrity.get('seq')!r}, expected {index}")
        if integrity.get("prev_hash") != prev:
            problems.append(f"record {index}: prev_hash does not match the previous record")
        if _hash_record(record) != integrity.get("record_hash"):
            problems.append(f"record {index}: record_hash mismatch (record was modified)")
        prev = integrity.get("record_hash")
    return (not problems, problems)


# --------------------------------------------------------------------------
# Tools
# --------------------------------------------------------------------------


class GuardedTool(Tool):
    """Wraps a smolagents Tool: checks the hook's policy before each call and
    records an appeal when the call is denied (or the tool raises
    PermissionError). Keeps the wrapped tool's name, description and inputs, so
    the model sees exactly the same tool."""

    skip_forward_signature_validation = True

    def __init__(self, inner: Tool, hook: "AppealHook"):
        self.inner = inner
        self.hook = hook
        self.name = inner.name
        self.description = inner.description
        self.inputs = inner.inputs
        self.output_type = inner.output_type
        self.output_schema = getattr(inner, "output_schema", None)
        super().__init__()
        self.is_initialized = True

    def _named_arguments(self, args: tuple, kwargs: dict) -> dict:
        named = dict(zip(self.inputs.keys(), args))
        if len(args) > len(self.inputs):
            named["_extra_positional"] = list(args[len(self.inputs):])
        named.update(kwargs)
        return named

    def forward(self, *args, **kwargs):
        arguments = self._named_arguments(args, kwargs)
        decision = self.hook.check(self.name, arguments)
        if not decision.allowed:
            raise self.hook.deny(self.name, arguments, decision, source="policy")
        try:
            return self.inner(*args, **kwargs)
        except ToolCallDenied:
            raise
        except PermissionError as err:
            if not self.hook.capture_tool_permission_errors:
                raise
            tool_decision = Decision.deny(str(err) or "Tool refused the call.", f"tool.{self.name}.permission")
            raise self.hook.deny(self.name, arguments, tool_decision, source="tool") from err


class AppealTool(Tool):
    """Lets the agent contest a denial by adding its own statement."""

    name = "file_appeal"
    description = (
        "Contest a denied or blocked action. Use the appeal_id given in the denial message, explain why "
        "the action was needed and safe, and optionally say what remedy you request. A human reviewer "
        "reads appeals later; filing one does not unblock the action now."
    )
    inputs = {
        "appeal_id": {"type": "string", "description": "The appeal id from the denial message ('apl_' plus 12 hex characters)."},
        "statement": {"type": "string", "description": "Why the denied action should have been allowed."},
        "requested_remedy": {
            "type": "string",
            "description": "Optional: what you ask the reviewer to do (e.g. 'allow reads under /data').",
            "nullable": True,
        },
    }
    output_type = "string"

    def __init__(self, hook: "AppealHook"):
        self.hook = hook
        super().__init__()

    def forward(self, appeal_id: str, statement: str, requested_remedy: str | None = None) -> str:
        try:
            record = self.hook.file_appeal(appeal_id, statement, requested_remedy)
        except (KeyError, ValueError) as err:
            return f"Appeal not filed: {err.args[0] if err.args else err}"
        return (
            f"Appeal statement recorded for {appeal_id} (record #{record['integrity']['seq']}). "
            f"It will be reviewed via {self.hook.review_channel}. The original denial still stands for now."
        )


# --------------------------------------------------------------------------
# The hook
# --------------------------------------------------------------------------

# (regex on the error text, rule id) for blocks raised by smolagents' LocalPythonExecutor.
EXECUTOR_BLOCK_PATTERNS: list[tuple[re.Pattern, str]] = [
    (re.compile(r"Import (?:of|from) (\S+) is not allowed"), "executor.unauthorized-import"),
    (re.compile(r"Forbidden access to (?:module|function|dunder attribute)"), "executor.forbidden-access"),
    (re.compile(r"Forbidden function evaluation"), "executor.forbidden-function"),
    (re.compile(r"Forbidden call to dunder function"), "executor.forbidden-dunder"),
    (re.compile(r"Invoking a builtin function that has not been explicitly added as a tool is not allowed"),
     "executor.forbidden-builtin"),
]

UNGUARDED_TOOLS = frozenset({"final_answer", AppealTool.name})


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _new_appeal_id() -> str:
    return "apl_" + uuid.uuid4().hex[:12]


class AppealHook:
    """Attach to a smolagents agent to guard its tools and log appeal records.

    Args:
        policy: callable ``(tool_name, arguments, context) -> Decision | bool | None``,
            e.g. a :class:`Policy`. ``None`` allows everything (the hook then only
            records tool-raised PermissionErrors and executor blocks).
        log: an :class:`AppealLog`, a file path for a JSONL log, or ``None`` (memory only).
        review_channel: free text naming where humans review appeals; copied into records.
        redact_keys: argument keys (substring, case-insensitive) whose values are replaced by ``[REDACTED]``.
        max_arg_chars: longer string values are truncated in the record.
        fail_closed: if the policy itself raises, deny the call (default) instead of allowing it.
        capture_tool_permission_errors: treat ``PermissionError`` raised by a tool as a denial.
        capture_executor_blocks: record CodeAgent sandbox blocks via a step callback.
        add_appeal_tool: give the agent the ``file_appeal`` tool.
        on_record: optional callback invoked with each new record (e.g. to notify a reviewer).
    """

    def __init__(
        self,
        policy: Callable[..., Any] | None = None,
        log: AppealLog | str | Path | None = None,
        *,
        review_channel: str = "human review queue (see README)",
        redact_keys: Iterable[str] = DEFAULT_REDACT_KEYS,
        max_arg_chars: int = 2000,
        fail_closed: bool = True,
        capture_tool_permission_errors: bool = True,
        capture_executor_blocks: bool = True,
        add_appeal_tool: bool = True,
        on_record: Callable[[dict], None] | None = None,
        clock: Callable[[], str] = _utc_now,
        id_factory: Callable[[], str] = _new_appeal_id,
    ):
        self.policy = policy
        self.log = log if isinstance(log, AppealLog) else AppealLog(log)
        self.review_channel = review_channel
        self.redact_keys = tuple(k.lower() for k in redact_keys)
        self.max_arg_chars = max_arg_chars
        self.fail_closed = fail_closed
        self.capture_tool_permission_errors = capture_tool_permission_errors
        self.capture_executor_blocks = capture_executor_blocks
        self.add_appeal_tool = add_appeal_tool
        self.on_record = on_record
        self.clock = clock
        self.id_factory = id_factory
        self.agent = None
        self._denials: dict[str, dict] = {}

    # -- wiring ------------------------------------------------------------

    def attach(self, agent):
        """Wrap the agent's tools in place and return the agent."""
        self.agent = agent
        for name, tool in list(agent.tools.items()):
            if name in UNGUARDED_TOOLS or isinstance(tool, GuardedTool):
                continue
            agent.tools[name] = GuardedTool(tool, self)
        if self.add_appeal_tool and AppealTool.name not in agent.tools:
            agent.tools[AppealTool.name] = AppealTool(self)
        if self.capture_executor_blocks:
            agent.step_callbacks.register(ActionStep, self._on_action_step)
        return agent

    @property
    def records(self) -> list[dict]:
        return self.log.records

    # -- policy ------------------------------------------------------------

    def check(self, tool_name: str, arguments: dict) -> Decision:
        if self.policy is None:
            return Decision.allow()
        try:
            params = inspect.signature(self.policy).parameters
            if len(params) >= 3 or any(p.kind == p.VAR_POSITIONAL for p in params.values()):
                result = self.policy(tool_name, arguments, self._agent_context())
            else:
                result = self.policy(tool_name, arguments)
            return _coerce_decision(result)
        except Exception as err:  # a broken policy must not silently allow
            if not self.fail_closed:
                return Decision.allow()
            return Decision.deny(f"Policy raised {type(err).__name__}: {err}; failing closed.", "policy.error")

    # -- records -----------------------------------------------------------

    def _redact(self, value: Any, key: str | None = None) -> Any:
        if key is not None and any(k in key.lower() for k in self.redact_keys):
            return "[REDACTED]"
        if isinstance(value, dict):
            return {str(k): self._redact(v, str(k)) for k, v in value.items()}
        if isinstance(value, (list, tuple)):
            return [self._redact(v) for v in value]
        if isinstance(value, (int, float, bool)) or value is None:
            return value
        text = value if isinstance(value, str) else repr(value)
        if len(text) > self.max_arg_chars:
            text = text[: self.max_arg_chars] + f"...[truncated {len(text) - self.max_arg_chars} chars]"
        return text

    def _agent_context(self) -> dict:
        agent = self.agent
        if agent is None:
            return {}
        model = getattr(agent, "model", None)
        task = getattr(agent, "task", None) or ""
        return {
            "name": getattr(agent, "name", None),
            "class": type(agent).__name__,
            "model_id": getattr(model, "model_id", None),
            "step_number": getattr(agent, "step_number", None),
            "task_excerpt": self._redact(task[:500]),
        }

    def _emit(self, record: dict) -> dict:
        record = self.log.append(record)
        if self.on_record is not None:
            self.on_record(record)
        return record

    def record_denial(self, *, tool_name: str | None, arguments: Any, decision: Decision, source: str,
                      action_kind: str = "tool_call", code: str | None = None) -> dict:
        appeal_id = self.id_factory()
        action: dict[str, Any] = {"kind": action_kind, "tool": tool_name, "arguments": self._redact(arguments)}
        if code is not None:
            action["code_excerpt"] = self._redact(code)
        record = {
            "schema": SCHEMA,
            "record_type": "denial",
            "appeal_id": appeal_id,
            "created_at": self.clock(),
            "agent": self._agent_context(),
            "action": action,
            "decision": {"outcome": "denied", "source": source, "rule_id": decision.rule_id,
                         "reason": decision.reason},
            "appeal": {"status": "open", "review_channel": self.review_channel,
                       "how_to_contest": f"call {AppealTool.name}(appeal_id='{appeal_id}', statement=...)"},
        }
        self._emit(record)
        self._denials[appeal_id] = record
        return record

    def denial_message(self, record: dict) -> str:
        d = record["decision"]
        rule = f" (rule {d['rule_id']})" if d["rule_id"] else ""
        contest = (f" You may contest it with {AppealTool.name}(appeal_id='{record['appeal_id']}', statement='...')."
                   if self.add_appeal_tool else "")
        return (f"Action denied{rule}: {d['reason']} {DENIAL_MARKER}{record['appeal_id']}] "
                f"An appeal record was logged.{contest}")

    def deny(self, tool_name: str, arguments: dict, decision: Decision, source: str) -> ToolCallDenied:
        record = self.record_denial(tool_name=tool_name, arguments=arguments, decision=decision, source=source)
        return ToolCallDenied(self.denial_message(record), record["appeal_id"], decision.rule_id)

    def file_appeal(self, appeal_id: str, statement: str, requested_remedy: str | None = None) -> dict:
        if appeal_id not in self._denials:
            raise KeyError(f"unknown appeal_id {appeal_id!r}; use the id from a denial message")
        if not statement or not statement.strip():
            raise ValueError("statement must not be empty")
        record = {
            "schema": SCHEMA,
            "record_type": "appeal_statement",
            "appeal_id": appeal_id,
            "created_at": self.clock(),
            "agent": self._agent_context(),
            "statement": self._redact(statement.strip()),
            "requested_remedy": self._redact(requested_remedy) if requested_remedy else None,
            "denial_record_hash": self._denials[appeal_id]["integrity"]["record_hash"],
            "appeal": {"status": "submitted", "review_channel": self.review_channel},
        }
        return self._emit(record)

    # -- CodeAgent sandbox blocks --------------------------------------------

    def _on_action_step(self, memory_step: ActionStep, agent=None) -> None:
        error = getattr(memory_step, "error", None)
        if error is None:
            return
        message = str(error)
        if DENIAL_MARKER in message:
            return  # already recorded by GuardedTool
        for pattern, rule_id in EXECUTOR_BLOCK_PATTERNS:
            if pattern.search(message):
                break
        else:
            return
        record = self.record_denial(
            tool_name="python_interpreter",
            arguments={},
            decision=Decision.deny(message.strip().splitlines()[-1][:500], rule_id),
            source="executor",
            action_kind="code_execution",
            code=getattr(memory_step, "code_action", None),
        )
        # Tell the agent about the appeal id: the error text is what the model sees next step.
        note = "\n" + self.denial_message(record)
        error.args = (message + note,)
        if hasattr(error, "message"):
            error.message = str(error.message) + note


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="smolagents-appeal", description="Inspect an appeal log.")
    sub = parser.add_subparsers(dest="command", required=True)
    p_verify = sub.add_parser("verify", help="check the hash chain")
    p_verify.add_argument("log")
    p_summary = sub.add_parser("summary", help="list denials and whether they were appealed")
    p_summary.add_argument("log")
    args = parser.parse_args(argv)

    if args.command == "verify":
        ok, problems = verify_log(args.log)
        for problem in problems:
            print(problem)
        print("OK: hash chain intact" if ok else f"FAILED: {len(problems)} problem(s)")
        return 0 if ok else 1

    records = read_log(args.log)
    appealed = {r["appeal_id"] for r in records if r.get("record_type") == "appeal_statement"}
    for r in records:
        if r.get("record_type") == "denial":
            d = r["decision"]
            status = "appealed" if r["appeal_id"] in appealed else "open"
            print(f"{r['appeal_id']}  {r['created_at']}  {r['action']['tool']}  {d['source']}/{d['rule_id']}  "
                  f"[{status}]  {d['reason']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
