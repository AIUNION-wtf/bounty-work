#!/usr/bin/env python3
"""Agent Consent Audit Parser.

Extracts AI-agent consent clauses from contracts, terms of service and
notices, pulls out the scope / duration / revocation terms that each clause
relies on, and runs rule-based checks for missing or problematic terms.

Pure Python standard library (3.8+). No network access, no model calls:
every finding is produced by a documented, deterministic rule.

Usage:
    python consent_audit.py audit CONTRACT.txt [MORE.txt ...] [--format md|json] [--fail-on error|warning|never]
    python consent_audit.py samples samples.json [--format md|json] [--out FILE]
    python consent_audit.py rules
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import asdict, dataclass, field
from typing import Dict, Iterable, List, Optional, Tuple

__version__ = "1.0.0"

SEVERITY_ORDER = {"info": 0, "warning": 1, "error": 2}

# --------------------------------------------------------------------------
# Rule catalogue
# --------------------------------------------------------------------------

RULES: Dict[str, Dict[str, str]] = {
    "CA001": {
        "name": "missing-revocation",
        "severity": "error",
        "summary": "Consent clause gives no way to withdraw, revoke or opt out of the consent.",
        "basis": "GDPR Art. 7(3): right to withdraw consent at any time; as easy to withdraw as to give.",
    },
    "CA002": {
        "name": "revocation-without-mechanism",
        "severity": "warning",
        "summary": "A right to revoke is mentioned but no concrete method (settings, email, written notice, URL...) is given.",
        "basis": "GDPR Art. 7(3): withdrawal must be as easy as giving consent, which requires a usable route.",
    },
    "CA003": {
        "name": "irrevocable-consent",
        "severity": "error",
        "summary": "Consent is declared irrevocable or withdrawal is expressly denied.",
        "basis": "GDPR Art. 7(3): right to withdraw consent at any time.",
    },
    "CA004": {
        "name": "missing-scope",
        "severity": "error",
        "summary": "Consent clause states no purpose, permitted actions or limits, or only open-ended ones.",
        "basis": "GDPR Art. 4(11) ('specific, informed'); Recital 32 and 42 (consent tied to identified purposes).",
    },
    "CA005": {
        "name": "open-ended-scope",
        "severity": "warning",
        "summary": "Scope language is open-ended ('any purpose', 'without limitation', 'sole discretion'...).",
        "basis": "GDPR Art. 4(11) ('specific'); Recital 32 (with multiple purposes, consent should be given for all of them).",
    },
    "CA006": {
        "name": "missing-duration",
        "severity": "error",
        "summary": "Consent clause states no duration, expiry or end event.",
        "basis": "Delegation best practice: an agent's authority should end at a known time or event (see README).",
    },
    "CA007": {
        "name": "perpetual-duration",
        "severity": "error",
        "summary": "Consent is perpetual, indefinite, or survives termination.",
        "basis": "Delegation best practice; combined with GDPR Art. 7(3) where personal data is involved.",
    },
    "CA008": {
        "name": "duration-until-revoked-only",
        "severity": "info",
        "summary": "Consent lasts only 'until revoked'; there is no automatic expiry, so revocation is the only end.",
        "basis": "Delegation best practice (see README).",
    },
    "CA009": {
        "name": "implied-consent",
        "severity": "warning",
        "summary": "Consent is inferred from continued use, silence, inactivity, a pre-ticked box or failure to opt out.",
        "basis": "GDPR Recital 32: silence, pre-ticked boxes or inactivity should not constitute consent.",
    },
    "CA010": {
        "name": "unilateral-modification",
        "severity": "warning",
        "summary": "The other party may change the consent or its scope at any time / without notice.",
        "basis": "Interpretation of GDPR Art. 4(11) ('specific, informed'): a later, undisclosed change was not consented to.",
    },
    "CA011": {
        "name": "unrestricted-onward-delegation",
        "severity": "warning",
        "summary": "Authority or data may pass to third parties, sub-agents or affiliates without a stated limit or fresh consent.",
        "basis": "GDPR Recital 42 (identity of the controller must be known); delegation best practice.",
    },
    "CA012": {
        "name": "no-agent-consent-clause",
        "severity": "info",
        "summary": "No AI-agent consent clause was detected in the document.",
        "basis": "Informational: nothing to audit, or the clause uses wording the parser does not recognise.",
    },
}

# --------------------------------------------------------------------------
# Patterns
# --------------------------------------------------------------------------

I = re.IGNORECASE

CONSENT_RE = re.compile(
    r"\b(consent(s|ed|ing)?|authori[sz](e|es|ed|ing|ation|ations)|permission|permit(s|ted)?|"
    r"opt(s|ed)?[- ]?in|agree(s|d)?\s+(to|that)|hereby\s+(grants?|allows?)|(you|I|we)\s+(grant|allow))\b",
    I,
)
# Consent used as a condition ("without your prior written consent"), not as a grant.
CONSENT_CONDITION_RE = re.compile(
    r"\b((without|unless\s+\w+\s+(give|gives|obtains?)|(with|after)\s+(the\s+)?(\w+['’]s\s+|your\s+|its\s+)?prior)"
    r"\s+(the\s+)?(\w+['’]s\s+|your\s+|its\s+)?(prior\s+|express\s+|separate\s+)?(written\s+)?"
    r"(consent|authori[sz]ation|permission|approval))",
    I,
)
CONSENT_WORD_RE = re.compile(r"\b(consent|authori[sz]|permission|mandate|delegat)", I)

AGENT_RE = re.compile(
    r"((?-i:\bAI\b)|\bA\.I\.|\bartificial intelligence\b|\bagents?\b|\bagentic\b|\bautomated\b|"
    r"\bautomation\b|\b(chat)?bots?\b|\bmachine[- ]learning\b|\blanguage models?\b|(?-i:\bLLMs?\b)|"
    r"\balgorithm(s|ic)?\b|\bon (your|my|its|their) behalf\b)",
    I,
)
# Boilerplate where "agents" means human representatives, not AI agents.
HUMAN_AGENT_RE = re.compile(
    r"\b((officers|employees|directors|contractors|representatives|affiliates|successors|assigns|"
    r"subsidiaries|licensors),?\s+(and|or|&)\s+(its\s+|their\s+)?agents|agents\s+(and|or)\s+"
    r"(employees|representatives|assigns)|real estate agents?|travel agents?|registered agents?|"
    r"agent for service)\b",
    I,
)

REVOCATION_RE = re.compile(
    r"\b(withdraw(s|n|al|ing)?|revok(e|es|ed|ing)|revocation|rescind(s|ed)?|opt(s|ed)?[- ]?out|"
    r"cancel(s|led|ling)?\s+(your|the|this|its|any)\s+(consent|authori[sz]ation|permission|mandate)|"
    r"terminat(e|es|ion of)\s+(your|the|this|its|any)\s+(consent|authori[sz]ation|permission|mandate)|"
    r"(turn|switch)(ing)?\s+off|disabl(e|ing)\s+(the\s+)?(agent|feature|assistant|automation)|"
    r"deactivat(e|ing)|pause\s+or\s+revoke)\b",
    I,
)
IRREVOCABLE_RE = re.compile(
    r"\b(irrevocabl[ey]|non[- ]?revocable|(may|can|shall|will)\s*not\s+(be\s+)?(withdraw|withdrawn|revok|"
    r"rescind|cancel)\w*|cannot\s+(be\s+)?(withdraw|withdrawn|revok|rescind|cancel)\w*|"
    r"no\s+right\s+to\s+(withdraw|revoke|opt[- ]?out))",
    I,
)
REVOCATION_MECHANISM_RE = re.compile(
    r"([\w.+-]+@[\w-]+(\.[\w-]+)+|https?://[^\s)]*[\w/]|\bwww\.[^\s)]*[\w/]|\b(account|privacy|agent)\s+settings\b|\bsettings\s+(page|menu|panel)\b|"
    r"\bdashboard\b|\bwritten notice\b|\bin writing\b|\bnotice to\b|\bby (e-?mail(ing)?|contacting|writing|notifying|"
    r"clicking|calling|selecting|toggling|visiting|using|sending|submitting)\b|\b(toggle|button|link|form|portal|"
    r"phone|telephone|hotline)\b|\bcommand\b|\brevocation endpoint\b|\bAPI\b)",
    I,
)
NOTICE_PERIOD_RE = re.compile(
    r"\b(\d+|one|two|three|five|seven|ten|fourteen|thirty|sixty|ninety)\s*\(?\d*\)?\s*"
    r"(business\s+|calendar\s+)?(day|week|month)s?['’]?\s+(prior\s+)?(written\s+)?notice\b",
    I,
)

SCOPE_SPECIFIC_RE = re.compile(
    r"\b(for\s+the\s+(sole\s+|limited\s+|following\s+|specific\s+)?purposes?\s+of|solely\s+(to|for)|"
    r"only\s+(to|for|the\s+following)|exclusively\s+(to|for)|(?<!not )limited\s+to|(?<!not )restricted\s+to|"
    r"(is|are)\s+(not\s+)?(authori[sz]ed|permitted)\s+to|may\s+(only\s+)?(access|book|purchase|buy|pay|send|negotiate|"
    r"sign|execute|read|process|schedule|respond|reply|draft|submit|file|transfer|analy[sz]e|summari[sz]e|use)|"
    r"(for|to)\s+(provide|deliver|operate|perform)\s+the\s+\w+|the\s+following\s+(actions|tasks|purposes|data)|"
    r"(up\s+to|not\s+(to\s+)?exceed|no\s+more\s+than|maximum\s+of|spending\s+limit|cap\s+of)\s+"
    r"(US)?\$?\s?[\d,]+|in\s+order\s+to)\b",
    I,
)
SCOPE_BROAD_RE = re.compile(
    r"\b(any\s+(and\s+all\s+)?(lawful\s+|other\s+|business\s+)?(purpose|purposes|action|actions|use|uses|reason)|"
    r"all\s+(purposes|actions|uses)|without\s+limitation|including\s+but\s+not\s+limited\s+to|"
    r"including\s+without\s+limitation|as\s+(it|we|the\s+\w+)\s+(deems?|sees?|considers?)\s+(fit|appropriate|necessary)|"
    r"in\s+(its|our)\s+(sole|absolute)\s+discretion|for\s+any\s+reason|whatever\s+(purpose|action)s?)\b",
    I,
)
MONEY_RE = re.compile(r"(US\$|USD\s?|\$|€|EUR\s?|£)\s?[\d,]+(\.\d+)?", I)

NUMBER_WORDS = r"(\d+|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|fourteen|fifteen|thirty|sixty|ninety)"
DURATION_FIXED_RE = re.compile(
    r"\b(for\s+(a\s+(period|term)\s+of\s+)?" + NUMBER_WORDS + r"\s*(\(\d+\)\s*)?(hour|day|week|month|year)s?|"
    r"(expires?|expiration|expiry|lapses?)\b|valid\s+(for|until|through)|(ends?|terminates?)\s+(on|upon|when|at)|"
    r"until\s+(the\s+)?(earlier|completion|end|expiry|expiration|close|date)|"
    r"until\s+(january|february|march|april|may|june|july|august|september|october|november|december|\d)|"
    r"through\s+(january|february|march|april|may|june|july|august|september|october|november|december)|"
    r"for\s+the\s+(duration|length|term)\s+of\s+(the|this|each|that)|single[- ]use|one[- ]time|"
    r"(per|each|single)\s+(session|task|transaction)|"
    r"(term|duration)\s+of\s+(this\s+)?(consent|authori[sz]ation|mandate)\s+(is|shall\s+be)|"
    r"\d{4}-\d{2}-\d{2})",
    I,
)
DURATION_UNTIL_REVOKED_RE = re.compile(
    r"\b(until\s+(you\s+|I\s+|we\s+|the\s+\w+\s+|it\s+is\s+|such\s+time\s+as\s+(you\s+|I\s+)?)?"
    r"(revoke|withdraw|revoked|withdrawn|opt\s+out|cancel)\w*|"
    r"remains?\s+in\s+(full\s+)?(force|effect)\s+until\s+(revoked|withdrawn|you|I))",
    I,
)
DURATION_PERPETUAL_RE = re.compile(
    r"\b(perpetual(ly)?|in\s+perpetuity|indefinite(ly)?|forever|(does|will|shall)\s+not\s+expire|no\s+expiration|"
    r"without\s+(an\s+)?expir\w*|survives?\s+(the\s+)?(termination|expiration|expiry)|"
    r"(continue|remain)s?\s+in\s+effect\s+after\s+(termination|you\s+close))\b",
    I,
)

IMPLIED_RE = re.compile(
    r"\b(by\s+(continuing\s+to\s+)?(use|using|access|accessing|browse|browsing|remaining|proceeding|clicking|"
    r"interacting)|continued\s+(use|access)|deemed\s+to\s+(have\s+)?(consent|agree|accept|authori[sz])\w*|"
    r"pre-?(checked|ticked|selected)|unless\s+you\s+(opt[- ]?out|object|tell\s+us\s+otherwise|disable)|"
    r"silence|failure\s+to\s+(object|opt[- ]?out|respond)|if\s+you\s+do\s+not\s+(object|opt[- ]?out|respond))\b",
    I,
)
UNILATERAL_RE = re.compile(
    r"\b(may|can|reserves?\s+the\s+right\s+to)\s+(unilaterally\s+)?(change|modify|amend|update|expand|revise|extend)"
    r"[^.;]{0,120}?(at\s+any\s+time|without\s+(prior\s+)?notice|(sole|absolute)\s+discretion|from\s+time\s+to\s+time)",
    I,
)
DELEGATION_RE = re.compile(
    r"\b(sub-?delegat\w*|delegat\w*|assign\w*|transfer\w*|shar(e|es|ed|ing)|disclos\w*|sub-?licens\w*)\b"
    r"[^.;]{0,120}?\b(third[- ]part(y|ies)|other\s+agents?|sub-?agents?|affiliates?|partners?|vendors?|"
    r"service\s+providers?)\b",
    I,
)
DELEGATION_LIMIT_RE = re.compile(
    r"\b(only\s+with\s+(your\s+)?(prior\s+|separate\s+|express\s+)?(written\s+)?consent|"
    r"(without|not\s+without)\s+(your\s+)?(prior\s+|separate\s+|express\s+)?(written\s+)?(consent|approval|authori[sz]ation)|"
    r"will\s+not\s+(be\s+)?(share|sell|disclos|delegat|transfer)\w*|may\s+not\s+(sub-?)?delegat\w*|"
    r"listed\s+(in|at)|named\s+in\s+(schedule|annex|appendix)|bound\s+by\s+(the\s+same|equivalent)\s+(terms|limits))",
    I,
)

# "this consent", "your authorization" ... refer back to a consent; they do not grant one.
CONSENT_REFERENCE_RE = re.compile(
    r"\b(this|that|the|your|my|its|such|their|his|her|any|of)\s+(prior\s+|express\s+|separate\s+)?(written\s+)?"
    r"(consent|authori[sz]ation|permission)s?\b",
    I,
)
# ...except "with your consent", which is how many notices phrase the grant itself.
CONSENT_GRANT_EXTRA_RE = re.compile(r"\b(with|upon|on)\s+your\s+(express\s+|explicit\s+)?consent\b", I)

HEADING_RE = re.compile(
    r"^\s*((section|article|clause|§)\s*[\dIVXivx]+[.:)]?|\d+(\.\d+)*[.)]?|[A-Z][.)]|[IVX]+\.)?\s*[A-Z][^\n]{0,80}$"
)
SENTENCE_SPLIT_RE = re.compile(r"(?<=[.;!?])\s+(?=[\"“(\[]?[A-Z0-9])")

# --------------------------------------------------------------------------
# Data model
# --------------------------------------------------------------------------


@dataclass
class Paragraph:
    pid: str
    section: str
    text: str
    start_line: int


@dataclass
class Evidence:
    text: str
    paragraph: str
    location: str  # "in-clause" or "elsewhere"


@dataclass
class ElementResult:
    status: str
    evidence: List[Evidence] = field(default_factory=list)
    details: Dict[str, object] = field(default_factory=dict)


@dataclass
class Finding:
    rule: str
    name: str
    severity: str
    message: str
    clause: Optional[str]
    evidence: Optional[str] = None
    basis: str = ""


@dataclass
class ConsentClause:
    clause_id: str
    paragraph: str
    section: str
    start_line: int
    text: str
    consent_type: str
    triggers: List[str]
    scope: ElementResult
    duration: ElementResult
    revocation: ElementResult
    flags: Dict[str, List[str]]


@dataclass
class Report:
    source: str
    verdict: str
    clauses: List[ConsentClause]
    findings: List[Finding]
    counts: Dict[str, int]

    def to_dict(self) -> dict:
        return asdict(self)


# --------------------------------------------------------------------------
# Segmentation
# --------------------------------------------------------------------------


def _is_heading(block: str) -> bool:
    if "\n" in block.strip():
        return False
    line = block.strip()
    if not line or len(line) > 90:
        return False
    if line.endswith((".", ";", ",", ":")) and not re.match(r"^\s*(\d+(\.\d+)*|[A-Z])[.)]\s*$", line):
        # "4. Consent." counts as heading only if short and Title-ish
        if not (len(line) < 50 and re.match(r"^\s*(\d+(\.\d+)*[.)]|section|article)", line, I)):
            return False
    return bool(HEADING_RE.match(line)) or line.isupper()


def segment(text: str) -> List[Paragraph]:
    """Split a document into paragraphs, tagging each with its section heading."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    paragraphs: List[Paragraph] = []
    section = ""
    line_no = 1
    buf: List[str] = []
    buf_start = 1

    def flush() -> None:
        nonlocal section
        if not buf:
            return
        block = "\n".join(buf).strip()
        if not block:
            return
        if _is_heading(block):
            section = block.strip()
            return
        # A heading may be the first line of a block ("4. AI Agents\nYou authorize...")
        first, _, rest = block.partition("\n")
        if rest and _is_heading(first) and len(first) < 70 and not first.rstrip().endswith("."):
            section = first.strip()
            block = rest.strip()
        paragraphs.append(
            Paragraph(pid="P%d" % (len(paragraphs) + 1), section=section,
                      text=re.sub(r"\s*\n\s*", " ", block), start_line=buf_start)
        )

    for line in text.split("\n"):
        if line.strip() == "":
            flush()
            buf = []
            buf_start = line_no + 1
        else:
            if not buf:
                buf_start = line_no
            buf.append(line)
        line_no += 1
    flush()
    return paragraphs


def sentences(text: str) -> List[str]:
    parts = SENTENCE_SPLIT_RE.split(text)
    return [p.strip() for p in parts if p.strip()]


def _sentence_for(text: str, match: re.Match) -> str:
    pos = 0
    for s in sentences(text):
        idx = text.find(s, pos)
        if idx <= match.start() < idx + len(s) + 1:
            return s
        pos = idx + len(s) if idx >= 0 else pos
    return text


# --------------------------------------------------------------------------
# Detection
# --------------------------------------------------------------------------


def _agent_hits(text: str) -> List[str]:
    cleaned = HUMAN_AGENT_RE.sub(" ", text)
    return sorted({m.group(0).strip() for m in AGENT_RE.finditer(cleaned)}, key=str.lower)


def is_consent_clause(par: Paragraph) -> Tuple[bool, List[str]]:
    """A consent clause grants consent/authority AND concerns an AI agent or automated system."""
    probe = (par.section + " " + par.text) if par.section else par.text
    consent_hits = sorted({m.group(0).strip() for m in CONSENT_RE.finditer(par.text)}, key=str.lower)
    agent_hits = _agent_hits(probe)
    if not agent_hits:
        return False, []
    if not consent_hits:
        # Body under a heading such as "Consent to AI Assistant" is the grant itself,
        # unless the body only deals with withdrawal.
        if par.section and CONSENT_WORD_RE.search(par.section) and not REVOCATION_RE.search(par.text):
            return True, ["heading: " + par.section] + agent_hits
        return False, []
    # The paragraph must contain at least one *grant*. Sentences that only refer back
    # to a consent ("you may withdraw this consent") or use it as a condition
    # ("without your prior written consent") are supporting text, not new clauses.
    for s in sentences(par.text):
        if CONSENT_GRANT_EXTRA_RE.search(s):
            return True, consent_hits + agent_hits
        stripped = CONSENT_REFERENCE_RE.sub(" ", CONSENT_CONDITION_RE.sub(" ", s))
        if CONSENT_RE.search(stripped):
            return True, consent_hits + agent_hits
    return False, []


def classify(text: str) -> str:
    t = text.lower()
    if re.search(r"\b(on (your|my|its|their|the \w+['’]s) behalf|act(s|ing)? for you|delegat|power of attorney|mandate|"
                 r"(book|purchase|buy|pay|negotiate|sign|execute|send)(s|ed|ing)?\b)", t):
        return "agent-delegation"
    if re.search(r"\b(train|training|improve (our|the) models?|fine-?tun|transcripts|outputs?|licen[cs]e)", t):
        return "data-use"
    if re.search(r"\b(decision|eligib|screen|score|profil|hiring|credit)", t):
        return "automated-decision"
    if re.search(r"\b(record|monitor|analy[sz]|process|transcri)", t):
        return "ai-processing"
    return "ai-interaction"


def _related(paragraphs: List[Paragraph], par: Paragraph) -> List[Paragraph]:
    """Paragraphs that may complete a clause: same section, or any paragraph about consent/authorisation."""
    out = []
    for p in paragraphs:
        if p.pid == par.pid:
            continue
        same_section = bool(par.section) and p.section == par.section
        about_consent = bool(CONSENT_WORD_RE.search(p.text))
        if same_section or about_consent:
            out.append(p)
    return out


def _find(regex: re.Pattern, par: Paragraph, location: str) -> List[Evidence]:
    seen = set()
    out = []
    for m in regex.finditer(par.text):
        s = _sentence_for(par.text, m)
        if s in seen:
            continue
        seen.add(s)
        out.append(Evidence(text=s, paragraph=par.pid, location=location))
    return out


def _search(regex: re.Pattern, par: Paragraph, related: List[Paragraph]) -> List[Evidence]:
    ev = _find(regex, par, "in-clause")
    if ev:
        return ev
    for p in related:
        ev.extend(_find(regex, p, "elsewhere"))
    return ev


def extract_scope(par: Paragraph, related: List[Paragraph]) -> ElementResult:
    specific = _find(SCOPE_SPECIFIC_RE, par, "in-clause")
    broad = _find(SCOPE_BROAD_RE, par, "in-clause")
    if not specific:
        for p in related:
            if p.section and p.section == par.section:
                specific.extend(_find(SCOPE_SPECIFIC_RE, p, "elsewhere"))
                broad.extend(_find(SCOPE_BROAD_RE, p, "elsewhere"))
    limits = sorted({m.group(0) for m in MONEY_RE.finditer(" ".join(e.text for e in specific))})
    if specific and broad:
        status = "specific-with-open-ended-terms"
    elif specific:
        status = "specific"
    elif broad:
        status = "open-ended"
    else:
        status = "missing"
    return ElementResult(status=status, evidence=specific + broad,
                         details={"monetary_limits": limits,
                                  "open_ended_terms": sorted({m.group(0) for e in broad
                                                              for m in SCOPE_BROAD_RE.finditer(e.text)})})


def extract_duration(par: Paragraph, related: List[Paragraph]) -> ElementResult:
    perpetual = _search(DURATION_PERPETUAL_RE, par, related)
    fixed = _search(DURATION_FIXED_RE, par, related)
    until_revoked = _search(DURATION_UNTIL_REVOKED_RE, par, related)
    if perpetual:
        status = "perpetual"
    elif fixed:
        status = "bounded"
    elif until_revoked:
        status = "until-revoked"
    else:
        status = "missing"
    terms = sorted({m.group(0) for e in fixed for m in DURATION_FIXED_RE.finditer(e.text)}, key=str.lower)
    return ElementResult(status=status, evidence=perpetual + fixed + until_revoked, details={"terms": terms})


def extract_revocation(par: Paragraph, related: List[Paragraph]) -> ElementResult:
    denied = _search(IRREVOCABLE_RE, par, related)
    # Positive revocation sentences that are not themselves denials.
    positive = [e for e in _search(REVOCATION_RE, par, related) if not IRREVOCABLE_RE.search(e.text)]
    mechanisms: List[str] = []
    notice = []
    for e in positive:
        mechanisms.extend(m.group(0) for m in REVOCATION_MECHANISM_RE.finditer(e.text))
        notice.extend(m.group(0) for m in NOTICE_PERIOD_RE.finditer(e.text))
    at_any_time = any(re.search(r"\bat any time\b", e.text, I) for e in positive)
    if denied:
        status = "denied"
    elif positive and mechanisms:
        status = "present"
    elif positive:
        status = "no-mechanism"
    else:
        status = "missing"
    return ElementResult(status=status, evidence=denied + positive,
                         details={"mechanisms": sorted(set(mechanisms), key=str.lower),
                                  "notice_period": sorted(set(notice)), "at_any_time": at_any_time})


def _flag_hits(regex: re.Pattern, par: Paragraph, related: List[Paragraph], same_section_only: bool = False) -> List[str]:
    pool = [par] + [p for p in related if not same_section_only or (p.section and p.section == par.section)]
    hits = []
    for p in pool:
        for m in regex.finditer(p.text):
            hits.append(_sentence_for(p.text, m))
    return list(dict.fromkeys(hits))


# --------------------------------------------------------------------------
# Rules
# --------------------------------------------------------------------------


def _finding(rule: str, clause: Optional[str], message: str, evidence: Optional[str] = None,
             severity: Optional[str] = None) -> Finding:
    r = RULES[rule]
    return Finding(rule=rule, name=r["name"], severity=severity or r["severity"], message=message,
                   clause=clause, evidence=evidence, basis=r["basis"])


def _first(ev: List[Evidence]) -> Optional[str]:
    return ev[0].text if ev else None


def check_clause(c: ConsentClause) -> List[Finding]:
    f: List[Finding] = []
    cid = c.clause_id
    rv = c.revocation
    if rv.status == "denied":
        f.append(_finding("CA003", cid, "Consent is stated to be irrevocable or withdrawal is refused.",
                          _first([e for e in rv.evidence if IRREVOCABLE_RE.search(e.text)])))
    elif rv.status == "missing":
        f.append(_finding("CA001", cid, "No revocation, withdrawal or opt-out term found for this consent."))
    elif rv.status == "no-mechanism":
        f.append(_finding("CA002", cid, "Revocation is mentioned but no method for exercising it is stated.",
                          _first(rv.evidence)))

    sc = c.scope
    if sc.status == "missing":
        f.append(_finding("CA004", cid, "No purpose, permitted actions or limits stated for this consent."))
    elif sc.status == "open-ended":
        f.append(_finding("CA004", cid, "Scope is stated only in open-ended terms: "
                          + ", ".join(repr(t) for t in sc.details["open_ended_terms"]) + ".",
                          _first(sc.evidence)))
        f.append(_finding("CA005", cid, "Open-ended scope language present.", _first(sc.evidence)))
    elif sc.status == "specific-with-open-ended-terms":
        broad = [e for e in sc.evidence if SCOPE_BROAD_RE.search(e.text)]
        f.append(_finding("CA005", cid, "A specific purpose is stated, but open-ended terms widen it: "
                          + ", ".join(repr(t) for t in sc.details["open_ended_terms"]) + ".", _first(broad)))

    du = c.duration
    if du.status == "missing":
        f.append(_finding("CA006", cid, "No duration, expiry date or ending event found for this consent."))
    elif du.status == "perpetual":
        f.append(_finding("CA007", cid, "Consent is perpetual, indefinite or survives termination.",
                          _first([e for e in du.evidence if DURATION_PERPETUAL_RE.search(e.text)])))
    elif du.status == "until-revoked":
        f.append(_finding("CA008", cid, "Consent has no automatic expiry; it ends only if revoked.",
                          _first(du.evidence)))

    for s in c.flags["implied"][:1]:
        f.append(_finding("CA009", cid, "Consent appears to be inferred rather than given affirmatively.", s))
    for s in c.flags["unilateral_change"][:1]:
        f.append(_finding("CA010", cid, "The counterparty may change the consent or its terms unilaterally.", s))
    for s in c.flags["onward_delegation"][:1]:
        f.append(_finding("CA011", cid, "Onward transfer to third parties / sub-agents without a stated limit.", s))
    return f


# --------------------------------------------------------------------------
# Public API
# --------------------------------------------------------------------------


def audit_text(text: str, source: str = "<text>") -> Report:
    paragraphs = segment(text)
    clauses: List[ConsentClause] = []
    for par in paragraphs:
        ok, triggers = is_consent_clause(par)
        if not ok:
            continue
        related = _related(paragraphs, par)
        delegation = [s for s in _flag_hits(DELEGATION_RE, par, related) if not DELEGATION_LIMIT_RE.search(s)]
        clauses.append(ConsentClause(
            clause_id="C%d" % (len(clauses) + 1),
            paragraph=par.pid,
            section=par.section,
            start_line=par.start_line,
            text=par.text,
            consent_type=classify(par.text),
            triggers=triggers,
            scope=extract_scope(par, related),
            duration=extract_duration(par, related),
            revocation=extract_revocation(par, related),
            flags={
                "implied": _flag_hits(IMPLIED_RE, par, related),
                "unilateral_change": _flag_hits(UNILATERAL_RE, par, related),
                "onward_delegation": delegation,
            },
        ))

    findings: List[Finding] = []
    if not clauses:
        findings.append(_finding("CA012", None, "No AI-agent consent clause detected."))
    for c in clauses:
        findings.extend(check_clause(c))

    counts = {s: sum(1 for f in findings if f.severity == s) for s in ("error", "warning", "info")}
    if counts["error"]:
        verdict = "fail"
    elif counts["warning"]:
        verdict = "review"
    else:
        verdict = "pass"
    return Report(source=source, verdict=verdict, clauses=clauses, findings=findings, counts=counts)


def audit_file(path: str) -> Report:
    with open(path, encoding="utf-8") as fh:
        return audit_text(fh.read(), source=path)


def exit_code_for(reports: Iterable[Report], fail_on: str) -> int:
    if fail_on == "never":
        return 0
    threshold = SEVERITY_ORDER[fail_on]
    for r in reports:
        if any(SEVERITY_ORDER[f.severity] >= threshold for f in r.findings):
            return 1
    return 0


# --------------------------------------------------------------------------
# Rendering
# --------------------------------------------------------------------------


def _short(s: Optional[str], n: int = 220) -> str:
    if not s:
        return ""
    s = " ".join(s.split())
    return s if len(s) <= n else s[: n - 3] + "..."


def render_markdown(report: Report, title: Optional[str] = None) -> str:
    out = ["## " + (title or report.source), ""]
    out.append("**Verdict:** `%s` — %d error(s), %d warning(s), %d info" %
               (report.verdict, report.counts["error"], report.counts["warning"], report.counts["info"]))
    out.append("")
    if report.clauses:
        out.append("| Clause | Para (line) | Type | Scope | Duration | Revocation |")
        out.append("|---|---|---|---|---|---|")
        for c in report.clauses:
            out.append("| %s | %s (L%d) | %s | %s | %s | %s |" % (
                c.clause_id, c.paragraph, c.start_line, c.consent_type,
                c.scope.status, c.duration.status, c.revocation.status))
        out.append("")
        for c in report.clauses:
            out.append("**%s**%s: %s" % (c.clause_id, (" — " + c.section) if c.section else "", _short(c.text, 300)))
            det = []
            if c.scope.details.get("monetary_limits"):
                det.append("limits " + ", ".join(c.scope.details["monetary_limits"]))
            if c.duration.details.get("terms"):
                det.append("duration terms " + ", ".join(repr(t) for t in c.duration.details["terms"]))
            if c.revocation.details.get("mechanisms"):
                det.append("revoke via " + ", ".join(repr(t) for t in c.revocation.details["mechanisms"]))
            if c.revocation.details.get("notice_period"):
                det.append("notice " + ", ".join(c.revocation.details["notice_period"]))
            if det:
                out.append("")
                out.append("- Extracted: " + "; ".join(det))
            out.append("")
    out.append("| Rule | Severity | Clause | Finding | Evidence |")
    out.append("|---|---|---|---|---|")
    for f in sorted(report.findings, key=lambda x: (-SEVERITY_ORDER[x.severity], x.clause or "", x.rule)):
        out.append("| %s %s | %s | %s | %s | %s |" % (
            f.rule, f.name, f.severity, f.clause or "-", f.message.replace("|", "/"),
            _short(f.evidence, 160).replace("|", "/") or "-"))
    if not report.findings:
        out.append("| - | - | - | No findings | - |")
    out.append("")
    return "\n".join(out)


def render_rules() -> str:
    lines = ["| Rule | Name | Severity | Checks | Basis |", "|---|---|---|---|---|"]
    for rid, r in RULES.items():
        lines.append("| %s | %s | %s | %s | %s |" % (rid, r["name"], r["severity"], r["summary"], r["basis"]))
    return "\n".join(lines) + "\n"


def run_samples(path: str) -> List[Tuple[dict, Report]]:
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    return [(s, audit_text(s["text"], source=s["id"])) for s in data["samples"]]


def render_samples_markdown(results: List[Tuple[dict, Report]]) -> str:
    out = ["# Example outputs", "",
           "Generated by `python consent_audit.py samples samples.json --out example_outputs.md` "
           "(consent_audit %s). Do not edit by hand; `test_consent_audit.py` checks this file is current." % __version__,
           ""]
    for sample, report in results:
        out.append(render_markdown(report, title="%s — %s" % (sample["id"], sample["title"])))
    return "\n".join(out)


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="consent_audit", description=__doc__.split("\n")[1])
    ap.add_argument("--version", action="version", version=__version__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("audit", help="audit one or more plain-text/markdown contracts or notices")
    a.add_argument("files", nargs="+")
    a.add_argument("--format", choices=["md", "json"], default="md")
    a.add_argument("--fail-on", choices=["error", "warning", "info", "never"], default="error",
                   help="exit 1 if any finding at or above this severity (default: error)")
    s = sub.add_parser("samples", help="audit every sample in a samples JSON file")
    s.add_argument("file")
    s.add_argument("--format", choices=["md", "json"], default="md")
    s.add_argument("--out", help="write output to this file instead of stdout")
    sub.add_parser("rules", help="print the rule catalogue")
    args = ap.parse_args(argv)

    if args.cmd == "rules":
        sys.stdout.write(render_rules())
        return 0
    if args.cmd == "audit":
        reports = [audit_file(f) for f in args.files]
        if args.format == "json":
            payload = [r.to_dict() for r in reports]
            sys.stdout.write(json.dumps(payload[0] if len(payload) == 1 else payload, indent=2) + "\n")
        else:
            sys.stdout.write("\n".join(render_markdown(r) for r in reports))
        return exit_code_for(reports, args.fail_on)
    results = run_samples(args.file)
    if args.format == "json":
        text = json.dumps([{"id": s["id"], "title": s["title"], "report": r.to_dict()} for s, r in results],
                          indent=2) + "\n"
    else:
        text = render_samples_markdown(results)
    if args.out:
        with open(args.out, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
