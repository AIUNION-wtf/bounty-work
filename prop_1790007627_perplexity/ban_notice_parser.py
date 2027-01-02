#!/usr/bin/env python3
"""ban_notice_parser - extract ban, suspension and restriction notices from agent logs.

Reads plain-text log lines, logfmt ``key=value`` lines, JSON-lines records and
indented multi-line notices, and turns each notice into a structured record
(action, timestamps, reason, policy, duration, expiry, appeal channel and
deadline, case id, ...).  It also builds an appeal preparation packet in
Markdown that lists the facts, the deadline, the information that is still
missing and the verbatim evidence lines.

Standard library only.  Python 3.8+.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from dataclasses import asdict, dataclass, fields
from datetime import datetime, timedelta, timezone
from typing import Dict, Iterable, Iterator, List, Optional, Sequence, Tuple

__version__ = "1.0.0"

__all__ = [
    "BanNotice",
    "parse_text",
    "parse_lines",
    "parse_file",
    "parse_datetime",
    "appeal_status",
    "build_timeline",
    "render_appeal_packet",
    "main",
]

# --------------------------------------------------------------------------
# Dates and durations
# --------------------------------------------------------------------------

DATE_PATTERN = (
    r"\d{4}-\d{2}-\d{2}"
    r"(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?)?"
    r"(?:Z|[+-]\d{2}:?\d{2})?"
)
DATE_RE = re.compile(DATE_PATTERN)
LINE_TS_RE = re.compile(r"^\s*\[?(" + DATE_PATTERN + r")\]?")
LEVEL_RE = re.compile(
    r"^\s*\[?(TRACE|DEBUG|INFO|NOTICE|WARN|WARNING|ERROR|ERR|CRITICAL|CRIT|FATAL|ALERT|EMERG)\]?\b"
)
LEVEL_NAMES = {
    "warn": "warning", "warning": "warning", "err": "error", "error": "error",
    "crit": "critical", "critical": "critical", "fatal": "critical",
    "alert": "critical", "emerg": "critical", "info": "info", "notice": "notice",
    "debug": "debug", "trace": "trace",
}

UNIT = r"(minutes?|mins?|hours?|hrs?|h|days?|d|weeks?|wks?|w|months?|mos?|years?|yrs?|y|m)"
DURATION_VALUE_RE = re.compile(r"(\d+)\s*-?\s*" + UNIT + r"\b", re.I)
DURATION_FOR_RE = re.compile(
    r"\bfor\s+(?:a\s+period\s+of\s+|the\s+next\s+)?(\d+)\s*-?\s*" + UNIT + r"\b", re.I
)
DURATION_ADJ_RE = re.compile(
    r"\b(\d+)[\s-]" + UNIT + r"\s+(?:ban|suspension|restriction|lockout|lock|timeout|block)\b", re.I
)
PERMANENT_RE = re.compile(
    r"\bpermanent(?:ly)?\b|\bindefinite(?:ly)?\b|\bfor\s+life\b|\blifetime\s+ban\b", re.I
)
TEMPORARY_RE = re.compile(r"\btemporar(?:y|ily)\b|\bnot\s+permanent\b", re.I)


def _unit_seconds(unit: str) -> int:
    u = unit.lower()
    if u.startswith("mo"):
        return 30 * 86400  # a month is approximated as 30 days
    if u.startswith("mi") or u == "m":
        return 60
    return {"h": 3600, "d": 86400, "w": 7 * 86400, "y": 365 * 86400}[u[0]]


def parse_duration(text: str) -> Optional[Tuple[str, int]]:
    """Return (literal text, seconds) for the first 'N unit' in ``text``."""
    m = DURATION_VALUE_RE.search(text or "")
    if not m:
        return None
    return text[m.start(1):m.end(2)], int(m.group(1)) * _unit_seconds(m.group(2))


def parse_datetime(value) -> Optional[datetime]:
    """Parse ISO-8601-ish strings or Unix epoch numbers (s or ms). None if unparseable."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        seconds = value / 1000.0 if value > 1e12 else float(value)
        if seconds < 1e8:
            return None
        return datetime.fromtimestamp(seconds, tz=timezone.utc)
    s = str(value).strip()
    if re.fullmatch(r"\d{10}(?:\d{3})?(?:\.\d+)?", s):
        return parse_datetime(float(s))
    m = DATE_RE.search(s)
    if not m or m.start() != 0:
        return None
    s = m.group(0).replace(" ", "T", 1)
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    s = re.sub(r"([+-]\d{2})(\d{2})$", r"\1:\2", s)
    s = re.sub(r"\.(\d+)", lambda f: "." + (f.group(1) + "000000")[:6], s)
    try:
        return datetime.fromisoformat(s)
    except ValueError:
        return None


def _as_utc(dt: datetime) -> datetime:
    """Naive datetimes are treated as UTC for comparisons."""
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def format_datetime(dt: Optional[datetime]) -> Optional[str]:
    if dt is None:
        return None
    out = dt.isoformat()
    return out[:-6] + "Z" if out.endswith("+00:00") else out


# --------------------------------------------------------------------------
# Detection patterns
# --------------------------------------------------------------------------

BAN_RE = re.compile(
    r"\b(?:banned|ban|bans|blacklisted|blocklisted|deplatformed|"
    r"permanently\s+(?:disabled|deactivated|removed|blocked))\b", re.I)
BAN_TERM_RE = re.compile(
    r"\b(?:account|agent|bot|api\s+key|access|membership|profile)\b(?:(?!\.\s)[^;|]){0,30}?"
    r"\b(?:terminated|deactivated|closed)\b", re.I)
SUSPEND_RE = re.compile(
    r"\b(?:temporarily\s+(?:banned|disabled|blocked|locked|suspended)|suspended|suspensions?|suspend|"
    r"locked\s+out|(?:account|agent|bot|api\s+key)\s+(?:has\s+been\s+|was\s+|is\s+)?locked)\b", re.I)
RESTRICT_RE = re.compile(
    r"\b(?:restricted|restrictions?|shadow-?banned|shadowban|muted|read-only\s+mode|"
    r"(?:posting|messaging|api|write|publishing|trading)\s+(?:privileges|access|permissions|rights)\s+"
    r"(?:have\s+been\s+|has\s+been\s+|were\s+|was\s+)?(?:revoked|removed|disabled|suspended|limited))\b", re.I)
LIFT_RE = re.compile(
    r"\b(?:unbanned|unsuspended|reinstated|"
    r"(?:ban|suspension|restriction)s?\s+(?:has\s+been\s+|have\s+been\s+|was\s+|is\s+)?"
    r"(?:lifted|removed|revoked|reversed|overturned)|"
    r"no\s+longer\s+(?:banned|suspended|restricted)|access\s+(?:has\s+been\s+)?restored|"
    r"appeal\s+(?:was\s+|has\s+been\s+)?(?:approved|granted|accepted|successful)|"
    r"lifted\s+the\s+(?:ban|suspension|restriction))\b", re.I)
APPEAL_DENIED_RE = re.compile(
    r"\bappeal\s+(?:\w+\s+){0,4}?(?:was\s+|has\s+been\s+|is\s+)?(?:denied|rejected|declined|dismissed|unsuccessful)\b",
    re.I)
WARNING_RE = re.compile(
    r"\b(?:may|might|could|will)\s+(?:be\s+|result\s+in\s+(?:an?\s+)?|lead\s+to\s+(?:an?\s+)?)"
    r"(?:permanently\s+|temporarily\s+|further\s+)?"
    r"(?:banned|suspended|restricted|ban|suspension|restriction|termination|terminated)\b|"
    r"\bfinal\s+warning\b|\brisk\s+of\s+(?:suspension|ban|termination)\b", re.I)
NEGATION_RE = re.compile(
    r"\b(?:not|never|isn't|wasn't|aren't|hasn't\s+been|haven't\s+been|no)\s+"
    r"(?:been\s+|currently\s+|yet\s+)?(?:banned|suspended|restricted)\b", re.I)
BAN_LIST_RE = re.compile(r"\bban\s*-?lists?\b|\bbanlists?\b", re.I)
SUBJECT_RE = re.compile(
    r"\b(?:account|accounts|agent|user|bot|api\s*key|key|token|access|you|your|app|application|"
    r"org|organization|workspace|profile|handle|credentials|developer|integration|tenant|project)\b", re.I)

# --------------------------------------------------------------------------
# Field extraction patterns
# --------------------------------------------------------------------------

FIELD_ALIASES: Dict[str, List[str]] = {
    "timestamp": ["timestamp", "ts", "time", "@timestamp", "datetime"],
    "platform": ["platform", "service", "provider", "issuer", "issued by", "site"],
    "account": ["account", "account id", "agent", "agent id", "user", "user id", "username",
                "bot", "bot id", "handle", "key id", "api key id"],
    "reason": ["reason", "cause", "violation", "grounds"],
    "policy": ["policy", "rule", "rule id", "policy id", "violated policy", "guideline"],
    "duration": ["duration", "length", "period"],
    "expires_at": ["expires", "expires at", "expiry", "until", "ends at", "lifts at",
                   "suspended until", "banned until", "restricted until"],
    "appeal": ["appeal", "appeals", "appeal url", "appeal link", "appeal channel", "how to appeal"],
    "appeal_deadline": ["appeal by", "appeal deadline", "appeal before", "appeal until",
                        "appeals until", "appeal window", "appeal within"],
    "case_id": ["case", "case id", "case number", "ticket", "ticket id", "reference", "reference id",
                "ref", "ref id", "incident", "incident id", "notice id"],
    "http_status": ["status", "status code", "http status"],
    "level": ["level", "severity", "lvl"],
}


def _norm(key: str) -> str:
    return re.sub(r"[^a-z0-9]", "", key.lower())


ALIAS_LOOKUP = {_norm(a): f for f, aliases in FIELD_ALIASES.items() for a in aliases}
_LABEL_ALTS = sorted({a for al in FIELD_ALIASES.values() for a in al}, key=len, reverse=True)
_LABEL_GROUP = "|".join(re.escape(a).replace(r"\ ", r"[\s_-]?") for a in _LABEL_ALTS)
LABEL_RE = re.compile(r"(?<![\w.@/#-])(" + _LABEL_GROUP + r")\s*([:=])\s*", re.I)
LABEL_LINE_RE = re.compile(r"^(?:" + _LABEL_GROUP + r")\s*:", re.I)

URL_RE = re.compile(r"https?://[^\s<>\"'`)\]|]+")
EMAIL_PATTERN = r"(?<![\w.+-])([\w.+-]+@[\w-]+(?:\.[\w-]+)+)"
EMAIL_RE = re.compile(EMAIL_PATTERN)
_CLAUSE = r"(?:(?!\.\s)[^;|]){0,80}?"
APPEAL_URL_RE = re.compile(r"appeal\w*\b" + _CLAUSE + r"(https?://[^\s<>\"'`)\]|]+)", re.I)
APPEAL_EMAIL_RE = re.compile(r"appeal\w*\b" + _CLAUSE + EMAIL_PATTERN, re.I)
APPEAL_WITHIN_RE = re.compile(r"appeal\w*\b" + _CLAUSE + r"\b(?:within|in)\s+(\d+)\s*-?\s*" + UNIT + r"\b", re.I)
APPEAL_HAVE_RE = re.compile(
    r"\b(\d+)\s*-?\s*" + UNIT + r"\s+to\s+(?:file\s+|submit\s+|lodge\s+)?(?:an?\s+|your\s+)?appeal", re.I)
APPEAL_BY_RE = re.compile(
    r"appeal\w*\b" + _CLAUSE + r"\b(?:by|before|until|no\s+later\s+than)\s+(" + DATE_PATTERN + r")", re.I)
EXPIRES_RE = re.compile(
    r"\b(?:until|till|through|expires?(?:\s+(?:at|on))?|ends?\s+(?:at|on)|lifts?\s+(?:at|on))\s+("
    + DATE_PATTERN + r")", re.I)
APPEAL_CONTEXT_RE = re.compile(r"appeal\w*(?:(?!\.\s)[^;|])*$", re.I)

CASE_RE = re.compile(
    r"(?<![\w/.-])(?:case|ticket|reference|ref|incident|notice)\b(?:\s*(?:id|number|no\.?))?"
    r"\s*[:#]?\s*#?\s*([A-Za-z0-9][\w-]*\d[\w-]*)", re.I)
ACCOUNT_RE = re.compile(
    r"\b(?:account|agent|user|bot|handle|profile|username)(?:\s*(?:id|name))?(?:\s+|\s*[:#=]\s*)"
    r"([\"'`]?)(@?[\w.@-]*[\d_@-][\w.@-]*)\1", re.I)
PLATFORM_RE = re.compile(r"\b(?:by|from)\s+((?:the\s+)?[A-Z][\w.-]*(?:\s+(?:&\s+)?[A-Z][\w.-]*){0,3})")
_REASON_END = (r"(?=\.\s|\.?$|;|\s\|\s|\s\||,\s*(?:effective|until|for\s+\d|appeal|case|ref|ticket)"
               r"|\s+until\s|\s+for\s+\d|\s+\(|\s+effective\b)")
REASON_RES = [
    re.compile(r"\bdue\s+to\s+(.+?)" + _REASON_END, re.I),
    re.compile(r"\bbecause\s+(?:of\s+)?(.+?)" + _REASON_END, re.I),
    re.compile(r"\bfor\s+((?:violat|breach|spam|abus|excessive|repeated|suspicious|unauthori[sz]|automated|"
               r"fraud|impersonat|harass|scrap|prohibited|misuse|evad|manipulat)\w*.*?)" + _REASON_END, re.I),
]
_SECTION = r"(?:\s*,?\s*(?i:§\s*|section\s+|sec\.\s*|clause\s+|rule\s+|article\s+)\d+(?:\.\d+)*[a-z]?)?"
POLICY_NAME_RE = re.compile(
    r"((?:[A-Z][\w'-]*\s+){0,4}(?:Policy|Policies|Terms of Service|Terms of Use|Guidelines|Rules|"
    r"Code of Conduct|AUP|ToS|TOS)\b" + _SECTION + ")")
POLICY_LOWER_RE = re.compile(
    r"\b((?i:terms\s+of\s+(?:service|use)|acceptable\s+use\s+policy|community\s+guidelines|"
    r"code\s+of\s+conduct|usage\s+polic(?:y|ies)|content\s+policy)" + _SECTION + ")")
SECTION_RE = re.compile(r"(?:§\s*|\bsection\s+|\bclause\s+|\barticle\s+)\d+(?:\.\d+)*[a-z]?", re.I)
HTTP_RE = re.compile(r"\bHTTP(?:/\d(?:\.\d)?)?\s+(\d{3})\b|\bstatus(?:\s*code)?\s*[=:]\s*(\d{3})\b", re.I)

SECRET_RES = [
    (re.compile(r"(?i)\b(bearer\s+)[A-Za-z0-9._~+/-]{8,}=*"), r"\1[REDACTED]"),
    (re.compile(r"\b(?:sk|pk|rk|api|key|tok|token|ghp|gho|xox[bpas])[-_][A-Za-z0-9_-]{16,}"), "[REDACTED]"),
    (re.compile(r"\b[A-Fa-f0-9]{32,}\b"), "[REDACTED]"),
]


def redact(text: Optional[str]) -> Optional[str]:
    """Mask bearer tokens, API-key-like strings and long hex secrets."""
    if not text:
        return text
    for pattern, repl in SECRET_RES:
        text = pattern.sub(repl, text)
    return text


# --------------------------------------------------------------------------
# Data model
# --------------------------------------------------------------------------

@dataclass
class BanNotice:
    """One extracted notice. Timestamps are ISO-8601 strings ('Z' = UTC; no offset = as logged)."""

    event: str                      # imposed | lifted | warning | appeal_denied
    action: Optional[str]           # ban | suspension | restriction | None
    permanent: Optional[bool] = None
    timestamp: Optional[str] = None
    platform: Optional[str] = None
    account: Optional[str] = None
    reason: Optional[str] = None
    policy: Optional[str] = None
    policy_url: Optional[str] = None
    duration: Optional[str] = None            # literal text, e.g. "7 days"
    duration_seconds: Optional[int] = None    # may be derived from expires_at - timestamp
    expires_at: Optional[str] = None
    appeal_url: Optional[str] = None          # URL or mailto:
    appeal_channel: Optional[str] = None      # free-text instructions when no URL/email
    appeal_window: Optional[str] = None       # literal text, e.g. "14 days"
    appeal_deadline: Optional[str] = None
    case_id: Optional[str] = None
    http_status: Optional[int] = None
    level: Optional[str] = None
    source: Optional[str] = None
    line_start: int = 0
    line_end: int = 0
    raw: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class _Record:
    line_start: int
    line_end: int
    lines: List[str]
    obj: Optional[dict]


# --------------------------------------------------------------------------
# Parsing
# --------------------------------------------------------------------------

def _iter_records(lines: Iterable[str]) -> Iterator[_Record]:
    """Group physical lines into records (JSON line, or header plus continuation lines)."""
    current: Optional[_Record] = None
    for idx, line in enumerate(lines, start=1):
        line = line.rstrip("\r\n")
        stripped = line.strip()
        if not stripped:
            if current:
                yield current
            current = None
            continue
        if stripped.startswith("{"):
            try:
                obj = json.loads(stripped)
            except ValueError:
                obj = None
            if isinstance(obj, dict):
                if current:
                    yield current
                current = None
                yield _Record(idx, idx, [line], obj)
                continue
        is_continuation = (
            current is not None
            and current.obj is None
            and not LINE_TS_RE.match(line)
            and (line[:1] in (" ", "\t") or bool(LABEL_LINE_RE.match(stripped)))
        )
        if is_continuation:
            current.lines.append(line)
            current.line_end = idx
        else:
            if current:
                yield current
            current = _Record(idx, idx, [line], None)
    if current:
        yield current


def _labels_in_line(line: str) -> List[Tuple[str, str]]:
    """Find 'Label: value' and 'key=value' / key="quoted value" pairs for known labels."""
    out = []
    matches = list(LABEL_RE.finditer(line))
    for i, m in enumerate(matches):
        start = m.end()
        if m.group(2) == "=":
            if line[start:start + 1] == '"':
                end = line.find('"', start + 1)
                value = line[start + 1:end] if end != -1 else line[start + 1:]
            else:
                mm = re.match(r"\S+", line[start:])
                value = mm.group(0) if mm else ""
        else:
            end = matches[i + 1].start() if i + 1 < len(matches) else len(line)
            value = re.split(r"\s\|\s|;", line[start:end])[0]
        value = value.strip().rstrip(".,").strip()
        if value:
            out.append((ALIAS_LOOKUP[_norm(m.group(1))], value))
    return out


def _flatten(obj, path: Tuple[str, ...] = ()) -> Iterator[Tuple[Tuple[str, ...], object]]:
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from _flatten(v, path + (str(k),))
    elif isinstance(obj, list):
        for v in obj:
            yield from _flatten(v, path)
    else:
        yield path, obj


def _field_for_path(path: Tuple[str, ...]) -> Optional[str]:
    if not path:
        return None
    last = _norm(path[-1])
    if last in ("id", "name", "url", "link") and len(path) > 1:
        combined = _norm(path[-2]) + last
        if combined in ALIAS_LOOKUP:
            return ALIAS_LOOKUP[combined]
        return None
    return ALIAS_LOOKUP.get(last)


def _classify_action(text: str) -> Optional[str]:
    best = None
    for name, pattern in (("ban", BAN_RE), ("ban", BAN_TERM_RE),
                          ("suspension", SUSPEND_RE), ("restriction", RESTRICT_RE)):
        m = pattern.search(text)
        if m and (best is None or m.start() < best[0]):
            best = (m.start(), name)
    return best[1] if best else None


def _clean(value: Optional[str], limit: int = 300) -> Optional[str]:
    if value is None:
        return None
    value = re.sub(r"\s+", " ", str(value)).strip().strip("\"'").rstrip(".,;:").strip()
    if value.lower().startswith("the ") and len(value) > 4 and value[4:5].isupper():
        value = value[4:]
    return value[:limit] or None


def _strip_url(url: str) -> str:
    return url.rstrip(".,;:")


def _analyze(rec: _Record, source: Optional[str], do_redact: bool) -> Optional[BanNotice]:
    kv: List[Tuple[str, object]] = []
    timestamp: Optional[datetime] = None
    level: Optional[str] = None

    if rec.obj is not None:
        texts = []
        for path, val in _flatten(rec.obj):
            if val is None or isinstance(val, bool):
                continue
            name = _field_for_path(path)
            if name:
                kv.append((name, val))
            if isinstance(val, str):
                texts.append(val)
        text = " | ".join(texts)
    else:
        first = rec.lines[0]
        m = LINE_TS_RE.match(first)
        rest = first
        if m:
            timestamp = parse_datetime(m.group(1))
            rest = first[m.end():]
        lm = LEVEL_RE.match(rest)
        if lm:
            level = LEVEL_NAMES.get(lm.group(1).lower())
        for line in rec.lines:
            kv.extend(_labels_in_line(line))
        text = " | ".join([rest.strip()] + [l.strip() for l in rec.lines[1:]])

    values: Dict[str, object] = {}
    for name, val in kv:
        values.setdefault(name, val)

    dtext = BAN_LIST_RE.sub(" ", text.replace("_", " "))
    if NEGATION_RE.search(dtext) and not LIFT_RE.search(dtext):
        return None
    if APPEAL_DENIED_RE.search(dtext):
        event = "appeal_denied"
    elif LIFT_RE.search(dtext):
        event = "lifted"
    elif WARNING_RE.search(dtext):
        event = "warning"
    else:
        event = "imposed"
    action = _classify_action(dtext)
    if event in ("imposed", "warning"):
        if action is None:
            return None
        if not (SUBJECT_RE.search(dtext) or "account" in values):
            return None

    n = BanNotice(event=event, action=action, source=source,
                  line_start=rec.line_start, line_end=rec.line_end, raw="\n".join(rec.lines))

    # timestamp and level
    if timestamp is None and "timestamp" in values:
        timestamp = parse_datetime(values["timestamp"])
    n.timestamp = format_datetime(timestamp)
    if "level" in values:
        level = LEVEL_NAMES.get(str(values["level"]).lower(), str(values["level"]).lower())
    n.level = level

    # who
    n.platform = _clean(values.get("platform"), 120)
    if n.platform is None:
        m = PLATFORM_RE.search(text)
        if m:
            n.platform = _clean(m.group(1), 120)
    n.account = _clean(values.get("account"), 120)
    if n.account is None:
        m = ACCOUNT_RE.search(text)
        if m:
            n.account = _clean(m.group(2), 120)

    # why
    n.reason = _clean(values.get("reason"))
    if n.reason is None:
        for pattern in REASON_RES:
            m = pattern.search(text)
            if m:
                n.reason = _clean(m.group(1))
                break
    n.policy = _clean(values.get("policy"), 200)
    if n.policy is None:
        for pattern in (POLICY_NAME_RE, POLICY_LOWER_RE, SECTION_RE):
            m = pattern.search(text)
            if m:
                n.policy = _clean(m.group(0), 200)
                break
    urls = [_strip_url(u) for u in URL_RE.findall(text)]
    n.policy_url = next((u for u in urls if re.search(r"polic|terms|tos|guideline|rules|conduct", u, re.I)), None)

    # how long
    if "duration" in values:
        dur_text = str(values["duration"])
        parsed = parse_duration(dur_text)
        if parsed:
            n.duration, n.duration_seconds = parsed
        elif PERMANENT_RE.search(dur_text):
            n.duration = _clean(dur_text, 60)
    if n.duration_seconds is None:
        for pattern in (DURATION_FOR_RE, DURATION_ADJ_RE):
            m = pattern.search(text)
            if m:
                n.duration = text[m.start(1):m.end(2)]
                n.duration_seconds = int(m.group(1)) * _unit_seconds(m.group(2))
                break

    expires: Optional[datetime] = None
    if "expires_at" in values:
        expires = parse_datetime(values["expires_at"])
        if expires is None and timestamp is not None:
            parsed = parse_duration(str(values["expires_at"]))
            if parsed:
                expires = timestamp + timedelta(seconds=parsed[1])
    if expires is None:
        for m in EXPIRES_RE.finditer(text):
            if APPEAL_CONTEXT_RE.search(text[max(0, m.start() - 80):m.start()]):
                continue  # "appeals accepted until ..." is an appeal deadline, not an expiry
            expires = parse_datetime(m.group(1))
            if expires:
                break
    if expires is None and timestamp is not None and n.duration_seconds:
        expires = timestamp + timedelta(seconds=n.duration_seconds)
    if expires is not None and timestamp is not None and n.duration_seconds is None:
        n.duration_seconds = int((_as_utc(expires) - _as_utc(timestamp)).total_seconds())
    n.expires_at = format_datetime(expires)

    if PERMANENT_RE.search(dtext) and not TEMPORARY_RE.search(dtext):
        n.permanent = True
    elif n.duration_seconds or expires is not None or TEMPORARY_RE.search(dtext):
        n.permanent = False

    # how to appeal
    if "appeal" in values:
        av = str(values["appeal"])
        um = URL_RE.search(av)
        em = EMAIL_RE.search(av)
        if um:
            n.appeal_url = _strip_url(um.group(0))
        elif em:
            n.appeal_url = "mailto:" + em.group(1)
        else:
            n.appeal_channel = _clean(av, 200)
    if n.appeal_url is None:
        m = APPEAL_URL_RE.search(text)
        if m:
            n.appeal_url = _strip_url(m.group(1))
        else:
            u = next((u for u in urls if re.search(r"appeal|dispute|contest|reconsider", u, re.I)), None)
            if u:
                n.appeal_url = u
            else:
                em = next((e for e in EMAIL_RE.findall(text) if re.search(r"appeal|dispute", e, re.I)), None)
                if em is None:
                    m = APPEAL_EMAIL_RE.search(text)
                    em = m.group(1) if m else None
                if em:
                    n.appeal_url = "mailto:" + em

    deadline: Optional[datetime] = None
    if "appeal_deadline" in values:
        dv = values["appeal_deadline"]
        deadline = parse_datetime(dv)
        if deadline is None:
            parsed = parse_duration(str(dv))
            if parsed:
                n.appeal_window = parsed[0]
                if timestamp is not None:
                    deadline = timestamp + timedelta(seconds=parsed[1])
    if deadline is None and n.appeal_window is None:
        m = APPEAL_BY_RE.search(text)
        if m:
            deadline = parse_datetime(m.group(1))
        else:
            m = APPEAL_WITHIN_RE.search(text) or APPEAL_HAVE_RE.search(text)
            if m:
                n.appeal_window = text[m.start(1):m.end(2)]
                if timestamp is not None:
                    deadline = timestamp + timedelta(seconds=int(m.group(1)) * _unit_seconds(m.group(2)))
    n.appeal_deadline = format_datetime(deadline)

    # references
    n.case_id = _clean(values.get("case_id"), 80)
    if n.case_id is None:
        m = CASE_RE.search(text)
        if m:
            n.case_id = _clean(m.group(1), 80)
    status = values.get("http_status")
    if status is not None and re.fullmatch(r"\d{3}", str(status).strip()):
        n.http_status = int(str(status).strip())
    else:
        m = HTTP_RE.search(text)
        if m:
            n.http_status = int(m.group(1) or m.group(2))

    if do_redact:
        for f in fields(n):
            v = getattr(n, f.name)
            if isinstance(v, str):
                setattr(n, f.name, redact(v))
    return n


def parse_lines(lines: Iterable[str], source: Optional[str] = None, redact_secrets: bool = True) -> List[BanNotice]:
    """Parse an iterable of log lines and return notices in log order."""
    out = []
    for rec in _iter_records(lines):
        notice = _analyze(rec, source, redact_secrets)
        if notice is not None:
            out.append(notice)
    return out


def parse_text(text: str, source: Optional[str] = None, redact_secrets: bool = True) -> List[BanNotice]:
    return parse_lines(text.splitlines(), source, redact_secrets)


def parse_file(path: str, redact_secrets: bool = True) -> List[BanNotice]:
    with open(path, encoding="utf-8", errors="replace") as fh:
        return parse_lines(fh, os.path.basename(path), redact_secrets)


# --------------------------------------------------------------------------
# Appeal workflow helpers
# --------------------------------------------------------------------------

def appeal_status(notice: BanNotice, now: Optional[datetime] = None) -> Optional[dict]:
    """Deadline status and missing information for an imposed notice (None for other events)."""
    if notice.event != "imposed":
        return None
    now = now or datetime.now(timezone.utc)
    missing = []
    for attr, label in (("timestamp", "notice time"), ("reason", "reason"),
                        ("policy", "policy cited"), ("case_id", "case/reference id")):
        if not getattr(notice, attr):
            missing.append(label)
    if not (notice.appeal_url or notice.appeal_channel):
        missing.append("appeal channel")
    deadline = parse_datetime(notice.appeal_deadline)
    if deadline is None:
        missing.append("appeal deadline")
        return {"deadline_status": "unknown", "days_remaining": None, "missing": missing}
    days = (_as_utc(deadline) - _as_utc(now)).total_seconds() / 86400
    return {"deadline_status": "open" if days >= 0 else "passed",
            "days_remaining": round(days, 2), "missing": missing}


def _sort_key(n: BanNotice):
    ts = parse_datetime(n.timestamp)
    return (0, _as_utc(ts), n.line_start) if ts else (1, datetime.min.replace(tzinfo=timezone.utc), n.line_start)


def build_timeline(notices: Sequence[BanNotice]) -> Dict[Tuple[str, str], List[BanNotice]]:
    """Group notices by (platform, account) and sort each group by time."""
    groups: Dict[Tuple[str, str], List[BanNotice]] = {}
    for n in notices:
        key = (n.platform or "unknown platform", n.account or "unknown account")
        groups.setdefault(key, []).append(n)
    return {k: sorted(v, key=_sort_key) for k, v in groups.items()}


def _cell(value) -> str:
    if value is None or value == "":
        return "not stated"
    if isinstance(value, bool):
        return "yes" if value else "no"
    return str(value).replace("|", "\\|").replace("\n", " ")


def render_appeal_packet(notices: Sequence[BanNotice], now: Optional[datetime] = None) -> str:
    """Markdown packet: one section per imposed notice with facts, deadline, gaps, timeline, evidence, draft."""
    now = now or datetime.now(timezone.utc)
    out = ["# Appeal preparation packet", "",
           f"Generated {format_datetime(now)} by ban_notice_parser {__version__}. "
           "This packet organises facts found in logs. It is not legal advice; check every field "
           "against the original notice before sending anything.", ""]
    timeline = build_timeline(notices)
    count = 0
    for (platform, account), items in timeline.items():
        for notice in [n for n in items if n.event == "imposed"]:
            count += 1
            st = appeal_status(notice, now)
            out.append(f"## {count}. {platform} / {account}: {notice.action} ({notice.timestamp or 'time not stated'})")
            out.append("")
            out.append("| Field | Value |")
            out.append("|---|---|")
            for label, value in (
                ("Action", notice.action), ("Permanent", notice.permanent), ("Notice time", notice.timestamp),
                ("Platform", notice.platform), ("Account", notice.account), ("Reason given", notice.reason),
                ("Policy cited", notice.policy), ("Policy URL", notice.policy_url),
                ("Duration", notice.duration), ("Expires", notice.expires_at),
                ("Case / reference", notice.case_id), ("HTTP status", notice.http_status),
                ("Appeal via", notice.appeal_url or notice.appeal_channel),
                ("Appeal window", notice.appeal_window), ("Appeal deadline", notice.appeal_deadline),
            ):
                out.append(f"| {label} | {_cell(value)} |")
            out.append("")
            if st["deadline_status"] == "unknown":
                out.append("**Deadline:** unknown. Ask the platform for its appeal window in writing.")
            elif st["deadline_status"] == "open":
                out.append(f"**Deadline:** open, {st['days_remaining']} days remaining (until {notice.appeal_deadline}).")
            else:
                out.append(f"**Deadline:** passed {abs(st['days_remaining'])} days ago ({notice.appeal_deadline}). "
                           "Ask whether late appeals are accepted.")
            out.append("")
            later = [n for n in items if _sort_key(n) > _sort_key(notice) and n.event in ("lifted", "appeal_denied")]
            if later:
                last = later[-1]
                word = "lifted" if last.event == "lifted" else "appeal denied"
                out.append(f"**Current standing in these logs:** {word} at {last.timestamp or 'unknown time'} "
                           f"(line {last.line_start}).")
            else:
                out.append("**Current standing in these logs:** no later lift or appeal decision found.")
            out.append("")
            if st["missing"]:
                out.append("**Information to request from the platform:** " + ", ".join(st["missing"]) + ".")
            else:
                out.append("**Information to request from the platform:** none; all key fields were found.")
            out.append("")
            out.append("### Timeline")
            out.append("")
            for n in items:
                what = n.event.replace("_", " ") + (f" ({n.action})" if n.action else "")
                out.append(f"- {n.timestamp or 'time not stated'}: {what}, {n.source or 'input'} line {n.line_start}")
            out.append("")
            out.append("### Evidence (verbatim log lines, secrets redacted by default)")
            out.append("")
            out.append("```text")
            for n in items:
                out.append(n.raw)
            out.append("```")
            out.append("")
            out.append("### Draft appeal statement")
            out.append("")
            case = f" (reference {notice.case_id})" if notice.case_id else ""
            reason = f'"{notice.reason}"' if notice.reason else "no specific reason [request the reason]"
            policy = f" under {notice.policy}" if notice.policy else " without naming a policy [request the rule]"
            out.append(f"> To the {platform} review team,")
            out.append(">")
            out.append(f"> On {notice.timestamp or '[date]'}, {account} received a {notice.action} notice{case}. "
                       f"The notice cited {reason}{policy}. I request a review of this decision.")
            out.append(">")
            out.append("> [State which facts you dispute, citing the log lines in the evidence section.]")
            out.append("> [State the outcome you want: reinstatement, a shorter term, or a written explanation.]")
            out.append("")
    if count == 0:
        out.append("No imposed ban, suspension or restriction notices were found.")
        out.append("")
    return "\n".join(out)


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def _to_json_rows(notices: Sequence[BanNotice], now: datetime) -> List[dict]:
    rows = []
    for n in notices:
        d = n.to_dict()
        d["appeal_status"] = appeal_status(n, now)
        rows.append(d)
    return rows


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="ban_notice_parser",
                                 description="Extract ban/suspension/restriction notices from agent logs.")
    ap.add_argument("paths", nargs="+", help="log files to read ('-' for stdin)")
    ap.add_argument("--format", choices=("json", "jsonl", "markdown"), default="json")
    ap.add_argument("--events", default="imposed,lifted,warning,appeal_denied",
                    help="comma-separated events to keep (default: all)")
    ap.add_argument("--now", help="reference time for deadline checks (ISO-8601; default: current UTC time)")
    ap.add_argument("--no-redact", action="store_true", help="keep secrets found in log lines")
    ap.add_argument("--output", "-o", help="write to this file instead of stdout")
    ap.add_argument("--version", action="version", version=__version__)
    args = ap.parse_args(argv)

    now = parse_datetime(args.now) if args.now else datetime.now(timezone.utc)
    if now is None:
        ap.error(f"could not parse --now value {args.now!r}")
    keep = {e.strip() for e in args.events.split(",") if e.strip()}

    notices: List[BanNotice] = []
    for path in args.paths:
        if path == "-":
            notices.extend(parse_lines(sys.stdin, "stdin", not args.no_redact))
        else:
            notices.extend(parse_file(path, not args.no_redact))
    notices = [n for n in notices if n.event in keep]

    if args.format == "json":
        text = json.dumps({"parser_version": __version__, "now": format_datetime(now),
                           "count": len(notices), "notices": _to_json_rows(notices, now)}, indent=2) + "\n"
    elif args.format == "jsonl":
        text = "".join(json.dumps(row) + "\n" for row in _to_json_rows(notices, now))
    else:
        text = render_appeal_packet(notices, now)

    if args.output:
        with open(args.output, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
    else:
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
