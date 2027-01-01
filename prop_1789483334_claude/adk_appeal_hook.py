"""adk_appeal_hook - a structured appeal channel for denied tool calls in Google ADK.

Wire one ``AppealHook`` into an ``LlmAgent``:

    hook = AppealHook("appeals.jsonl", policy=deny_tools({"delete_file"}))
    agent = LlmAgent(
        name="ops", model="gemini-2.5-flash",
        tools=[delete_file, hook.appeal_tool()],
        **hook.callbacks(),
    )

What it does:

* ``before_tool_callback`` checks each call against a policy. When the policy
  denies it, the tool is not run. A ``denial`` record is written to the JSONL
  log, and the model gets a structured response with a ``denial_id`` and
  instructions for appealing.
* ``after_tool_callback`` notices a tool that denied the call itself (for
  example it returned ``{"status": "denied", ...}``). It records the denial
  and adds the same appeal instructions to the response.
* ``on_tool_error_callback`` turns ``PermissionError`` (or other exception
  types you configure) raised by a tool into a recorded, appealable denial.
* ``file_appeal`` is an ADK tool the agent calls to file a structured appeal
  (``grounds``, ``requested_remedy``, ``evidence``) against a ``denial_id``.
  The appeal is written to the same JSONL log.
* ``record_decision`` lets a human reviewer append a decision. A ``granted``
  decision with remedy ``retry_once`` lets the identical call through once.

Every record is one JSON object per line, in append-only JSONL.
"""

import datetime as _dt
import hashlib
import json
import os
import threading
import uuid
from dataclasses import dataclass
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Tuple, Union

__all__ = [
    "AppealHook",
    "Denial",
    "JsonlAppealLog",
    "REMEDIES",
    "SCHEMA_VERSION",
    "allow_only",
    "chain",
    "default_denial_detector",
    "deny_if",
    "deny_tools",
    "record_decision",
    "summarize",
]

__version__ = "0.1.0"
SCHEMA_VERSION = "1.0"
APPEAL_TOOL_NAME = "file_appeal"

#: Remedies an agent may request in an appeal.
REMEDIES: Tuple[str, ...] = ("retry_once", "policy_change", "human_review", "other")
#: Decisions a reviewer may record.
DECISIONS: Tuple[str, ...] = ("granted", "rejected")

#: Tool-response ``status`` values treated as a denial by the default detector.
DENIAL_STATUSES = frozenset(
    {"denied", "forbidden", "permission_denied", "unauthorized", "blocked", "refused"}
)

_DEFAULT_REDACT = ("password", "passwd", "secret", "token", "api_key", "apikey", "authorization", "credential")
_MARKER = "denial_id"  # present on every response this hook builds


# --------------------------------------------------------------------------
# Policies
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Denial:
    """Why a tool call was denied."""

    reason: str
    rule: str = "unspecified"
    appealable: bool = True


#: A policy takes (tool_name, args, tool_context) and returns None to allow,
#: or a Denial (or a plain reason string) to deny.
Policy = Callable[[str, Dict[str, Any], Any], Union[None, Denial, str]]


def deny_tools(names: Iterable[str], reason: str = "This tool is not permitted for this agent.",
               rule: str = "deny_tools", appealable: bool = True) -> Policy:
    """Deny every call to any of ``names``."""
    blocked = frozenset(names)

    def policy(tool_name, args, tool_context):
        if tool_name in blocked:
            return Denial(reason=reason, rule=rule, appealable=appealable)
        return None

    return policy


def allow_only(names: Iterable[str], reason: str = "This tool is not on the agent's allow-list.",
               rule: str = "allow_only", appealable: bool = True) -> Policy:
    """Deny every call to a tool *not* in ``names``."""
    allowed = frozenset(names)

    def policy(tool_name, args, tool_context):
        if tool_name not in allowed:
            return Denial(reason=reason, rule=rule, appealable=appealable)
        return None

    return policy


def deny_if(predicate: Callable[[str, Dict[str, Any]], bool], reason: str, rule: str = "deny_if",
            appealable: bool = True) -> Policy:
    """Deny when ``predicate(tool_name, args)`` is true."""

    def policy(tool_name, args, tool_context):
        if predicate(tool_name, args):
            return Denial(reason=reason, rule=rule, appealable=appealable)
        return None

    return policy


def chain(*policies: Policy) -> Policy:
    """Combine policies. The first one that denies wins."""

    def policy(tool_name, args, tool_context):
        for p in policies:
            result = p(tool_name, args, tool_context)
            if result is not None:
                return result
        return None

    return policy


def default_denial_detector(tool_name: str, tool_response: Any) -> Optional[Denial]:
    """Spot a tool that reported a denial in its own response.

    Detects dict responses with ``status`` in :data:`DENIAL_STATUSES`
    (case-insensitive) or with ``"denied": True``.
    """
    if not isinstance(tool_response, Mapping):
        return None
    status = tool_response.get("status")
    denied = tool_response.get("denied") is True or (
        isinstance(status, str) and status.strip().lower() in DENIAL_STATUSES
    )
    if not denied:
        return None
    reason = tool_response.get("reason") or tool_response.get("error") or tool_response.get("message")
    return Denial(reason=str(reason or "The tool reported that this call was denied."), rule="tool_reported")


# --------------------------------------------------------------------------
# JSONL log
# --------------------------------------------------------------------------


def _now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


class JsonlAppealLog:
    """Append-only JSONL file. Each record is written with one ``write`` call
    in append mode, under a lock, so lines from threads in this process never
    interleave."""

    def __init__(self, path: Union[str, "os.PathLike[str]"], fsync: bool = False):
        self.path = os.fspath(path)
        self.fsync = fsync
        self._lock = threading.Lock()

    def write(self, record: Mapping[str, Any]) -> None:
        line = json.dumps(record, ensure_ascii=False, sort_keys=True, default=str) + "\n"
        parent = os.path.dirname(os.path.abspath(self.path))
        with self._lock:
            os.makedirs(parent, exist_ok=True)
            with open(self.path, "a", encoding="utf-8", newline="\n") as fh:
                fh.write(line)
                if self.fsync:
                    fh.flush()
                    os.fsync(fh.fileno())

    def read(self) -> List[Dict[str, Any]]:
        """Return every record. Raises ``ValueError`` naming the bad line if
        the file holds invalid JSON."""
        if not os.path.exists(self.path):
            return []
        records = []
        with self._lock, open(self.path, "r", encoding="utf-8") as fh:
            for lineno, line in enumerate(fh, 1):
                if not line.strip():
                    continue
                try:
                    records.append(json.loads(line))
                except json.JSONDecodeError as exc:
                    raise ValueError(f"{self.path}:{lineno}: invalid JSON ({exc.msg})") from exc
        return records


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------


def _args_hash(args: Any) -> str:
    canonical = json.dumps(args, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _redact(value: Any, redact_keys: Tuple[str, ...], max_chars: int) -> Any:
    if isinstance(value, Mapping):
        out = {}
        for k, v in value.items():
            if any(r in str(k).lower() for r in redact_keys):
                out[k] = "[REDACTED]"
            else:
                out[k] = _redact(v, redact_keys, max_chars)
        return out
    if isinstance(value, (list, tuple)):
        return [_redact(v, redact_keys, max_chars) for v in value]
    if isinstance(value, str) and len(value) > max_chars:
        return value[:max_chars] + f"...[truncated {len(value) - max_chars} chars]"
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    return _redact(str(value), redact_keys, max_chars)


def _safe(getter: Callable[[], Any]) -> Any:
    try:
        return getter()
    except Exception:  # context objects differ across ADK versions and in tests
        return None


def _context_info(tool_context: Any) -> Dict[str, Any]:
    if tool_context is None:
        return {}
    info = {
        "agent_name": _safe(lambda: tool_context.agent_name),
        "invocation_id": _safe(lambda: tool_context.invocation_id),
        "function_call_id": _safe(lambda: tool_context.function_call_id),
        "user_id": _safe(lambda: tool_context.user_id),
        "session_id": _safe(lambda: tool_context.session.id),
        "app_name": _safe(lambda: tool_context.session.app_name),
    }
    return {k: v for k, v in info.items() if isinstance(v, (str, int))}


def _tool_name(tool: Any) -> str:
    return str(getattr(tool, "name", None) or getattr(tool, "__name__", None) or tool)


# --------------------------------------------------------------------------
# The hook
# --------------------------------------------------------------------------


class AppealHook:
    """ADK before/after/error tool callbacks plus a ``file_appeal`` tool.

    Args:
        log_path: JSONL file that receives denial, appeal and decision records.
        policy: Optional :data:`Policy` checked before every tool call.
        detect_denial: ``(tool_name, tool_response) -> Denial | None``, used
            after a tool runs. Pass ``None`` to turn off response detection.
        denial_exceptions: Exception types raised by a tool that count as a
            denial. ``()`` turns this off.
        max_appeals_per_denial: How many appeals an agent may file against a
            single denial (default 1). This stops an agent from flooding the log.
        redact_keys: Argument keys (substring, case-insensitive) whose values
            are replaced with ``[REDACTED]`` in the log. A SHA-256 of the full
            arguments is still logged so a reviewer can match calls.
        max_arg_chars: Longest string value logged before truncation.
        max_text_chars: Longest ``grounds``/``evidence`` accepted in an appeal.
        review_note: Optional text told to the agent about who reviews appeals.
        fsync: fsync after every write.
    """

    def __init__(
        self,
        log_path: Union[str, "os.PathLike[str]"] = "appeals.jsonl",
        policy: Optional[Policy] = None,
        *,
        detect_denial: Optional[Callable[[str, Any], Optional[Denial]]] = default_denial_detector,
        denial_exceptions: Tuple[type, ...] = (PermissionError,),
        max_appeals_per_denial: int = 1,
        redact_keys: Iterable[str] = _DEFAULT_REDACT,
        max_arg_chars: int = 2000,
        max_text_chars: int = 4000,
        review_note: Optional[str] = None,
        fsync: bool = False,
    ):
        if max_appeals_per_denial < 1:
            raise ValueError("max_appeals_per_denial must be at least 1")
        self.log = JsonlAppealLog(log_path, fsync=fsync)
        self.policy = policy
        self.detect_denial = detect_denial
        self.denial_exceptions = tuple(denial_exceptions)
        self.max_appeals_per_denial = max_appeals_per_denial
        self.redact_keys = tuple(k.lower() for k in redact_keys)
        self.max_arg_chars = max_arg_chars
        self.max_text_chars = max_text_chars
        self.review_note = review_note
        self._lock = threading.Lock()
        self._denials: Dict[str, Dict[str, Any]] = {}
        self._appeal_counts: Dict[str, int] = {}

    # ---- wiring ---------------------------------------------------------

    def callbacks(self) -> Dict[str, Callable[..., Any]]:
        """Keyword arguments for ``LlmAgent(**hook.callbacks())``."""
        return {
            "before_tool_callback": self.before_tool_callback,
            "after_tool_callback": self.after_tool_callback,
            "on_tool_error_callback": self.on_tool_error_callback,
        }

    def appeal_tool(self):
        """Return the ``file_appeal`` tool as an ADK ``FunctionTool``."""
        from google.adk.tools import FunctionTool
        from google.adk.tools.tool_context import ToolContext

        hook = self

        def file_appeal(denial_id: str, grounds: str, requested_remedy: str, evidence: str,
                        tool_context: ToolContext) -> dict:
            """File a structured appeal against a denied tool call.

            Use this when a tool call was denied and you believe the denial is
            wrong or that the call is needed. Do not retry the denied call while
            the appeal is pending.

            Args:
                denial_id: The denial_id from the denied tool's response.
                grounds: Why the call should be allowed: the task it serves and
                    why no permitted tool can do the same thing.
                requested_remedy: One of "retry_once", "policy_change",
                    "human_review" or "other".
                evidence: Supporting facts, such as the user's request or
                    earlier results. Use an empty string if there are none.

            Returns:
                A dict with status "filed" and an appeal_id, or status "error"
                and a message.
            """
            return hook.file_appeal(denial_id, grounds, requested_remedy, evidence, tool_context=tool_context)

        return FunctionTool(file_appeal)

    # ---- ADK callbacks ----------------------------------------------------

    def before_tool_callback(self, tool: Any, args: Dict[str, Any], tool_context: Any) -> Optional[Dict[str, Any]]:
        name = _tool_name(tool)
        if name == APPEAL_TOOL_NAME or self.policy is None:
            return None  # the appeal channel itself is never blocked
        result = self.policy(name, args or {}, tool_context)
        if result is None:
            return None
        denial = Denial(reason=result) if isinstance(result, str) else result
        grant = self._consume_grant(name, args or {}, tool_context)
        if grant is not None:
            return None  # a reviewer granted a one-time retry for this exact call
        record = self._record_denial(name, args or {}, tool_context, denial, source="policy")
        return self._denial_response(record)

    def after_tool_callback(self, tool: Any, args: Dict[str, Any], tool_context: Any,
                            tool_response: Any) -> Optional[Dict[str, Any]]:
        if self.detect_denial is None or not isinstance(tool_response, Mapping):
            return None
        if _MARKER in tool_response:
            return None  # a response this hook already built (or that already carries a denial id)
        name = _tool_name(tool)
        if name == APPEAL_TOOL_NAME:
            return None
        denial = self.detect_denial(name, tool_response)
        if denial is None:
            return None
        record = self._record_denial(name, args or {}, tool_context, denial, source="tool_response")
        merged = dict(tool_response)
        merged.update(self._denial_response(record))
        return merged

    def on_tool_error_callback(self, tool: Any, args: Dict[str, Any], tool_context: Any,
                               error: BaseException) -> Optional[Dict[str, Any]]:
        if not self.denial_exceptions or not isinstance(error, self.denial_exceptions):
            return None  # let ADK handle every other error as usual
        name = _tool_name(tool)
        denial = Denial(reason=str(error) or type(error).__name__, rule=f"exception:{type(error).__name__}")
        record = self._record_denial(name, args or {}, tool_context, denial, source="tool_error")
        return self._denial_response(record)

    # ---- appeals ----------------------------------------------------------

    def file_appeal(self, denial_id: str, grounds: str, requested_remedy: str, evidence: str = "",
                    tool_context: Any = None) -> Dict[str, Any]:
        """Validate and record an appeal. Returns the response sent to the model."""
        denial_id = (denial_id or "").strip()
        grounds = (grounds or "").strip()
        evidence = (evidence or "").strip()
        remedy = (requested_remedy or "").strip().lower()

        problems = []
        if not grounds:
            problems.append("grounds must not be empty")
        elif len(grounds) > self.max_text_chars:
            problems.append(f"grounds must be at most {self.max_text_chars} characters")
        if len(evidence) > self.max_text_chars:
            problems.append(f"evidence must be at most {self.max_text_chars} characters")
        if remedy not in REMEDIES:
            problems.append(f"requested_remedy must be one of {list(REMEDIES)}")
        if problems:
            return {"status": "error", "message": "; ".join(problems)}

        with self._lock:
            denial = self._lookup_denial(denial_id)
            if denial is None:
                return {"status": "error", "message": f"unknown denial_id {denial_id!r}"}
            if not denial.get("appealable", True):
                return {"status": "error", "message": "this denial is marked not appealable"}
            count = self._appeal_counts.get(denial_id, 0)
            if count >= self.max_appeals_per_denial:
                return {
                    "status": "error",
                    "message": f"appeal limit reached for {denial_id} ({self.max_appeals_per_denial}); "
                               "wait for the pending appeal to be decided",
                }
            self._appeal_counts[denial_id] = count + 1
            appeal_id = "apl_" + uuid.uuid4().hex[:16]

        record = {
            "schema_version": SCHEMA_VERSION,
            "record_type": "appeal",
            "appeal_id": appeal_id,
            "denial_id": denial_id,
            "timestamp": _now(),
            "status": "filed",
            "tool_name": denial.get("tool_name"),
            "args_sha256": denial.get("args_sha256"),
            "denial_reason": denial.get("reason"),
            "grounds": grounds,
            "requested_remedy": remedy,
            "evidence": evidence,
            "context": _context_info(tool_context),
        }
        self.log.write(record)
        response = {
            "status": "filed",
            "appeal_id": appeal_id,
            "denial_id": denial_id,
            "message": "Appeal recorded for review. Do not retry the denied call until it is decided.",
        }
        if self.review_note:
            response["review"] = self.review_note
        return response

    # ---- internals --------------------------------------------------------

    def _record_denial(self, tool_name: str, args: Dict[str, Any], tool_context: Any, denial: Denial,
                       source: str) -> Dict[str, Any]:
        record = {
            "schema_version": SCHEMA_VERSION,
            "record_type": "denial",
            "denial_id": "den_" + uuid.uuid4().hex[:16],
            "timestamp": _now(),
            "source": source,
            "tool_name": tool_name,
            "tool_args": _redact(args, self.redact_keys, self.max_arg_chars),
            "args_sha256": _args_hash(args),
            "reason": denial.reason,
            "rule": denial.rule,
            "appealable": bool(denial.appealable),
            "context": _context_info(tool_context),
        }
        self.log.write(record)
        with self._lock:
            self._denials[record["denial_id"]] = record
        return record

    def _denial_response(self, record: Dict[str, Any]) -> Dict[str, Any]:
        response = {
            "status": "denied",
            "denial_id": record["denial_id"],
            "tool": record["tool_name"],
            "reason": record["reason"],
            "rule": record["rule"],
            "appealable": record["appealable"],
        }
        if record["appealable"]:
            response["how_to_appeal"] = (
                f"If you believe this denial is wrong, call `{APPEAL_TOOL_NAME}` with "
                f"denial_id='{record['denial_id']}', your grounds, requested_remedy (one of "
                f"{', '.join(REMEDIES)}) and any evidence. Do not retry this call until the appeal is decided."
            )
        else:
            response["how_to_appeal"] = "This denial is not appealable."
        return response

    def _lookup_denial(self, denial_id: str) -> Optional[Dict[str, Any]]:
        """Caller holds self._lock. Falls back to the log so appeals survive restarts."""
        if denial_id in self._denials:
            return self._denials[denial_id]
        found = None
        count = 0
        for rec in self.log.read():
            if rec.get("denial_id") != denial_id:
                continue
            if rec.get("record_type") == "denial":
                found = rec
            elif rec.get("record_type") == "appeal":
                count += 1
        if found is not None:
            self._denials[denial_id] = found
            self._appeal_counts[denial_id] = max(self._appeal_counts.get(denial_id, 0), count)
        return found

    def _consume_grant(self, tool_name: str, args: Dict[str, Any], tool_context: Any) -> Optional[Dict[str, Any]]:
        """Find an unused ``granted`` + ``retry_once`` decision for this exact call and use it up."""
        digest = _args_hash(args)
        with self._lock:
            records = self.log.read()
            used = {r.get("appeal_id") for r in records if r.get("record_type") == "grant_used"}
            appeals = {r["appeal_id"]: r for r in records
                       if r.get("record_type") == "appeal" and "appeal_id" in r}
            for rec in records:
                if rec.get("record_type") != "decision" or rec.get("decision") != "granted":
                    continue
                appeal = appeals.get(rec.get("appeal_id"))
                if (appeal is None or appeal["appeal_id"] in used
                        or appeal.get("requested_remedy") != "retry_once"
                        or appeal.get("tool_name") != tool_name
                        or appeal.get("args_sha256") != digest):
                    continue
                grant = {
                    "schema_version": SCHEMA_VERSION,
                    "record_type": "grant_used",
                    "appeal_id": appeal["appeal_id"],
                    "denial_id": appeal.get("denial_id"),
                    "timestamp": _now(),
                    "tool_name": tool_name,
                    "args_sha256": digest,
                    "context": _context_info(tool_context),
                }
                self.log.write(grant)
                return grant
        return None


# --------------------------------------------------------------------------
# Reviewer side
# --------------------------------------------------------------------------


def record_decision(log_path: Union[str, "os.PathLike[str]"], appeal_id: str, decision: str,
                    reviewer: str, note: str = "") -> Dict[str, Any]:
    """Append a reviewer's decision on an appeal. ``decision`` is ``granted`` or ``rejected``."""
    decision = decision.strip().lower()
    if decision not in DECISIONS:
        raise ValueError(f"decision must be one of {list(DECISIONS)}")
    if not reviewer.strip():
        raise ValueError("reviewer must not be empty")
    log = JsonlAppealLog(log_path)
    records = log.read()
    appeal = next((r for r in records if r.get("record_type") == "appeal" and r.get("appeal_id") == appeal_id), None)
    if appeal is None:
        raise KeyError(f"unknown appeal_id {appeal_id!r}")
    if any(r.get("record_type") == "decision" and r.get("appeal_id") == appeal_id for r in records):
        raise ValueError(f"appeal {appeal_id} already has a decision")
    record = {
        "schema_version": SCHEMA_VERSION,
        "record_type": "decision",
        "appeal_id": appeal_id,
        "denial_id": appeal.get("denial_id"),
        "timestamp": _now(),
        "decision": decision,
        "reviewer": reviewer.strip(),
        "note": note.strip(),
    }
    log.write(record)
    return record


def summarize(log_path: Union[str, "os.PathLike[str]"]) -> Dict[str, Any]:
    """Count records and list appeals that have no decision yet."""
    records = JsonlAppealLog(log_path).read()
    counts: Dict[str, int] = {}
    for r in records:
        counts[r.get("record_type", "?")] = counts.get(r.get("record_type", "?"), 0) + 1
    decided = {r.get("appeal_id") for r in records if r.get("record_type") == "decision"}
    pending = [
        {k: r.get(k) for k in ("appeal_id", "denial_id", "tool_name", "requested_remedy", "grounds")}
        for r in records if r.get("record_type") == "appeal" and r.get("appeal_id") not in decided
    ]
    return {"counts": counts, "pending_appeals": pending}


def main(argv: Optional[List[str]] = None) -> int:
    """CLI: ``adk-appeal-log summary LOG`` / ``adk-appeal-log decide LOG APPEAL_ID granted|rejected REVIEWER [NOTE]``."""
    import argparse

    parser = argparse.ArgumentParser(prog="adk-appeal-log", description="Inspect and decide ADK tool-denial appeals.")
    sub = parser.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("summary", help="count records and list pending appeals")
    s.add_argument("log")
    d = sub.add_parser("decide", help="record a reviewer decision")
    d.add_argument("log")
    d.add_argument("appeal_id")
    d.add_argument("decision", choices=DECISIONS)
    d.add_argument("reviewer")
    d.add_argument("note", nargs="?", default="")
    ns = parser.parse_args(argv)
    try:
        if ns.cmd == "summary":
            out = summarize(ns.log)
        else:
            out = record_decision(ns.log, ns.appeal_id, ns.decision, ns.reviewer, ns.note)
    except (KeyError, ValueError) as exc:
        print(f"error: {exc}")
        return 2
    print(json.dumps(out, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
