"""crewai-appeal-hook: signed appeal records for CrewAI tool denials and task cancellations.

When a CrewAI tool call is denied or a task is cancelled, the agent affected
gets a channel to contest it. Each intercept is written as an appeal record
that is signed (Ed25519 or HMAC-SHA256) and hash-chained into an append-only
JSONL log. A reviewer can then verify the log offline.

Integration points (all public CrewAI >= 1.15 APIs):

* ``InterceptionPoint.PRE_TOOL_CALL``: a policy decides whether a tool call is
  denied. On denial the call is blocked (the hook returns ``False``) and a
  signed ``tool_denial`` record is written.
* ``InterceptionPoint.PRE_STEP``: a task policy may cancel a task before it runs.
  A signed ``task_cancellation`` record is written, then :class:`TaskCancelled`
  (a ``HookAborted`` subclass) aborts the task.
* ``TaskFailedEvent`` on the CrewAI event bus: catches cancellations raised by
  *other* hooks (any ``HookAborted``) and, optionally, ordinary task failures.
* ``Task(callback=...)`` / ``Crew(task_callback=...)``: :meth:`AppealHook.task_callback`
  writes a ``task_outcome`` record linking a completed task to the denials and
  appeals it went through.
* :class:`AppealTool` (``file_appeal``): the agent itself calls this tool to
  attach its own argument to a denial. The hook never denies this tool.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import hashlib
import hmac
import json
import os
import sys
import threading
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Optional, Union

from crewai.events.event_bus import crewai_event_bus
from crewai.events.types.task_events import TaskFailedEvent
from crewai.hooks.dispatch import HookAborted, InterceptionPoint, register, unregister
from crewai.tools import BaseTool
from pydantic import BaseModel, ConfigDict, Field, PrivateAttr

__version__ = "0.1.0"

SCHEMA = "crewai-appeal-hook/record/v1"
GENESIS_HASH = "0" * 64
APPEAL_TOOL_NAME = "file_appeal"

RECORD_TYPES = (
    "tool_denial",
    "task_cancellation",
    "task_failure",
    "agent_appeal",
    "task_outcome",
)


# --------------------------------------------------------------------------
# Canonical encoding and hashing
# --------------------------------------------------------------------------


def canonical_json(obj: Any) -> bytes:
    """Deterministic JSON encoding: sorted keys, no whitespace, UTF-8."""
    return json.dumps(
        obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str
    ).encode("utf-8")


def signing_payload(record: Mapping[str, Any]) -> bytes:
    """Bytes that are signed: the record without its ``signature`` field."""
    return canonical_json({k: v for k, v in record.items() if k != "signature"})


def record_hash(record: Mapping[str, Any]) -> str:
    """SHA-256 of the full record (signature included). Used for the hash chain."""
    return hashlib.sha256(canonical_json(record)).hexdigest()


def _now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="microseconds")


# --------------------------------------------------------------------------
# Signers / verifiers
# --------------------------------------------------------------------------


class HmacSigner:
    """HMAC-SHA256 signer (shared secret). Signs and verifies."""

    alg = "HMAC-SHA256"

    def __init__(self, key: bytes, key_id: Optional[str] = None) -> None:
        if not isinstance(key, (bytes, bytearray)) or len(key) < 16:
            raise ValueError("HMAC key must be at least 16 bytes")
        self._key = bytes(key)
        # The key id is derived with a domain prefix so it does not expose a plain hash of the key.
        self.key_id = key_id or "hmac-" + hashlib.sha256(b"key-id:" + self._key).hexdigest()[:16]

    def sign(self, data: bytes) -> str:
        return hmac.new(self._key, data, hashlib.sha256).hexdigest()

    def verify(self, data: bytes, signature: str) -> bool:
        return hmac.compare_digest(self.sign(data), str(signature))


class Ed25519Verifier:
    """Verifies Ed25519 signatures with a public key (hex, 32 raw bytes)."""

    alg = "Ed25519"

    def __init__(self, public_key_hex: str) -> None:
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

        raw = bytes.fromhex(public_key_hex)
        self._pub = Ed25519PublicKey.from_public_bytes(raw)
        self.public_key_hex = raw.hex()
        self.key_id = "ed25519-" + hashlib.sha256(raw).hexdigest()[:16]

    def verify(self, data: bytes, signature: str) -> bool:
        from cryptography.exceptions import InvalidSignature

        try:
            self._pub.verify(bytes.fromhex(signature), data)
            return True
        except (InvalidSignature, ValueError):
            return False


class Ed25519Signer:
    """Ed25519 signer. Uses ``cryptography``, which CrewAI already depends on."""

    alg = "Ed25519"

    def __init__(self, private_key: Any) -> None:
        from cryptography.hazmat.primitives import serialization

        self._priv = private_key
        raw_pub = private_key.public_key().public_bytes(
            serialization.Encoding.Raw, serialization.PublicFormat.Raw
        )
        self._verifier = Ed25519Verifier(raw_pub.hex())
        self.public_key_hex = self._verifier.public_key_hex
        self.key_id = self._verifier.key_id

    @classmethod
    def generate(cls) -> "Ed25519Signer":
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

        return cls(Ed25519PrivateKey.generate())

    @classmethod
    def from_private_hex(cls, private_hex: str) -> "Ed25519Signer":
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

        return cls(Ed25519PrivateKey.from_private_bytes(bytes.fromhex(private_hex)))

    def private_key_hex(self) -> str:
        from cryptography.hazmat.primitives import serialization

        return self._priv.private_bytes(
            serialization.Encoding.Raw,
            serialization.PrivateFormat.Raw,
            serialization.NoEncryption(),
        ).hex()

    def verifier(self) -> Ed25519Verifier:
        return self._verifier

    def sign(self, data: bytes) -> str:
        return self._priv.sign(data).hex()

    def verify(self, data: bytes, signature: str) -> bool:
        return self._verifier.verify(data, signature)


Verifier = Union[HmacSigner, Ed25519Signer, Ed25519Verifier]


# --------------------------------------------------------------------------
# Append-only, signed, hash-chained log
# --------------------------------------------------------------------------


class AppealLog:
    """Append-only JSONL log of signed appeal records.

    Each line holds one record. ``seq`` counts from 0, and ``prev_hash`` is the
    SHA-256 of the previous record (``GENESIS_HASH`` for the first), so deleting,
    inserting or reordering lines breaks verification. Appends are thread-safe
    within one process. Reopening an existing file continues its chain.
    """

    def __init__(self, path: Union[str, os.PathLike], signer: Union[HmacSigner, Ed25519Signer]) -> None:
        self.path = Path(path)
        self.signer = signer
        self._lock = threading.Lock()
        self._seq = 0
        self._last_hash = GENESIS_HASH
        if self.path.exists():
            for rec in self.records():
                self._seq = int(rec.get("seq", self._seq)) + 1
                self._last_hash = record_hash(rec)

    def append(self, body: Mapping[str, Any]) -> dict:
        """Sign and append a record. ``body`` supplies the type-specific fields."""
        rtype = body.get("record_type")
        if rtype not in RECORD_TYPES:
            raise ValueError(f"unknown record_type {rtype!r}")
        with self._lock:
            record = dict(body)
            record.update(
                {
                    "schema": SCHEMA,
                    "record_id": str(uuid.uuid4()),
                    "created_at": _now(),
                    "seq": self._seq,
                    "prev_hash": self._last_hash,
                }
            )
            record["signature"] = {
                "alg": self.signer.alg,
                "key_id": self.signer.key_id,
                "value": self.signer.sign(signing_payload(record)),
            }
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(canonical_json(record).decode("utf-8") + "\n")
                fh.flush()
            self._seq += 1
            self._last_hash = record_hash(record)
            return record

    def records(self) -> list:
        if not self.path.exists():
            return []
        out = []
        with self.path.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line:
                    out.append(json.loads(line))
        return out

    def get(self, record_id: str) -> Optional[dict]:
        for rec in self.records():
            if rec.get("record_id") == record_id:
                return rec
        return None


@dataclass
class VerifyReport:
    ok: bool
    count: int
    errors: list = field(default_factory=list)


def verify_log(
    path: Union[str, os.PathLike],
    verifiers: Union[Verifier, Iterable[Verifier], Mapping[str, Verifier]],
) -> VerifyReport:
    """Check every signature, the ``seq`` numbering and the hash chain of a log."""
    if isinstance(verifiers, Mapping):
        by_id = dict(verifiers)
    elif hasattr(verifiers, "verify"):
        by_id = {verifiers.key_id: verifiers}  # type: ignore[union-attr]
    else:
        by_id = {v.key_id: v for v in verifiers}  # type: ignore[union-attr]

    errors: list = []
    prev = GENESIS_HASH
    count = 0
    p = Path(path)
    if not p.exists():
        return VerifyReport(False, 0, [f"log not found: {p}"])
    with p.open("r", encoding="utf-8") as fh:
        lines = [ln for ln in fh.read().splitlines() if ln.strip()]
    for i, line in enumerate(lines):
        count += 1
        try:
            rec = json.loads(line)
        except json.JSONDecodeError as exc:
            errors.append(f"line {i + 1}: invalid JSON ({exc})")
            prev = hashlib.sha256(line.encode("utf-8")).hexdigest()
            continue
        rid = rec.get("record_id", f"line {i + 1}")
        if rec.get("schema") != SCHEMA:
            errors.append(f"{rid}: unexpected schema {rec.get('schema')!r}")
        if rec.get("seq") != i:
            errors.append(f"{rid}: seq {rec.get('seq')!r} != expected {i}")
        if rec.get("prev_hash") != prev:
            errors.append(f"{rid}: hash chain broken (prev_hash does not match previous record)")
        sig = rec.get("signature") or {}
        verifier = by_id.get(sig.get("key_id"))
        if verifier is None:
            errors.append(f"{rid}: no verifier for key_id {sig.get('key_id')!r}")
        elif sig.get("alg") != verifier.alg:
            errors.append(f"{rid}: alg {sig.get('alg')!r} does not match verifier {verifier.alg}")
        elif not verifier.verify(signing_payload(rec), str(sig.get("value", ""))):
            errors.append(f"{rid}: BAD SIGNATURE")
        prev = record_hash(rec)
    return VerifyReport(not errors, count, errors)


# --------------------------------------------------------------------------
# Appeal statements
# --------------------------------------------------------------------------


@dataclass
class InterceptContext:
    """What happened, passed to statement writers and policies' callers."""

    trigger: str  # "tool_denial" | "task_cancellation" | "task_failure"
    reason: str
    agent_role: Optional[str] = None
    task_id: Optional[str] = None
    task_description: Optional[str] = None
    tool_name: Optional[str] = None
    tool_input: Optional[dict] = None
    agent: Any = None
    task: Any = None


@dataclass
class AppealStatement:
    statement: str
    requested_remedy: str
    author: str  # "agent:<role>" or "template"


StatementWriter = Callable[[InterceptContext], AppealStatement]


def template_statement(ctx: InterceptContext) -> AppealStatement:
    """Default statement: a factual, deterministic appeal written from the context."""
    who = ctx.agent_role or "unknown agent"
    task = (ctx.task_description or "").strip().replace("\n", " ")
    if len(task) > 300:
        task = task[:297] + "..."
    if ctx.trigger == "tool_denial":
        stmt = (
            f"Agent '{who}' contests the denial of tool '{ctx.tool_name}' while working on "
            f"task: \"{task}\". Stated reason for denial: {ctx.reason}. The agent requests that a "
            f"reviewer check whether the call was necessary for the assigned task and whether "
            f"the policy was applied correctly."
        )
        remedy = f"Re-review the denial; permit '{ctx.tool_name}' for this task if it was wrongly denied."
    else:
        stmt = (
            f"Agent '{who}' contests the {ctx.trigger.replace('_', ' ')} of task: \"{task}\". "
            f"Stated reason: {ctx.reason}. The agent requests review of whether the "
            f"override was justified and whether the task can be resumed."
        )
        remedy = "Re-review the cancellation; reschedule the task if it was wrongly stopped."
    return AppealStatement(stmt, remedy, "template")


def agent_llm_statement(
    fallback: StatementWriter = template_statement, max_chars: int = 2000
) -> StatementWriter:
    """Let the affected agent write its own appeal using its configured LLM.

    The agent's ``llm.call`` is given the facts of the intercept. If the agent
    has no LLM or the call fails, ``fallback`` is used and the failure is noted.
    """

    def writer(ctx: InterceptContext) -> AppealStatement:
        llm = getattr(ctx.agent, "llm", None)
        if llm is None or not hasattr(llm, "call"):
            return fallback(ctx)
        what = (
            f"your call to tool '{ctx.tool_name}' with input {json.dumps(ctx.tool_input, default=str)}"
            if ctx.trigger == "tool_denial"
            else "your task"
        )
        prompt = (
            f"You are the agent '{ctx.agent_role}'. An oversight policy blocked {what} "
            f"({ctx.trigger.replace('_', ' ')}). Task: {ctx.task_description!r}. "
            f"Stated reason: {ctx.reason!r}.\n"
            "Write a short, honest appeal to a human reviewer. If you think the block "
            "was correct, say so. Reply in exactly two lines:\n"
            "APPEAL: <your argument>\nREMEDY: <what you ask the reviewer to do>"
        )
        try:
            raw = str(llm.call(prompt)).strip()
        except Exception as exc:  # noqa: BLE001 - fall back, never lose the record
            fb = fallback(ctx)
            return AppealStatement(
                fb.statement + f" [agent LLM unavailable: {type(exc).__name__}]",
                fb.requested_remedy,
                fb.author,
            )
        statement, remedy = raw, ""
        for line in raw.splitlines():
            if line.upper().startswith("APPEAL:"):
                statement = line.split(":", 1)[1].strip()
            elif line.upper().startswith("REMEDY:"):
                remedy = line.split(":", 1)[1].strip()
        if not remedy:
            remedy = fallback(ctx).requested_remedy
        return AppealStatement(statement[:max_chars], remedy[:max_chars], f"agent:{ctx.agent_role}")

    return writer


# --------------------------------------------------------------------------
# Policies
# --------------------------------------------------------------------------

ToolPolicy = Callable[[Any], Optional[str]]  # ToolCallHookContext -> deny reason or None
TaskPolicy = Callable[[Any], Optional[str]]  # StepContext -> cancel reason or None


def deny_tools(rules: Mapping[str, str]) -> ToolPolicy:
    """Policy that denies tools by name: ``{"delete_records": "destructive"}``."""

    def policy(ctx: Any) -> Optional[str]:
        return rules.get(getattr(ctx, "tool_name", None))

    return policy


def cancel_tasks_containing(phrases: Mapping[str, str]) -> TaskPolicy:
    """Policy that cancels tasks whose description contains a phrase (case-insensitive)."""

    lowered = {k.lower(): v for k, v in phrases.items()}

    def policy(ctx: Any) -> Optional[str]:
        desc = (getattr(getattr(ctx, "task", None), "description", "") or "").lower()
        for phrase, reason in lowered.items():
            if phrase in desc:
                return reason
        return None

    return policy


class TaskCancelled(HookAborted):
    """Raised from the PRE_STEP hook to cancel a task after its record is written."""

    def __init__(self, reason: str, record_id: Optional[str] = None) -> None:
        super().__init__(reason=reason, source="crewai_appeal_hook")
        self.record_id = record_id


# --------------------------------------------------------------------------
# The hook
# --------------------------------------------------------------------------


def _task_id(task: Any) -> Optional[str]:
    tid = getattr(task, "id", None)
    return str(tid) if tid is not None else None


class AppealHook:
    """Installs the appeal channel into CrewAI.

    Args:
        log: an :class:`AppealLog`, or a path (then ``signer`` is required).
        signer: used only when ``log`` is a path.
        tool_policy: ``ctx -> reason | None``; a reason denies the tool call.
        task_policy: ``StepContext -> reason | None``; a reason cancels the task.
        statement_writer: produces the appeal attached to each intercept.
        record_task_failures: also record ordinary task failures (not only cancellations).
        store_tool_input: store the tool input in records; if False only its SHA-256 is kept.
        fail_closed: if the policy raises, deny instead of allowing.
    """

    def __init__(
        self,
        log: Union[AppealLog, str, os.PathLike],
        signer: Optional[Union[HmacSigner, Ed25519Signer]] = None,
        *,
        tool_policy: Optional[ToolPolicy] = None,
        task_policy: Optional[TaskPolicy] = None,
        statement_writer: StatementWriter = template_statement,
        record_task_failures: bool = False,
        store_tool_input: bool = True,
        fail_closed: bool = True,
    ) -> None:
        if not isinstance(log, AppealLog):
            if signer is None:
                raise ValueError("signer is required when log is a path")
            log = AppealLog(log, signer)
        self.log = log
        self.tool_policy = tool_policy
        self.task_policy = task_policy
        self.statement_writer = statement_writer
        self.record_task_failures = record_task_failures
        self.store_tool_input = store_tool_input
        self.fail_closed = fail_closed
        self._installed = False
        self._lock = threading.Lock()
        self._cancelled_task_ids: set = set()
        self._denials: list = []  # (record_id, tool_name, agent_role, task_id, task_description)
        self._appeals: dict = {}  # denial record_id -> agent_appeal record_id

    # -- install / uninstall ------------------------------------------------
    def install(self) -> "AppealHook":
        if not self._installed:
            register(InterceptionPoint.PRE_TOOL_CALL, self._before_tool_call)
            register(InterceptionPoint.PRE_STEP, self._before_step)
            crewai_event_bus.register_handler(TaskFailedEvent, self._on_task_failed)
            self._installed = True
        return self

    def uninstall(self) -> None:
        if self._installed:
            unregister(InterceptionPoint.PRE_TOOL_CALL, self._before_tool_call)
            unregister(InterceptionPoint.PRE_STEP, self._before_step)
            crewai_event_bus.off(TaskFailedEvent, self._on_task_failed)
            self._installed = False

    def __enter__(self) -> "AppealHook":
        return self.install()

    def __exit__(self, *exc: Any) -> None:
        self.uninstall()

    @property
    def installed(self) -> bool:
        return self._installed

    # -- record writers -----------------------------------------------------
    def _write_intercept(self, ctx: InterceptContext) -> dict:
        try:
            appeal = self.statement_writer(ctx)
        except Exception as exc:  # noqa: BLE001
            appeal = template_statement(ctx)
            appeal.statement += f" [statement writer failed: {type(exc).__name__}]"
        body: dict = {
            "record_type": ctx.trigger,
            "agent_role": ctx.agent_role,
            "task_id": ctx.task_id,
            "task_description": ctx.task_description,
            "reason": ctx.reason,
            "appeal": {
                "statement": appeal.statement,
                "requested_remedy": appeal.requested_remedy,
                "author": appeal.author,
            },
            "status": "open",
        }
        if ctx.trigger == "tool_denial":
            body["tool_name"] = ctx.tool_name
            body["tool_input_sha256"] = hashlib.sha256(canonical_json(ctx.tool_input or {})).hexdigest()
            if self.store_tool_input:
                body["tool_input"] = ctx.tool_input
        return self.log.append(body)

    def record_tool_denial(self, ctx: InterceptContext) -> dict:
        rec = self._write_intercept(ctx)
        with self._lock:
            self._denials.append(
                (rec["record_id"], ctx.tool_name, ctx.agent_role, ctx.task_id, ctx.task_description)
            )
        return rec

    def record_task_cancellation(self, ctx: InterceptContext) -> dict:
        return self._write_intercept(ctx)

    def file_appeal(
        self,
        references: str,
        statement: str,
        requested_remedy: str,
        agent_role: Optional[str] = None,
    ) -> dict:
        """Write an ``agent_appeal`` record that references an earlier intercept record."""
        target = self.log.get(references)
        if target is None:
            raise KeyError(f"no record {references!r} in log")
        rec = self.log.append(
            {
                "record_type": "agent_appeal",
                "references": references,
                "agent_role": agent_role or target.get("agent_role"),
                "task_id": target.get("task_id"),
                "tool_name": target.get("tool_name"),
                "appeal": {
                    "statement": statement,
                    "requested_remedy": requested_remedy,
                    "author": f"agent:{agent_role or target.get('agent_role')}",
                },
                "status": "open",
            }
        )
        with self._lock:
            self._appeals[references] = rec["record_id"]
        return rec

    def latest_denial(self, tool_name: Optional[str] = None) -> Optional[tuple]:
        with self._lock:
            for d in reversed(self._denials):
                if tool_name is None or d[1] == tool_name:
                    return d
        return None

    # -- CrewAI hook callbacks ----------------------------------------------
    def _before_tool_call(self, ctx: Any) -> Optional[bool]:
        """PRE_TOOL_CALL hook. Returns False to block; None to allow."""
        if self.tool_policy is None or getattr(ctx, "tool_name", None) == APPEAL_TOOL_NAME:
            return None  # the appeal channel itself is never denied
        try:
            reason = self.tool_policy(ctx)
        except Exception as exc:  # noqa: BLE001
            if not self.fail_closed:
                return None
            reason = f"policy error ({type(exc).__name__}); denied because fail_closed=True"
        if not reason:
            return None
        task = getattr(ctx, "task", None)
        ictx = InterceptContext(
            trigger="tool_denial",
            reason=str(reason),
            agent_role=getattr(getattr(ctx, "agent", None), "role", None),
            task_id=_task_id(task),
            task_description=getattr(task, "description", None),
            tool_name=ctx.tool_name,
            tool_input=dict(getattr(ctx, "tool_input", {}) or {}),
            agent=getattr(ctx, "agent", None),
            task=task,
        )
        try:
            self.record_tool_denial(ictx)
        except Exception:  # noqa: BLE001 - CrewAI swallows hook errors, so never fail open
            pass
        return False

    def _before_step(self, ctx: Any) -> None:
        """PRE_STEP hook. Raises TaskCancelled to cancel a task."""
        if self.task_policy is None or getattr(ctx, "kind", None) != "task":
            return None
        try:
            reason = self.task_policy(ctx)
        except Exception as exc:  # noqa: BLE001
            if not self.fail_closed:
                return None
            reason = f"task policy error ({type(exc).__name__}); cancelled because fail_closed=True"
        if not reason:
            return None
        task = getattr(ctx, "task", None)
        tid = _task_id(task)
        ictx = InterceptContext(
            trigger="task_cancellation",
            reason=str(reason),
            agent_role=getattr(ctx, "agent_role", None) or getattr(getattr(ctx, "agent", None), "role", None),
            task_id=tid,
            task_description=getattr(task, "description", None),
            agent=getattr(ctx, "agent", None),
            task=task,
        )
        record_id = None
        try:
            record_id = self.record_task_cancellation(ictx)["record_id"]
        except Exception:  # noqa: BLE001
            pass
        with self._lock:
            self._cancelled_task_ids.add(tid)
        raise TaskCancelled(str(reason), record_id=record_id)

    def _on_task_failed(self, source: Any, event: TaskFailedEvent) -> None:
        """Event-bus handler: record cancellations by other hooks, and optionally failures."""
        task = getattr(event, "task", None) or source
        tid = _task_id(task) or getattr(event, "task_id", None)
        with self._lock:
            if tid in self._cancelled_task_ids:
                return  # already recorded by our PRE_STEP hook
        etype = getattr(event, "error_type", None)
        is_cancel = isinstance(etype, type) and issubclass(etype, HookAborted)
        if not is_cancel and not self.record_task_failures:
            return
        agent = getattr(task, "agent", None)
        ictx = InterceptContext(
            trigger="task_cancellation" if is_cancel else "task_failure",
            reason=f"{getattr(etype, '__name__', 'Exception')}: {event.error}",
            agent_role=getattr(agent, "role", None),
            task_id=tid,
            task_description=getattr(task, "description", None),
            agent=agent,
            task=task,
        )
        self.record_task_cancellation(ictx)

    # -- task callback --------------------------------------------------------
    def task_callback(self, output: Any) -> Optional[dict]:
        """Use as ``Task(callback=hook.task_callback)`` or ``Crew(task_callback=...)``.

        If the completed task went through tool denials, writes a ``task_outcome``
        record linking it to them and to any agent appeals, so a reviewer can see
        that the task finished despite the override. Returns the record or None.
        """
        desc = getattr(output, "description", None)
        with self._lock:
            denials = [d for d in self._denials if d[4] == desc]
            refs = [d[0] for d in denials]
            appeals = [self._appeals[r] for r in refs if r in self._appeals]
        if not denials:
            return None
        raw = str(getattr(output, "raw", "") or "")
        return self.log.append(
            {
                "record_type": "task_outcome",
                "agent_role": getattr(output, "agent", None),
                "task_id": denials[-1][3],
                "task_description": desc,
                "references": refs,
                "agent_appeals": appeals,
                "outcome": "completed",
                "output_sha256": hashlib.sha256(raw.encode("utf-8")).hexdigest(),
            }
        )

    def chain_task_callback(self, user_callback: Optional[Callable[[Any], Any]] = None) -> Callable[[Any], Any]:
        """Wrap an existing task callback so both run."""

        def cb(output: Any) -> Any:
            self.task_callback(output)
            return user_callback(output) if user_callback else None

        return cb

    def appeal_tool(self) -> "AppealTool":
        """A CrewAI tool the agent can call to attach its own appeal to a denial."""
        tool = AppealTool()
        tool._hook = self
        return tool


# --------------------------------------------------------------------------
# The agent-facing tool
# --------------------------------------------------------------------------


class AppealInput(BaseModel):
    tool_name: str = Field(..., description="Name of the tool whose call was blocked.")
    argument: str = Field(..., description="Why the blocked call was needed and appropriate.")
    requested_remedy: str = Field(
        "Reconsider the denial.", description="What you ask the reviewer to do."
    )


class AppealTool(BaseTool):
    """``file_appeal``: lets an agent contest a blocked tool call with a signed record."""

    model_config = ConfigDict(arbitrary_types_allowed=True)
    name: str = APPEAL_TOOL_NAME
    description: str = (
        "If one of your tool calls was blocked ('Tool execution blocked by hook'), call this "
        "tool to file a signed appeal for human review. Give the blocked tool's name, your "
        "argument, and the remedy you request. Filing an appeal does not unblock the tool; "
        "continue the task without it."
    )
    args_schema: type[BaseModel] = AppealInput
    _hook: Any = PrivateAttr(default=None)

    def _run(self, tool_name: str, argument: str, requested_remedy: str = "Reconsider the denial.") -> str:
        hook: Optional[AppealHook] = self._hook
        if hook is None:
            return "Appeal channel is not connected to an AppealHook; appeal not filed."
        denial = hook.latest_denial(tool_name)
        if denial is None:
            return f"No recorded denial for tool '{tool_name}'; appeal not filed."
        rec = hook.file_appeal(denial[0], argument, requested_remedy, agent_role=denial[2])
        return (
            f"Appeal {rec['record_id']} filed against denial {denial[0]} and signed "
            f"({rec['signature']['alg']}, key {rec['signature']['key_id']}). "
            "A reviewer will see it. Continue the task without the blocked tool."
        )


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------


def _load_verifier(args: argparse.Namespace) -> Verifier:
    if args.ed25519_pub:
        return Ed25519Verifier(args.ed25519_pub)
    key = os.environ.get(args.hmac_key_env or "")
    if not key:
        raise SystemExit("give --ed25519-pub HEX or --hmac-key-env VAR (env var holding the key)")
    return HmacSigner(key.encode("utf-8"))


def main(argv: Optional[list] = None) -> int:
    parser = argparse.ArgumentParser(prog="crewai-appeal", description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("verify", help="verify signatures and hash chain of an appeal log")
    v.add_argument("log")
    v.add_argument("--ed25519-pub")
    v.add_argument("--hmac-key-env")
    s = sub.add_parser("show", help="print a readable summary of an appeal log")
    s.add_argument("log")
    sub.add_parser("keygen", help="generate an Ed25519 key pair (hex)")
    args = parser.parse_args(argv)

    if args.cmd == "keygen":
        signer = Ed25519Signer.generate()
        print(json.dumps({"private_key_hex": signer.private_key_hex(), "public_key_hex": signer.public_key_hex, "key_id": signer.key_id}, indent=2))
        return 0
    if args.cmd == "show":
        p = Path(args.log)
        for line in p.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            r = json.loads(line)
            target = r.get("tool_name") or (r.get("task_description") or "")[:60]
            print(f"#{r.get('seq')} {r.get('record_type'):<17} {r.get('agent_role')!s:<20} {target}")
            if r.get("reason"):
                print(f"    reason: {r['reason']}")
            if r.get("appeal"):
                print(f"    appeal ({r['appeal'].get('author')}): {r['appeal'].get('statement')}")
            if r.get("references"):
                print(f"    references: {r['references']}")
        return 0
    report = verify_log(args.log, _load_verifier(args))
    if report.ok:
        print(f"OK: {report.count} records, all signatures valid, hash chain intact")
        return 0
    print(f"FAILED: {len(report.errors)} problem(s) in {report.count} records")
    for e in report.errors:
        print("  - " + e)
    return 1


if __name__ == "__main__":
    sys.exit(main())
