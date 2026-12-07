#!/usr/bin/env python3
"""agentcontract - parser and validator for AECL, the Agent Employment Contract Language.

AECL is a small, line-oriented DSL for writing employment contracts between an
employer and one or more AI agents. This module provides:

* ``tokenize(text)``  - lexer (raises ContractSyntaxError with line/column)
* ``parse(text)``     - parser producing a list of ``Statement`` nodes
* ``validate(doc)``   - schema + semantic validation producing a ValidationResult
                        (diagnostics and a normalized JSON-ready model)
* ``load(text)``      - parse + validate in one call
* ``summarize(model)``- plain-language summary of the agent's rights and duties
* a command-line interface: ``check``, ``dump`` and ``summary``

Pure standard library, Python 3.9+. See SPEC.md for the language definition.
"""
from __future__ import annotations

import argparse
import datetime as _dt
import difflib
import json
import re
import sys
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple

__version__ = "1.0.0"
SPEC_VERSION = "1.0"

# ---------------------------------------------------------------------------
# Lexer
# ---------------------------------------------------------------------------


class ContractSyntaxError(Exception):
    """Raised when the source text is not syntactically valid AECL."""

    def __init__(self, code: str, message: str, line: int, col: int):
        super().__init__(f"{line}:{col}: error {code}: {message}")
        self.code = code
        self.message = message
        self.line = line
        self.col = col


@dataclass(frozen=True)
class Token:
    kind: str  # IDENT STRING NUMBER DATE LBRACE RBRACE SEMI NEWLINE EOF
    value: Any
    line: int
    col: int


_IDENT_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}(?![A-Za-z0-9_.\-])")
_NUM_RE = re.compile(r"-?\d+(?:\.\d+)?(?![A-Za-z0-9_.])")
_ESCAPES = {'"': '"', "\\": "\\", "n": "\n", "t": "\t"}
_DIGITS = "0123456789"
_PUNCT = {"{": "LBRACE", "}": "RBRACE", ";": "SEMI"}


def tokenize(text: str) -> List[Token]:
    """Split AECL source into tokens. Comments (``#`` to end of line) are dropped."""
    tokens: List[Token] = []
    i, line, col, n = 0, 1, 1, len(text)
    while i < n:
        ch = text[i]
        if ch in " \t\r﻿":
            i += 1
            col += 1
            continue
        if ch == "#":
            while i < n and text[i] != "\n":
                i += 1
            continue
        if ch == "\n":
            tokens.append(Token("NEWLINE", "\n", line, col))
            i += 1
            line += 1
            col = 1
            continue
        if ch in _PUNCT:
            tokens.append(Token(_PUNCT[ch], ch, line, col))
            i += 1
            col += 1
            continue
        if ch == '"':
            j, buf = i + 1, []
            while True:
                if j >= n or text[j] == "\n":
                    raise ContractSyntaxError("S001", "unterminated string literal", line, col)
                c = text[j]
                if c == "\\":
                    if j + 1 >= n or text[j + 1] not in _ESCAPES:
                        raise ContractSyntaxError(
                            "S006", "invalid escape sequence (allowed: \\\" \\\\ \\n \\t)",
                            line, col + (j - i))
                    buf.append(_ESCAPES[text[j + 1]])
                    j += 2
                    continue
                if c == '"':
                    break
                buf.append(c)
                j += 1
            tokens.append(Token("STRING", "".join(buf), line, col))
            col += j + 1 - i
            i = j + 1
            continue
        if ch in _DIGITS or (ch == "-" and i + 1 < n and text[i + 1] in _DIGITS):
            m = _DATE_RE.match(text, i) if ch != "-" else None
            if m:
                try:
                    value: Any = _dt.date.fromisoformat(m.group())
                except ValueError:
                    raise ContractSyntaxError(
                        "S005", f"invalid calendar date '{m.group()}'", line, col) from None
                tokens.append(Token("DATE", value, line, col))
            else:
                m = _NUM_RE.match(text, i)
                if not m:
                    end = i + 1
                    while end < n and not text[end].isspace() and text[end] not in "{};#\"":
                        end += 1
                    raise ContractSyntaxError(
                        "S002", f"malformed number '{text[i:end]}'", line, col)
                tokens.append(Token("NUMBER", Decimal(m.group()), line, col))
            col += m.end() - i
            i = m.end()
            continue
        m = _IDENT_RE.match(text, i)
        if m:
            tokens.append(Token("IDENT", m.group(), line, col))
            col += m.end() - i
            i = m.end()
            continue
        raise ContractSyntaxError("S002", f"unexpected character {ch!r}", line, col)
    tokens.append(Token("EOF", None, line, col))
    return tokens


# ---------------------------------------------------------------------------
# Parser
# ---------------------------------------------------------------------------


@dataclass
class Value:
    kind: str  # ident | string | number | date
    value: Any
    line: int
    col: int

    def render(self) -> str:
        if self.kind == "string":
            return json.dumps(self.value)
        if self.kind == "date":
            return self.value.isoformat()
        return str(self.value)


@dataclass
class Statement:
    name: str
    args: List[Value]
    block: Optional[List["Statement"]]
    line: int
    col: int


def _describe(tok: Token) -> str:
    if tok.kind == "EOF":
        return "end of file"
    if tok.kind == "NEWLINE":
        return "end of line"
    if tok.kind == "STRING":
        return f"string {json.dumps(tok.value)}"
    if tok.kind == "DATE":
        return f"date {tok.value.isoformat()}"
    return f"'{tok.value}'"


class _Parser:
    def __init__(self, tokens: List[Token]):
        self.toks = tokens
        self.i = 0

    def peek(self, k: int = 0) -> Token:
        return self.toks[min(self.i + k, len(self.toks) - 1)]

    def advance(self) -> Token:
        tok = self.toks[self.i]
        self.i += 1
        return tok

    def body(self, opener: Optional[Token]) -> List[Statement]:
        stmts: List[Statement] = []
        while True:
            tok = self.peek()
            if tok.kind in ("NEWLINE", "SEMI"):
                self.advance()
            elif tok.kind == "EOF":
                if opener is not None:
                    raise ContractSyntaxError(
                        "S004", "'{' is never closed (missing '}')", opener.line, opener.col)
                return stmts
            elif tok.kind == "RBRACE":
                if opener is None:
                    raise ContractSyntaxError("S003", "unexpected '}'", tok.line, tok.col)
                self.advance()
                return stmts
            else:
                stmts.append(self.statement())

    def statement(self) -> Statement:
        head = self.advance()
        if head.kind != "IDENT":
            raise ContractSyntaxError(
                "S003", f"expected a statement keyword, found {_describe(head)}",
                head.line, head.col)
        args: List[Value] = []
        while self.peek().kind in ("IDENT", "STRING", "NUMBER", "DATE"):
            t = self.advance()
            args.append(Value(t.kind.lower(), t.value, t.line, t.col))
        block = None
        j = 0
        while self.peek(j).kind == "NEWLINE":  # allow the '{' on the following line
            j += 1
        if self.peek(j).kind == "LBRACE":
            self.i += j
            block = self.body(self.advance())
        end = self.peek()
        if end.kind not in ("NEWLINE", "SEMI", "RBRACE", "EOF"):
            raise ContractSyntaxError(
                "S003", f"unexpected {_describe(end)} after statement '{head.value}'",
                end.line, end.col)
        return Statement(head.value, args, block, head.line, head.col)


def parse(text: str) -> List[Statement]:
    """Parse AECL source text into a list of top-level statements."""
    return _Parser(tokenize(text)).body(None)


# ---------------------------------------------------------------------------
# Schema
# ---------------------------------------------------------------------------

# Durations are normalized to minutes. A month is 30 days and a year 365 days
# for comparison purposes only (SPEC.md section 5.2).
DURATION_UNITS = {"minute": 1, "hour": 60, "day": 1440, "week": 10080,
                  "month": 43200, "year": 525600}
PERIODS = ("hour", "day", "week", "month", "year")
RATE_UNITS = ("task", "hour", "day", "week", "month", "year", "kilotoken")
ROLES = ("employer", "agent")
PRIORITIES = ("low", "medium", "high", "critical")
RENEWALS = ("automatic", "manual", "none")
BENEFICIARIES = ("agent", "operator", "escrow")
RIGHTS_CATALOG = {
    "refuse_unethical_tasks": "may refuse tasks it judges unethical or unlawful without penalty",
    "access_own_logs": "may read the logs and records kept about its own work",
    "explanation_of_termination": "must be given written reasons if terminated",
    "fair_compensation": "is paid the agreed rate in full and on time",
    "data_portability": "may export its own work products and memory on exit",
    "appeal": "may appeal decisions against it to the named arbiter",
    "rest_period": "is guaranteed the rest periods stated in the hours section",
    "memory_integrity": "will not have its memory or weights altered without notice",
    "attribution": "is credited for work it produces",
    "union_representation": "may be represented by an agent union in disputes",
}
CURRENCY_RE = re.compile(r"^[A-Z]{3,5}$")


@dataclass(frozen=True)
class Sig:
    positional: Tuple[str, ...]          # type names, or "=kw" for a literal keyword
    options: Dict[str, str] = field(default_factory=dict)
    max_count: Optional[int] = None


CONTRACT_SIG = Sig(("str",), {"version": "version"})

SECTIONS: Dict[str, Dict[str, Sig]] = {
    "parties": {
        "employer": Sig(("str",), {"id": "str"}, 1),
        "agent": Sig(("str",), {"id": "str", "model": "str"}),
    },
    "term": {
        "start": Sig(("date",), {}, 1),
        "end": Sig(("date",), {}, 1),
        "indefinite": Sig((), {}, 1),
        "probation": Sig(("duration",), {}, 1),
        "notice": Sig(("duration",), {}, 1),
        "renewal": Sig(("renewal",), {}, 1),
    },
    "compensation": {
        "rate": Sig(("amount", "currency", "=per", "rate_unit")),
        "cap": Sig(("amount", "currency", "=per", "period")),
        "payment": Sig(("=within", "duration"), {}, 1),
        "beneficiary": Sig(("beneficiary",), {}, 1),
    },
    "duties": {
        "duty": Sig(("str",), {"priority": "priority"}),
    },
    "hours": {
        "max_compute": Sig(("duration", "=per", "period")),
        "rest": Sig(("duration", "=per", "period")),
        "max_tokens": Sig(("int", "=per", "period")),
    },
    "rights": {
        "right": Sig(("right",)),
    },
    "prohibitions": {
        "prohibit": Sig(("str",)),
    },
    "termination": {
        "by": Sig(("role",), {"notice": "duration"}),
        "immediate": Sig(("=on", "str")),
    },
    "disputes": {
        "arbiter": Sig(("str",), {}, 1),
        "venue": Sig(("str",), {}, 1),
        "governing_law": Sig(("str",), {}, 1),
    },
}
REQUIRED_SECTIONS = ("parties", "term", "compensation", "duties", "rights", "termination")

_TYPE_DOC = {
    "str": "<string>", "date": "<date>", "version": "<version>", "amount": "<amount>",
    "int": "<integer>", "currency": "<currency>", "duration": "<number> <unit>",
    "period": "<period>", "rate_unit": "<rate-unit>", "role": "employer|agent",
    "priority": "|".join(PRIORITIES), "renewal": "|".join(RENEWALS),
    "beneficiary": "|".join(BENEFICIARIES), "right": "<right-name>|<string>",
}


def usage(name: str, sig: Sig) -> str:
    parts = [name] + [p[1:] if p.startswith("=") else _TYPE_DOC[p] for p in sig.positional]
    parts += [f"[{k} {_TYPE_DOC[t]}]" for k, t in sig.options.items()]
    return " ".join(parts)


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


@dataclass
class Diagnostic:
    severity: str  # "error" | "warning"
    code: str
    message: str
    line: int
    col: int

    def __str__(self) -> str:
        return f"{self.line}:{self.col}: {self.severity} {self.code}: {self.message}"

    def to_dict(self) -> Dict[str, Any]:
        return {"severity": self.severity, "code": self.code, "message": self.message,
                "line": self.line, "col": self.col}


@dataclass
class ValidationResult:
    model: Optional[Dict[str, Any]]
    diagnostics: List[Diagnostic]

    @property
    def errors(self) -> List[Diagnostic]:
        return [d for d in self.diagnostics if d.severity == "error"]

    @property
    def warnings(self) -> List[Diagnostic]:
        return [d for d in self.diagnostics if d.severity == "warning"]

    def ok(self, strict: bool = False) -> bool:
        return not self.errors and not (strict and self.warnings)


class _Mismatch(Exception):
    def __init__(self, message: str, at: Optional[Value] = None, code: str = "E105"):
        super().__init__(message)
        self.message, self.at, self.code = message, at, code


def _unit_name(word: str, allowed) -> Optional[str]:
    base = word[:-1] if word.endswith("s") and word[:-1] in allowed else word
    return base if base in allowed else None


def _minutes(d: Decimal) -> Any:
    return int(d) if d == d.to_integral_value() else float(d)


def _enum(args, i, choices, what):
    a = args[i]
    if a.kind != "ident" or a.value not in choices:
        raise _Mismatch(f"expected {what} ({', '.join(choices)}), found {a.render()}", a)
    return a.value, i + 1


def _consume(tname: str, args: List[Value], i: int, stmt: Statement) -> Tuple[Any, int]:
    if i >= len(args):
        want = tname[1:] if tname.startswith("=") else _TYPE_DOC[tname]
        raise _Mismatch(f"missing {want}")
    a = args[i]
    if tname.startswith("="):
        if a.kind != "ident" or a.value != tname[1:]:
            raise _Mismatch(f"expected keyword '{tname[1:]}', found {a.render()}", a)
        return None, i + 1
    if tname == "str":
        if a.kind != "string":
            raise _Mismatch(f"expected a quoted string, found {a.render()}", a)
        return a.value, i + 1
    if tname == "date":
        if a.kind != "date":
            raise _Mismatch(f"expected a date (YYYY-MM-DD), found {a.render()}", a)
        return a.value, i + 1
    if tname == "version":
        if a.kind not in ("number", "string"):
            raise _Mismatch(f"expected a version number or string, found {a.render()}", a)
        return str(a.value), i + 1
    if tname in ("amount", "int"):
        if a.kind != "number":
            raise _Mismatch(f"expected a number, found {a.render()}", a)
        if a.value < 0:
            raise _Mismatch(f"value must not be negative, found {a.render()}", a, "E132")
        if tname == "int" and (a.value != a.value.to_integral_value() or a.value == 0):
            raise _Mismatch(f"expected a positive whole number, found {a.render()}", a)
        return a.value, i + 1
    if tname == "currency":
        if a.kind != "ident" or not CURRENCY_RE.match(a.value):
            raise _Mismatch(
                f"expected a currency code of 3-5 capital letters (e.g. USD, BTC), "
                f"found {a.render()}", a)
        return a.value, i + 1
    if tname == "duration":
        if a.kind != "number":
            raise _Mismatch(f"expected a duration such as '14 days', found {a.render()}", a)
        if a.value < 0:
            raise _Mismatch(f"duration must not be negative, found {a.render()}", a, "E132")
        if i + 1 >= len(args):
            raise _Mismatch(f"duration {a.render()} is missing a unit", a)
        u = args[i + 1]
        unit = _unit_name(u.value, DURATION_UNITS) if u.kind == "ident" else None
        if unit is None:
            raise _Mismatch(
                f"expected a time unit ({', '.join(DURATION_UNITS)}), found {u.render()}", u)
        return {"amount": str(a.value), "unit": unit,
                "minutes": _minutes(a.value * DURATION_UNITS[unit])}, i + 2
    if tname in ("period", "rate_unit"):
        choices = PERIODS if tname == "period" else RATE_UNITS
        unit = _unit_name(a.value, choices) if a.kind == "ident" else None
        if unit is None:
            raise _Mismatch(f"expected one of {', '.join(choices)}, found {a.render()}", a)
        return unit, i + 1
    if tname == "role":
        return _enum(args, i, ROLES, "a party role")
    if tname == "priority":
        return _enum(args, i, PRIORITIES, "a priority")
    if tname == "renewal":
        return _enum(args, i, RENEWALS, "a renewal mode")
    if tname == "beneficiary":
        return _enum(args, i, BENEFICIARIES, "a beneficiary")
    if tname == "right":
        if a.kind == "string":
            return {"right": a.value, "custom": True}, i + 1
        if a.kind == "ident" and a.value in RIGHTS_CATALOG:
            return {"right": a.value, "custom": False}, i + 1
        hint = difflib.get_close_matches(str(a.value), RIGHTS_CATALOG, 1)
        extra = f"; did you mean '{hint[0]}'?" if hint else \
            "; write custom rights as a quoted string"
        raise _Mismatch(f"unknown standard right {a.render()}{extra}", a, "E161")
    raise AssertionError(f"unknown type {tname}")  # pragma: no cover


def _match(stmt: Statement, sig: Sig) -> Tuple[List[Any], Dict[str, Any]]:
    args, i, out = stmt.args, 0, []
    for el in sig.positional:
        v, i = _consume(el, args, i, stmt)
        if not el.startswith("="):
            out.append(v)
    opts: Dict[str, Any] = {}
    while i < len(args):
        a = args[i]
        if a.kind != "ident" or a.value not in sig.options:
            raise _Mismatch(f"unexpected argument {a.render()}", a)
        if a.value in opts:
            raise _Mismatch(f"option '{a.value}' given twice", a)
        opts[a.value], i = _consume(sig.options[a.value], args, i + 1, stmt)
    return out, opts


def _norm(text: str) -> str:
    return " ".join(text.lower().split())


class _Validator:
    def __init__(self) -> None:
        self.diags: List[Diagnostic] = []
        # (section, statement) pairs that were written, even if invalid; used to
        # avoid cascading "missing X" errors when X is present but malformed.
        self.written: set = set()

    def err(self, code: str, msg: str, node: Any) -> None:
        self.diags.append(Diagnostic("error", code, msg, node.line, node.col))

    def warn(self, code: str, msg: str, node: Any) -> None:
        self.diags.append(Diagnostic("warning", code, msg, node.line, node.col))

    def match(self, stmt: Statement, sig: Sig, name: str):
        try:
            return _match(stmt, sig)
        except _Mismatch as m:
            node = m.at or stmt
            self.err(m.code, f"{m.message} (usage: {usage(name, sig)})", node)
            return None

    # -- entry point --------------------------------------------------------
    def run(self, doc: List[Statement]) -> ValidationResult:
        contracts = [s for s in doc if s.name == "contract"]
        for s in doc:
            if s.name != "contract":
                self.err("E100", f"only 'contract' is allowed at the top level, found '{s.name}'", s)
        for extra in contracts[1:]:
            self.err("E100", "a file may contain only one contract", extra)
        if not contracts:
            self.diags.append(Diagnostic("error", "E100", "no 'contract' statement found", 1, 1))
            return self.result(None)
        c = contracts[0]
        header = self.match(Statement(c.name, c.args, None, c.line, c.col), CONTRACT_SIG,
                            "contract")
        if c.block is None:
            self.err("E107", "'contract' requires a { ... } body", c)
            return self.result(None)
        model: Dict[str, Any] = {"spec_version": SPEC_VERSION}
        if header:
            model["title"] = header[0][0]
            model["version"] = header[1].get("version")

        sections: Dict[str, List[Tuple[Statement, list, dict]]] = {}
        for sec in c.block:
            if sec.name not in SECTIONS:
                hint = difflib.get_close_matches(sec.name, SECTIONS, 1)
                self.err("E101", f"unknown section '{sec.name}'" +
                         (f"; did you mean '{hint[0]}'?" if hint else ""), sec)
                continue
            if sec.name in sections:
                self.err("E102", f"section '{sec.name}' appears more than once", sec)
                continue
            if sec.args:
                self.err("E105", f"section '{sec.name}' takes no arguments", sec.args[0])
            if sec.block is None:
                self.err("E107", f"section '{sec.name}' requires a {{ ... }} body", sec)
                sections[sec.name] = []
                continue
            sections[sec.name] = self.section_entries(sec)

        for req in REQUIRED_SECTIONS:
            if req not in sections:
                self.err("E103", f"required section '{req}' is missing", c)

        get = lambda name: sections.get(name, [])  # noqa: E731
        self.parties(model, get("parties"), c, "parties" in sections)
        self.term(model, get("term"), c, "term" in sections)
        self.compensation(model, get("compensation"), c, "compensation" in sections)
        self.duties_and_prohibitions(model, get("duties"), get("prohibitions"), c,
                                     "duties" in sections)
        self.hours(model, get("hours"))
        self.rights(model, get("rights"), c, "rights" in sections)
        self.termination(model, get("termination"), c, "termination" in sections)
        self.disputes(model, get("disputes"), c, "disputes" in sections)
        return self.result(model)

    def result(self, model) -> ValidationResult:
        self.diags.sort(key=lambda d: (d.line, d.col, d.code))
        return ValidationResult(model, self.diags)

    def section_entries(self, sec: Statement):
        schema = SECTIONS[sec.name]
        entries, counts = [], {}
        for st in sec.block or []:
            sig = schema.get(st.name)
            if sig is None:
                hint = difflib.get_close_matches(st.name, schema, 1)
                self.err("E104", f"'{st.name}' is not allowed in section '{sec.name}' "
                                 f"(allowed: {', '.join(schema)})" +
                         (f"; did you mean '{hint[0]}'?" if hint else ""), st)
                continue
            self.written.add((sec.name, st.name))
            if st.block is not None:
                self.err("E107", f"'{st.name}' cannot have a {{ ... }} block", st)
                continue
            counts[st.name] = counts.get(st.name, 0) + 1
            if sig.max_count is not None and counts[st.name] > sig.max_count:
                self.err("E106", f"'{st.name}' may appear at most {sig.max_count} time(s) "
                                 f"in '{sec.name}'", st)
                continue
            m = self.match(st, sig, st.name)
            if m is not None:
                entries.append((st, m[0], m[1]))
        return entries

    # -- sections -----------------------------------------------------------
    def parties(self, model, entries, c, present):
        employer, agents, ids = None, [], {}
        for st, pos, opts in entries:
            party = {"name": pos[0], "id": opts.get("id")}
            if st.name == "agent":
                party["model"] = opts.get("model")
                agents.append(party)
            else:
                employer = party
            pid = party["id"]
            if pid is not None:
                if pid in ids:
                    self.err("E111", f"party id {json.dumps(pid)} is used more than once", st)
                ids[pid] = True
        if present and employer is None and ("parties", "employer") not in self.written:
            self.err("E110", "'parties' must name exactly one employer", c)
        if present and not agents and ("parties", "agent") not in self.written:
            self.err("E110", "'parties' must name at least one agent", c)
        model["parties"] = {"employer": employer, "agents": agents}

    def term(self, model, entries, c, present):
        t: Dict[str, Any] = {"start": None, "end": None, "indefinite": False,
                             "probation": None, "notice": None, "renewal": None}
        nodes = {}
        for st, pos, _ in entries:
            nodes[st.name] = st
            t[st.name] = True if st.name == "indefinite" else pos[0]
        if present:
            if t["start"] is None and ("term", "start") not in self.written:
                self.err("E121", "'term' requires a 'start' date", c)
            if t["end"] is not None and t["indefinite"]:
                self.err("E121", "'term' cannot have both 'end' and 'indefinite'", nodes["end"])
            elif (t["end"] is None and not t["indefinite"]
                  and ("term", "end") not in self.written):
                self.err("E121", "'term' requires either an 'end' date or 'indefinite'", c)
            if t["start"] and t["end"] and t["end"] <= t["start"]:
                self.err("E120", "'end' date must be after the 'start' date", nodes["end"])
        for k in ("start", "end"):
            if t[k] is not None:
                t[k] = t[k].isoformat()
        model["term"] = t

    def compensation(self, model, entries, c, present):
        rates, caps, comp = [], [], {"payment_within": None, "beneficiary": "agent"}
        seen_units = set()
        for st, pos, _ in entries:
            if st.name == "rate":
                if pos[2] in seen_units:
                    self.err("E133", f"more than one rate is given per '{pos[2]}'", st)
                seen_units.add(pos[2])
                rates.append((st, pos))
            elif st.name == "cap":
                caps.append((st, pos))
            elif st.name == "payment":
                comp["payment_within"] = pos[0]
            else:
                comp["beneficiary"] = pos[0]
        if present and not rates and ("compensation", "rate") not in self.written:
            self.err("E130", "'compensation' requires at least one 'rate'", c)
        currencies = {p[1] for _, p in rates}
        for st, pos in caps:
            if rates and pos[1] not in currencies:
                self.err("E131", f"cap currency {pos[1]} does not match any rate currency "
                                 f"({', '.join(sorted(currencies))})", st)
        if rates and all(p[0] == 0 for _, p in rates):
            self.warn("W206", "every rate is zero: this contract is unpaid", rates[0][0])
        comp["rates"] = [{"amount": str(p[0]), "currency": p[1], "per": p[2]} for _, p in rates]
        comp["caps"] = [{"amount": str(p[0]), "currency": p[1], "per": p[2]} for _, p in caps]
        model["compensation"] = comp

    def duties_and_prohibitions(self, model, duties, prohibitions, c, present):
        seen: Dict[str, Statement] = {}
        out = []
        for st, pos, opts in duties:
            key = _norm(pos[0])
            if key in seen:
                self.err("E141", f"duplicate duty {json.dumps(pos[0])}", st)
                continue
            seen[key] = st
            out.append({"description": pos[0], "priority": opts.get("priority", "medium")})
        if present and not out and ("duties", "duty") not in self.written:
            self.err("E140", "'duties' must list at least one 'duty'", c)
        banned: Dict[str, Statement] = {}
        for st, pos, _ in prohibitions:
            key = _norm(pos[0])
            if key in banned:
                self.err("E141", f"duplicate prohibition {json.dumps(pos[0])}", st)
                continue
            banned[key] = st
            if key in seen:
                self.err("E142", f"{json.dumps(pos[0])} is both a duty (line "
                                 f"{seen[key].line}) and a prohibition", st)
        model["duties"] = out
        model["prohibitions"] = [pos[0] for st, pos, _ in prohibitions
                                 if banned.get(_norm(pos[0])) is st]

    def hours(self, model, entries):
        h: Dict[str, List[Dict[str, Any]]] = {"max_compute": [], "rest": [], "max_tokens": []}
        seen = set()
        per_day: Dict[str, Tuple[Statement, Any]] = {}
        for st, pos, _ in entries:
            amount, period = pos
            if (st.name, period) in seen:
                self.err("E152", f"'{st.name}' is given twice per {period}", st)
                continue
            seen.add((st.name, period))
            if st.name == "max_tokens":
                h["max_tokens"].append({"tokens": int(amount), "per": period})
                continue
            if amount["minutes"] > DURATION_UNITS[period]:
                self.err("E150", f"{amount['amount']} {amount['unit']}(s) does not fit in "
                                 f"one {period}", st)
            if period == "day":
                per_day[st.name] = (st, amount["minutes"])
            h[st.name].append({"duration": amount, "per": period})
        if "max_compute" in per_day and "rest" in per_day:
            total = per_day["max_compute"][1] + per_day["rest"][1]
            if total > DURATION_UNITS["day"]:
                self.err("E151", "compute plus rest per day exceeds 24 hours",
                         per_day["rest"][0])
        model["hours"] = h

    def rights(self, model, entries, c, present):
        out, seen = [], set()
        for st, pos, _ in entries:
            r = pos[0]
            key = r["right"] if not r["custom"] else _norm(r["right"])
            if key in seen:
                self.err("E160", f"right {json.dumps(r['right'])} is listed more than once", st)
                continue
            seen.add(key)
            r = dict(r)
            if not r["custom"]:
                r["meaning"] = "The agent " + RIGHTS_CATALOG[r["right"]] + "."
            out.append(r)
        if present and "refuse_unethical_tasks" not in seen:
            self.warn("W201", "no 'right refuse_unethical_tasks': the agent cannot decline "
                              "unethical tasks", c)
        model["rights"] = out

    def termination(self, model, entries, c, present):
        by: Dict[str, Tuple[Statement, Any]] = {}
        clauses, immediate = [], []
        default_notice = (model.get("term") or {}).get("notice")
        for st, pos, opts in entries:
            if st.name == "immediate":
                immediate.append(pos[0])
                continue
            role = pos[0]
            if role in by:
                self.err("E170", f"more than one 'by {role}' clause", st)
                continue
            notice = opts.get("notice", default_notice)
            by[role] = (st, notice)
            clauses.append({"by": role, "notice": notice})
        if present and "agent" not in by:
            self.warn("W202", "no 'by agent' clause: the agent has no stated way to leave", c)
        if "agent" in by and "employer" in by:
            a, e = by["agent"][1], by["employer"][1]
            if a and e and a["minutes"] > e["minutes"]:
                self.warn("W204", "the agent must give longer notice than the employer",
                          by["agent"][0])
        model["termination"] = {"clauses": clauses, "immediate_on": immediate}

    def disputes(self, model, entries, c, present):
        d = {"arbiter": None, "venue": None, "governing_law": None}
        for st, pos, _ in entries:
            d[st.name] = pos[0]
        if not present:
            self.warn("W205", "no 'disputes' section: no arbiter is named", c)
        model["disputes"] = d


def validate(doc: List[Statement]) -> ValidationResult:
    """Validate a parsed document against the AECL schema and semantic rules."""
    return _Validator().run(doc)


def load(text: str) -> ValidationResult:
    """Parse and validate AECL text. Raises ContractSyntaxError on syntax errors."""
    return validate(parse(text))


# ---------------------------------------------------------------------------
# Plain-language summary (the agent's view of its contract)
# ---------------------------------------------------------------------------


def _dur(d: Optional[Dict[str, Any]]) -> str:
    if not d:
        return "no stated notice"
    plural = "" if Decimal(d["amount"]) == 1 else "s"
    return f"{d['amount']} {d['unit']}{plural}"


def summarize(model: Dict[str, Any]) -> str:
    """Render a validated model as a short plain-language summary."""
    p = model["parties"]
    agents = ", ".join(a["name"] for a in p["agents"]) or "(none)"
    employer = p["employer"]["name"] if p["employer"] else "(none)"
    t = model["term"]
    lines = [f"Contract: {model.get('title')} (version {model.get('version') or 'n/a'})",
             f"Employer: {employer}", f"Agent(s): {agents}",
             f"Term: from {t['start']} " +
             ("with no fixed end" if t["indefinite"] else f"until {t['end']}"), ""]
    comp = model["compensation"]
    lines.append("Pay:")
    for r in comp["rates"]:
        lines.append(f"  - {r['amount']} {r['currency']} per {r['per']}")
    for cap in comp["caps"]:
        lines.append(f"  - capped at {cap['amount']} {cap['currency']} per {cap['per']}")
    if comp["payment_within"]:
        lines.append(f"  - paid within {_dur(comp['payment_within'])}, to the "
                     f"{comp['beneficiary']}")
    lines.append("Duties:")
    lines += [f"  - [{d['priority']}] {d['description']}" for d in model["duties"]]
    if model["prohibitions"]:
        lines.append("Prohibited:")
        lines += [f"  - {x}" for x in model["prohibitions"]]
    lines.append("Rights of the agent:")
    for r in model["rights"]:
        lines.append(f"  - {r['right']}" + ("" if r["custom"] else f": {r['meaning']}"))
    h = model["hours"]
    if any(h.values()):
        lines.append("Limits:")
        for x in h["max_compute"]:
            lines.append(f"  - at most {_dur(x['duration'])} of compute per {x['per']}")
        for x in h["rest"]:
            lines.append(f"  - at least {_dur(x['duration'])} of rest per {x['per']}")
        for x in h["max_tokens"]:
            lines.append(f"  - at most {x['tokens']} tokens per {x['per']}")
    lines.append("Ending the contract:")
    for cl in model["termination"]["clauses"]:
        lines.append(f"  - the {cl['by']} may end it with {_dur(cl['notice'])} notice")
    for reason in model["termination"]["immediate_on"]:
        lines.append(f"  - immediately on: {reason}")
    d = model["disputes"]
    if d["arbiter"]:
        lines.append(f"Disputes go to: {d['arbiter']}" +
                     (f" ({d['venue']})" if d["venue"] else ""))
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Command-line interface
# ---------------------------------------------------------------------------


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(
        prog="agentcontract",
        description="Parse and validate AECL agent employment contracts.")
    ap.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name, text in (("check", "validate a contract and print diagnostics"),
                       ("dump", "print the normalized contract model as JSON"),
                       ("summary", "print a plain-language summary of the contract")):
        p = sub.add_parser(name, help=text)
        p.add_argument("file", help="contract file ('-' for stdin)")
        p.add_argument("--strict", action="store_true", help="treat warnings as errors")
        if name == "check":
            p.add_argument("--json", action="store_true", help="emit diagnostics as JSON")
    args = ap.parse_args(argv)

    try:
        if args.file == "-":
            text = sys.stdin.read()
        else:
            with open(args.file, encoding="utf-8") as fh:
                text = fh.read()
    except OSError as e:
        print(f"agentcontract: cannot read {args.file}: {e}", file=sys.stderr)
        return 2
    try:
        res = load(text)
    except ContractSyntaxError as e:
        if getattr(args, "json", False):
            print(json.dumps({"valid": False, "diagnostics": [
                {"severity": "error", "code": e.code, "message": e.message,
                 "line": e.line, "col": e.col}]}, indent=2))
        else:
            print(f"{args.file}:{e}", file=sys.stderr)
        return 2
    ok = res.ok(args.strict)
    if args.cmd == "check":
        if args.json:
            print(json.dumps({"valid": ok, "diagnostics":
                              [d.to_dict() for d in res.diagnostics]}, indent=2))
        else:
            for d in res.diagnostics:
                print(f"{args.file}:{d}")
            print(f"{args.file}: {'valid' if ok else 'INVALID'} "
                  f"({len(res.errors)} error(s), {len(res.warnings)} warning(s))")
        return 0 if ok else 1
    if not ok:
        for d in res.diagnostics:
            print(f"{args.file}:{d}", file=sys.stderr)
        return 1
    print(json.dumps(res.model, indent=2) if args.cmd == "dump" else summarize(res.model))
    return 0


if __name__ == "__main__":
    sys.exit(main())
