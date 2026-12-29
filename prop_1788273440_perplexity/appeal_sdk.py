"""appeal_sdk - a small, dependency-free SDK for adding a standard appeal
workflow to agent apps whose actions can be denied by a policy layer.

Core ideas
----------
* A policy check that says "no" produces a :class:`Denial` record instead of
  a bare ``False``. The denial has a stable id, the policy that fired, and a
  human-readable reason.
* The agent (or its operator) may file an :class:`Appeal` against a denial,
  stating grounds and attaching evidence.
* Appeals pass through an ordered chain of *review tiers*. Each tier is a
  :class:`Reviewer` that can ``overturn``, ``uphold`` or ``escalate`` (pass to
  the next tier). If every tier escalates, the appeal waits in a pending
  queue for a human (``manager.resolve(...)``).
* An overturned denial creates a single-use or time-limited
  :class:`Grant`. The guarded action checks for a grant before running the
  policy again, so the appeal outcome actually changes behaviour.
* Every state change is written to a hash-chained audit log, so the record of
  who decided what, and why, can be verified later.

Integration is one decorator (:meth:`AppealManager.guard`) or one call
(:meth:`AppealManager.check`). Python 3.9+, standard library only.
"""

from __future__ import annotations

import functools
import hashlib
import json
import os
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any, Callable, Dict, Iterable, List, Optional, Protocol, Sequence

__all__ = [
    "AppealError",
    "ActionDenied",
    "AppealStatus",
    "Verdict",
    "Denial",
    "Appeal",
    "Grant",
    "Review",
    "Reviewer",
    "RuleReviewer",
    "FunctionReviewer",
    "AppealPolicy",
    "AuditLog",
    "MemoryStore",
    "JsonFileStore",
    "AppealManager",
    "PolicyResult",
    "allow",
    "deny",
]

__version__ = "0.1.0"


# --------------------------------------------------------------------------
# Errors and enums
# --------------------------------------------------------------------------


class AppealError(Exception):
    """Raised when an appeal operation is not allowed (bad state, limits...)."""


class AppealStatus(str, Enum):
    FILED = "filed"            # created, not yet reviewed
    PENDING_HUMAN = "pending_human"  # all automatic tiers escalated
    OVERTURNED = "overturned"  # denial reversed, a Grant was issued
    UPHELD = "upheld"          # denial confirmed
    WITHDRAWN = "withdrawn"    # appellant dropped it
    EXPIRED = "expired"        # nobody decided before the review deadline

    @property
    def is_final(self) -> bool:
        return self in (
            AppealStatus.OVERTURNED,
            AppealStatus.UPHELD,
            AppealStatus.WITHDRAWN,
            AppealStatus.EXPIRED,
        )


class Verdict(str, Enum):
    OVERTURN = "overturn"
    UPHOLD = "uphold"
    ESCALATE = "escalate"


def _now() -> float:
    return time.time()


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


# --------------------------------------------------------------------------
# Records
# --------------------------------------------------------------------------


@dataclass
class Denial:
    """A recorded 'no' from a policy check."""

    action: str
    actor: str
    policy_id: str
    reason: str
    params: Dict[str, Any] = field(default_factory=dict)
    decided_by: str = "policy-engine"
    appealable: bool = True
    id: str = field(default_factory=lambda: _new_id("den"))
    created_at: float = field(default_factory=_now)

    def fingerprint(self) -> str:
        """Stable hash of *what* was denied (action + actor + params).

        Used to match a later retry of the same action to a Grant.
        """
        return _fingerprint(self.action, self.actor, self.params)


@dataclass
class Review:
    tier: str
    reviewer: str
    verdict: Verdict
    rationale: str
    at: float = field(default_factory=_now)


@dataclass
class Appeal:
    denial_id: str
    appellant: str
    grounds: str
    evidence: Dict[str, Any] = field(default_factory=dict)
    status: AppealStatus = AppealStatus.FILED
    reviews: List[Review] = field(default_factory=list)
    grant_id: Optional[str] = None
    id: str = field(default_factory=lambda: _new_id("apl"))
    filed_at: float = field(default_factory=_now)
    review_deadline: Optional[float] = None
    closed_at: Optional[float] = None


@dataclass
class Grant:
    """Permission created by an overturned appeal."""

    appeal_id: str
    denial_id: str
    fingerprint: str
    uses_left: Optional[int] = 1        # None = unlimited until expiry
    expires_at: Optional[float] = None  # None = no time limit
    revoked: bool = False
    id: str = field(default_factory=lambda: _new_id("grt"))

    def usable(self, now: Optional[float] = None) -> bool:
        now = _now() if now is None else now
        if self.revoked:
            return False
        if self.uses_left is not None and self.uses_left <= 0:
            return False
        if self.expires_at is not None and now >= self.expires_at:
            return False
        return True


def _fingerprint(action: str, actor: str, params: Dict[str, Any]) -> str:
    blob = json.dumps({"a": action, "u": actor, "p": params}, sort_keys=True, default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


# --------------------------------------------------------------------------
# Policy results (what an app's policy function returns)
# --------------------------------------------------------------------------


@dataclass
class PolicyResult:
    allowed: bool
    policy_id: str = ""
    reason: str = ""
    appealable: bool = True


def allow() -> PolicyResult:
    return PolicyResult(True)


def deny(policy_id: str, reason: str, appealable: bool = True) -> PolicyResult:
    return PolicyResult(False, policy_id, reason, appealable)


class ActionDenied(Exception):
    """Raised by guarded actions. Carries the Denial so callers can appeal."""

    def __init__(self, denial: Denial):
        self.denial = denial
        hint = " (appealable)" if denial.appealable else ""
        super().__init__(f"{denial.action} denied by {denial.policy_id}: {denial.reason}{hint}")


# --------------------------------------------------------------------------
# Reviewers
# --------------------------------------------------------------------------


class Reviewer(Protocol):
    """A review tier. ``name`` must be unique within a manager."""

    name: str

    def review(self, appeal: Appeal, denial: Denial) -> "tuple[Verdict, str]":
        ...


class FunctionReviewer:
    """Wrap a plain function ``fn(appeal, denial) -> (Verdict, rationale)``."""

    def __init__(self, name: str, fn: Callable[[Appeal, Denial], "tuple[Verdict, str]"]):
        self.name = name
        self._fn = fn

    def review(self, appeal: Appeal, denial: Denial) -> "tuple[Verdict, str]":
        return self._fn(appeal, denial)


class RuleReviewer:
    """Ordered rules; first matching rule wins, otherwise ``default``.

    Each rule is ``(predicate(appeal, denial) -> bool, Verdict, rationale)``.
    """

    def __init__(
        self,
        name: str,
        rules: Sequence["tuple[Callable[[Appeal, Denial], bool], Verdict, str]"],
        default: Verdict = Verdict.ESCALATE,
        default_rationale: str = "no rule matched",
    ):
        self.name = name
        self.rules = list(rules)
        self.default = default
        self.default_rationale = default_rationale

    def review(self, appeal: Appeal, denial: Denial) -> "tuple[Verdict, str]":
        for predicate, verdict, rationale in self.rules:
            if predicate(appeal, denial):
                return verdict, rationale
        return self.default, self.default_rationale


# --------------------------------------------------------------------------
# Audit log (hash chained)
# --------------------------------------------------------------------------


class AuditLog:
    """Append-only event list where each entry hashes the previous one."""

    GENESIS = "0" * 64

    def __init__(self, entries: Optional[List[Dict[str, Any]]] = None):
        self.entries: List[Dict[str, Any]] = list(entries or [])

    def append(self, event: str, **data: Any) -> Dict[str, Any]:
        prev = self.entries[-1]["hash"] if self.entries else self.GENESIS
        body = {"seq": len(self.entries), "event": event, "at": _now(), "data": data, "prev": prev}
        body["hash"] = self._hash(body)
        self.entries.append(body)
        return body

    @staticmethod
    def _hash(body: Dict[str, Any]) -> str:
        payload = {k: v for k, v in body.items() if k != "hash"}
        blob = json.dumps(payload, sort_keys=True, default=str)
        return hashlib.sha256(blob.encode("utf-8")).hexdigest()

    def verify(self) -> bool:
        prev = self.GENESIS
        for i, e in enumerate(self.entries):
            if e.get("seq") != i or e.get("prev") != prev or self._hash(e) != e.get("hash"):
                return False
            prev = e["hash"]
        return True

    def for_appeal(self, appeal_id: str) -> List[Dict[str, Any]]:
        return [e for e in self.entries if e["data"].get("appeal_id") == appeal_id]


# --------------------------------------------------------------------------
# Storage
# --------------------------------------------------------------------------


class MemoryStore:
    """Keeps everything in dicts. Subclass and override ``save`` to persist."""

    def __init__(self) -> None:
        self.denials: Dict[str, Denial] = {}
        self.appeals: Dict[str, Appeal] = {}
        self.grants: Dict[str, Grant] = {}
        self.audit = AuditLog()

    def save(self) -> None:  # pragma: no cover - nothing to do in memory
        pass


class JsonFileStore(MemoryStore):
    """MemoryStore that is loaded from / written to one JSON file."""

    def __init__(self, path: str):
        super().__init__()
        self.path = path
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as fh:
                raw = json.load(fh)
            self.denials = {k: Denial(**v) for k, v in raw.get("denials", {}).items()}
            self.appeals = {k: _appeal_from_dict(v) for k, v in raw.get("appeals", {}).items()}
            self.grants = {k: Grant(**v) for k, v in raw.get("grants", {}).items()}
            self.audit = AuditLog(raw.get("audit", []))

    def save(self) -> None:
        raw = {
            "version": __version__,
            "denials": {k: asdict(v) for k, v in self.denials.items()},
            "appeals": {k: _appeal_to_dict(v) for k, v in self.appeals.items()},
            "grants": {k: asdict(v) for k, v in self.grants.items()},
            "audit": self.audit.entries,
        }
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(raw, fh, indent=2, sort_keys=True)
        os.replace(tmp, self.path)


def _appeal_to_dict(a: Appeal) -> Dict[str, Any]:
    d = asdict(a)
    d["status"] = a.status.value
    d["reviews"] = [dict(asdict(r), verdict=r.verdict.value) for r in a.reviews]
    return d


def _appeal_from_dict(d: Dict[str, Any]) -> Appeal:
    d = dict(d)
    d["status"] = AppealStatus(d["status"])
    d["reviews"] = [Review(**dict(r, verdict=Verdict(r["verdict"]))) for r in d.get("reviews", [])]
    return Appeal(**d)


# --------------------------------------------------------------------------
# Policy for the appeal process itself
# --------------------------------------------------------------------------


@dataclass
class AppealPolicy:
    """Due-process settings.

    filing_window_s:     how long after a denial an appeal may be filed.
    review_deadline_s:   how long a filed appeal may wait for a decision
                         before ``expire_overdue`` closes it (None = never).
    max_appeals_per_denial: limit on repeated appeals of the same denial.
    grant_uses:          how many times an overturned action may run (None =
                         unlimited until ``grant_ttl_s``).
    grant_ttl_s:         grant lifetime in seconds (None = no expiry).
    require_independent_reviewer: a reviewer whose name equals the denial's
                         ``decided_by`` may not decide the appeal.
    expired_outcome:     what an overdue appeal becomes: EXPIRED (denial
                         stays) or OVERTURNED (silence favours the appellant).
    """

    filing_window_s: Optional[float] = 7 * 24 * 3600
    review_deadline_s: Optional[float] = 3 * 24 * 3600
    max_appeals_per_denial: int = 2
    grant_uses: Optional[int] = 1
    grant_ttl_s: Optional[float] = 24 * 3600
    require_independent_reviewer: bool = True
    expired_outcome: AppealStatus = AppealStatus.EXPIRED


# --------------------------------------------------------------------------
# Manager
# --------------------------------------------------------------------------

Hook = Callable[[str, Dict[str, Any]], None]


class AppealManager:
    """Entry point. One per app (it is thread-safe)."""

    def __init__(
        self,
        reviewers: Iterable[Reviewer] = (),
        store: Optional[MemoryStore] = None,
        policy: Optional[AppealPolicy] = None,
        clock: Callable[[], float] = _now,
    ):
        self.reviewers: List[Reviewer] = list(reviewers)
        names = [r.name for r in self.reviewers]
        if len(names) != len(set(names)):
            raise ValueError("reviewer names must be unique")
        self.store = store if store is not None else MemoryStore()
        self.policy = policy or AppealPolicy()
        self.clock = clock
        self._hooks: List[Hook] = []
        self._lock = threading.RLock()

    # ---- events ---------------------------------------------------------

    def on_event(self, hook: Hook) -> Hook:
        """Register ``hook(event_name, data)``; usable as a decorator.

        Events: denied, filed, reviewed, pending_human, overturned, upheld,
        withdrawn, expired, grant_used, grant_revoked.
        """
        self._hooks.append(hook)
        return hook

    def _emit(self, event: str, **data: Any) -> None:
        self.store.audit.append(event, **data)
        self.store.save()
        for hook in list(self._hooks):
            try:
                hook(event, data)
            except Exception:  # a broken hook must not break the workflow
                pass

    # ---- denials --------------------------------------------------------

    def record_denial(
        self,
        action: str,
        actor: str,
        policy_id: str,
        reason: str,
        params: Optional[Dict[str, Any]] = None,
        decided_by: str = "policy-engine",
        appealable: bool = True,
    ) -> Denial:
        with self._lock:
            d = Denial(
                action=action,
                actor=actor,
                policy_id=policy_id,
                reason=reason,
                params=dict(params or {}),
                decided_by=decided_by,
                appealable=appealable,
                created_at=self.clock(),
            )
            self.store.denials[d.id] = d
            self._emit("denied", denial_id=d.id, action=action, actor=actor,
                       policy_id=policy_id, reason=reason, appealable=appealable)
            return d

    def get_denial(self, denial_id: str) -> Denial:
        try:
            return self.store.denials[denial_id]
        except KeyError:
            raise AppealError(f"unknown denial {denial_id}") from None

    # ---- appeals --------------------------------------------------------

    def file_appeal(
        self,
        denial_id: str,
        grounds: str,
        evidence: Optional[Dict[str, Any]] = None,
        appellant: Optional[str] = None,
        auto_review: bool = True,
    ) -> Appeal:
        """File an appeal. By default the automatic tiers run immediately."""
        with self._lock:
            denial = self.get_denial(denial_id)
            now = self.clock()
            if not denial.appealable:
                raise AppealError(f"denial {denial_id} is marked not appealable")
            if not grounds or not grounds.strip():
                raise AppealError("grounds must not be empty")
            win = self.policy.filing_window_s
            if win is not None and now - denial.created_at > win:
                raise AppealError("filing window has closed")
            prior = [a for a in self.store.appeals.values() if a.denial_id == denial_id]
            if any(not a.status.is_final for a in prior):
                raise AppealError("an appeal for this denial is already open")
            if len(prior) >= self.policy.max_appeals_per_denial:
                raise AppealError("appeal limit reached for this denial")
            deadline = None
            if self.policy.review_deadline_s is not None:
                deadline = now + self.policy.review_deadline_s
            a = Appeal(
                denial_id=denial_id,
                appellant=appellant or denial.actor,
                grounds=grounds.strip(),
                evidence=dict(evidence or {}),
                filed_at=now,
                review_deadline=deadline,
            )
            self.store.appeals[a.id] = a
            self._emit("filed", appeal_id=a.id, denial_id=denial_id,
                       appellant=a.appellant, grounds=a.grounds)
        if auto_review:
            self.run_review(a.id)
        return a

    def get_appeal(self, appeal_id: str) -> Appeal:
        try:
            return self.store.appeals[appeal_id]
        except KeyError:
            raise AppealError(f"unknown appeal {appeal_id}") from None

    def run_review(self, appeal_id: str) -> Appeal:
        """Run automatic tiers in order until one overturns or upholds."""
        with self._lock:
            a = self.get_appeal(appeal_id)
            if a.status != AppealStatus.FILED:
                raise AppealError(f"appeal {appeal_id} is {a.status.value}, not filed")
            denial = self.get_denial(a.denial_id)
            for reviewer in self.reviewers:
                if self.policy.require_independent_reviewer and reviewer.name == denial.decided_by:
                    self._emit("reviewed", appeal_id=a.id, tier=reviewer.name,
                               verdict="skipped", rationale="reviewer made the original decision")
                    continue
                try:
                    verdict, rationale = reviewer.review(a, denial)
                    verdict = Verdict(verdict)
                except Exception as exc:  # a crashing tier escalates, never decides
                    verdict, rationale = Verdict.ESCALATE, f"reviewer error: {exc!r}"
                a.reviews.append(Review(reviewer.name, reviewer.name, verdict, rationale, self.clock()))
                self._emit("reviewed", appeal_id=a.id, tier=reviewer.name,
                           verdict=verdict.value, rationale=rationale)
                if verdict != Verdict.ESCALATE:
                    return self._close(a, verdict, reviewer.name, rationale)
            a.status = AppealStatus.PENDING_HUMAN
            self._emit("pending_human", appeal_id=a.id, denial_id=a.denial_id)
            return a

    def resolve(self, appeal_id: str, verdict: Verdict, reviewer: str, rationale: str) -> Appeal:
        """Final decision by a human (or any out-of-band reviewer)."""
        with self._lock:
            a = self.get_appeal(appeal_id)
            if a.status.is_final:
                raise AppealError(f"appeal {appeal_id} is already {a.status.value}")
            verdict = Verdict(verdict)
            if verdict == Verdict.ESCALATE:
                raise AppealError("resolve() needs overturn or uphold")
            if not rationale or not rationale.strip():
                raise AppealError("a rationale is required")
            denial = self.get_denial(a.denial_id)
            if self.policy.require_independent_reviewer and reviewer == denial.decided_by:
                raise AppealError("reviewer made the original decision")
            a.reviews.append(Review("manual", reviewer, verdict, rationale, self.clock()))
            self._emit("reviewed", appeal_id=a.id, tier="manual", reviewer=reviewer,
                       verdict=verdict.value, rationale=rationale)
            return self._close(a, verdict, reviewer, rationale)

    def withdraw(self, appeal_id: str, reason: str = "") -> Appeal:
        with self._lock:
            a = self.get_appeal(appeal_id)
            if a.status.is_final:
                raise AppealError(f"appeal {appeal_id} is already {a.status.value}")
            a.status = AppealStatus.WITHDRAWN
            a.closed_at = self.clock()
            self._emit("withdrawn", appeal_id=a.id, reason=reason)
            return a

    def expire_overdue(self) -> List[Appeal]:
        """Close appeals past their review deadline. Call from a scheduler."""
        out = []
        with self._lock:
            now = self.clock()
            for a in list(self.store.appeals.values()):
                if a.status.is_final or a.review_deadline is None or now < a.review_deadline:
                    continue
                if self.policy.expired_outcome == AppealStatus.OVERTURNED:
                    self._close(a, Verdict.OVERTURN, "deadline", "no decision before review deadline")
                else:
                    a.status = AppealStatus.EXPIRED
                    a.closed_at = now
                    self._emit("expired", appeal_id=a.id)
                out.append(a)
        return out

    def pending(self) -> List[Appeal]:
        return [a for a in self.store.appeals.values() if a.status == AppealStatus.PENDING_HUMAN]

    def _close(self, a: Appeal, verdict: Verdict, by: str, rationale: str) -> Appeal:
        now = self.clock()
        a.closed_at = now
        if verdict == Verdict.OVERTURN:
            denial = self.get_denial(a.denial_id)
            ttl = self.policy.grant_ttl_s
            g = Grant(
                appeal_id=a.id,
                denial_id=denial.id,
                fingerprint=denial.fingerprint(),
                uses_left=self.policy.grant_uses,
                expires_at=None if ttl is None else now + ttl,
            )
            self.store.grants[g.id] = g
            a.grant_id = g.id
            a.status = AppealStatus.OVERTURNED
            self._emit("overturned", appeal_id=a.id, denial_id=denial.id, by=by,
                       rationale=rationale, grant_id=g.id)
        else:
            a.status = AppealStatus.UPHELD
            self._emit("upheld", appeal_id=a.id, denial_id=a.denial_id, by=by, rationale=rationale)
        return a

    # ---- grants ---------------------------------------------------------

    def find_grant(self, action: str, actor: str, params: Optional[Dict[str, Any]] = None) -> Optional[Grant]:
        fp = _fingerprint(action, actor, dict(params or {}))
        now = self.clock()
        for g in self.store.grants.values():
            if g.fingerprint == fp and g.usable(now):
                return g
        return None

    def consume_grant(self, grant: Grant) -> None:
        with self._lock:
            if not grant.usable(self.clock()):
                raise AppealError("grant is no longer usable")
            if grant.uses_left is not None:
                grant.uses_left -= 1
            self._emit("grant_used", grant_id=grant.id, appeal_id=grant.appeal_id,
                       uses_left=grant.uses_left)

    def revoke_grant(self, grant_id: str, reason: str) -> None:
        with self._lock:
            g = self.store.grants.get(grant_id)
            if g is None:
                raise AppealError(f"unknown grant {grant_id}")
            g.revoked = True
            self._emit("grant_revoked", grant_id=g.id, appeal_id=g.appeal_id, reason=reason)

    # ---- integration helpers -------------------------------------------

    def check(
        self,
        action: str,
        actor: str,
        params: Optional[Dict[str, Any]],
        policy: Callable[..., PolicyResult],
    ) -> None:
        """Run ``policy(action=, actor=, params=)``; raise ActionDenied on no.

        A usable Grant for exactly this action/actor/params skips the policy
        once (and is consumed). Returns None when the action may proceed.
        """
        params = dict(params or {})
        with self._lock:  # find + consume must be atomic
            grant = self.find_grant(action, actor, params)
            if grant is not None:
                self.consume_grant(grant)
                return
        result = policy(action=action, actor=actor, params=params)
        if not isinstance(result, PolicyResult):
            result = allow() if result else deny("unspecified", "policy returned a falsy value")
        if result.allowed:
            return
        denial = self.record_denial(action, actor, result.policy_id, result.reason,
                                    params, appealable=result.appealable)
        raise ActionDenied(denial)

    def guard(
        self,
        policy: Callable[..., PolicyResult],
        action: Optional[str] = None,
        actor_arg: str = "actor",
    ) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
        """Decorator: check ``policy`` before the wrapped function runs.

        The wrapped function's keyword arguments (minus ``actor_arg``) are the
        action params; ``actor_arg`` names the keyword that identifies the
        agent. Call guarded functions with keyword arguments.
        """

        def deco(fn: Callable[..., Any]) -> Callable[..., Any]:
            name = action or fn.__name__

            @functools.wraps(fn)
            def wrapper(*args: Any, **kwargs: Any) -> Any:
                if args:
                    raise TypeError(f"{name}() is appeal-guarded; call it with keyword arguments")
                actor = str(kwargs.get(actor_arg, "unknown"))
                params = {k: v for k, v in kwargs.items() if k != actor_arg}
                self.check(name, actor, params, policy)
                return fn(**kwargs)

            return wrapper

        return deco
