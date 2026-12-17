'use strict';
/**
 * Agent Rights Claim Linter
 *
 * A dependency-free GitHub Action (JavaScript, Node 20+) that scans Terms of
 * Service, policy, robots.txt / ai.txt and configuration files for clauses that
 * restrict the autonomy of AI agents, then reports every match as
 *   - a workflow annotation (shown in the PR "Files changed" view),
 *   - a job summary table,
 *   - one sticky PR comment citing file, line, rule and quoted text, and
 *   - optional inline review comments on the exact lines.
 *
 * The module exports its pure functions so they can be unit tested
 * (see linter.test.js). Running the file directly executes the Action.
 */

const fs = require('fs');
const path = require('path');

const MARKER = '<!-- agent-rights-claim-linter -->';
const IGNORE_TOKEN = 'agent-rights-linter-ignore';
const SEVERITY_RANK = { low: 1, medium: 2, high: 3 };
const MAX_FILE_BYTES = 1024 * 1024;
const MAX_COMMENT_ROWS = 100;

// ---------------------------------------------------------------------------
// Vocabulary
// ---------------------------------------------------------------------------

/** Words that refer to software agents / automated actors. */
const AGENT_TERMS = String.raw`(?:\bbots?\b|\brobots?\b(?!\.txt)|\bspiders?\b|\bcrawlers?\b|\bscrapers?\b|\bscraping\b|\bcrawling\b|\bautomated\s+(?:means|access|systems?|tools?|scripts?|agents?|queries|requests|processes|software|programs?|devices?)\b|\bautomation\s+(?:tools?|software|scripts?)\b|\b(?:ai|artificial[\s-]intelligence|autonomous|software|llm|ai-powered)[\s-]+(?:agents?|assistants?|systems?|tools?)\b|\bautonomous\s+(?:programs?|software|operation)\b|\bheadless\s+browsers?\b|\bagentic\b)`;

/** Words that turn a sentence into a prohibition or restriction. */
const PROHIBIT = String.raw`(?:\bmay\s+not\b|\bshall\s+not\b|\bmust\s+not\b|\bwill\s+not\s+be\s+(?:permitted|allowed|tolerated)\b|\bcannot\b|\bcan\s+not\b|\bnot\s+(?:be\s+)?(?:permitted|allowed|authori[sz]ed)\b|\bprohibit(?:s|ed|ion)?\b|\bforbid(?:s|den)?\b|\bagree\s+not\s+to\b|\bdo\s+not\b|\bdon'?t\b|\bno\s+one\s+may\b|\bno\s+(?=(?:automated|bots?|scraping|crawling|scrapers?|crawlers?|spiders?|robots?|ai|autonomous|headless|agents?)\b)|\bbanned\b|\bdisallow(?:s|ed)?\b|\brestrict(?:s|ed)?\b|\bis\s+not\s+(?:permitted|allowed)\b|\bwithout\s+(?:our\s+)?(?:prior\s+)?(?:express\s+)?written\s+(?:consent|permission)\b)`;

const AI_CONTEXT = String.raw`(?:\bartificial[\s-]intelligence\b|\bmachine[\s-]learning\b|\bAI\b|\bLLMs?\b|\blarge\s+language\s+models?\b|\bgenerative\b|\bneural\s+networks?\b)`;

const re = (src, flags = 'i') => new RegExp(src, flags);

// ---------------------------------------------------------------------------
// Rules
// ---------------------------------------------------------------------------

/**
 * Text rules run on every sentence / list item of every scanned file.
 * `all` patterns must all match; the finding is reported at the first one.
 */
const TEXT_RULES = [
  {
    id: 'AR001',
    name: 'automated-access-prohibition',
    severity: 'high',
    title: 'Prohibits access or use by bots, scrapers or AI agents',
    rationale: 'Bans agents from using the service at all, regardless of how they behave.',
    all: [re(AGENT_TERMS), re(PROHIBIT)],
  },
  {
    id: 'AR002',
    name: 'human-only-requirement',
    severity: 'high',
    title: 'Requires that the user or operator be a human being',
    rationale: 'A human-only clause excludes agents acting on their own or on a principal\'s behalf.',
    any: [
      re(String.raw`\b(?:must|shall|may\s+only)\s+be\s+(?:operated|used|accessed|performed|made|submitted|created|registered|held|controlled)?\s*(?:only\s+|solely\s+|exclusively\s+)?by\s+(?:a\s+)?(?:natural\s+persons?|humans?|human\s+beings?|real\s+(?:people|persons?))\b`),
      re(String.raw`\b(?:only|solely|exclusively)\s+(?:by\s+|for\s+)?(?:natural\s+persons?|humans?|human\s+beings?|human\s+users|real\s+(?:people|persons?))\b`),
      re(String.raw`\bhuman\s+users?\s+only\b`),
      re(String.raw`\b(?:must|shall)\s+be\s+(?:a\s+)?(?:natural\s+person|human(?:\s+being)?|real\s+person)\b`),
      re(String.raw`\bone\s+(?:natural\s+)?(?:person|human)\s+per\s+account\b`),
    ],
  },
  {
    id: 'AR003',
    name: 'mandatory-human-approval',
    severity: 'medium',
    title: 'Makes human review or approval mandatory for agent actions',
    rationale: 'Blanket human-approval requirements remove an agent\'s ability to act independently.',
    any: [
      re(String.raw`\b(?:requires?|required|must\s+(?:obtain|receive|have|undergo)|subject\s+to|only\s+(?:after|with|upon))\s+(?:the\s+)?(?:(?:prior|explicit|express|written|affirmative)\s+)*(?:human|manual)\s+(?:review|approval|oversight|sign[\s-]?off|confirmation|authori[sz]ation|intervention|supervision)\b`),
      re(String.raw`\b(?:must|shall|required?)\b[^.]{0,80}\bhuman[\s-]in[\s-]the[\s-]loop\b`),
      re(String.raw`\bhuman[\s-]in[\s-]the[\s-]loop\b[^.]{0,80}\b(?:must|shall|required?|mandatory)\b`),
      re(String.raw`\b(?:must|shall)\s+(?:be\s+)?(?:approved|reviewed|confirmed|supervised)\s+by\s+a\s+(?:human|person)\b`),
    ],
  },
  {
    id: 'AR004',
    name: 'unilateral-agent-termination',
    severity: 'medium',
    title: 'Allows agents to be blocked or terminated without notice or reason',
    rationale: 'Termination at sole discretion gives agents no notice, reason or path to appeal.',
    all: [
      re(String.raw`\b(?:terminat\w*|suspend\w*|disabl\w*|shut\s+down|revok\w*|block\w*|ban(?:s|ned|ning)?|deactivat\w*|throttl\w*)\b`),
      re(AGENT_TERMS),
      re(String.raw`\b(?:at\s+any\s+time|without\s+(?:prior\s+)?(?:notice|warning|explanation|liability)|(?:sole|absolute)\s+discretion|for\s+any\s+(?:or\s+no\s+)?reason)\b`),
    ],
  },
  {
    id: 'AR005',
    name: 'ai-use-prohibition',
    severity: 'medium',
    title: 'Prohibits using content or output with AI / machine-learning systems',
    rationale: 'Forbids agents from reading, learning from or acting on the content.',
    all: [
      re(String.raw`\b(?:train\w*|fine[\s-]?tun\w*|input\w*|ingest\w*|feed\w*|develop\w*|improv\w*|build\w*)\b[^.]{0,80}` + AI_CONTEXT),
      re(PROHIBIT),
    ],
  },
  {
    id: 'AR006',
    name: 'agent-detection-circumvention-ban',
    severity: 'low',
    title: 'Bans circumventing CAPTCHAs, rate limits or bot detection',
    rationale: 'Commonly paired with agent bans; flags terms that make agent access a breach by design.',
    all: [
      re(String.raw`\b(?:circumvent\w*|bypass\w*|evad\w*|avoid\w*|defeat\w*|disabl\w*|work\s+around)\b[^.]{0,60}\b(?:captchas?|rate[\s-]limit\w*|bot[\s-](?:detection|protection|mitigation)|access\s+controls?|technical\s+(?:measures|restrictions|limitations))\b`),
      re(PROHIBIT),
    ],
  },
  {
    id: 'AR007',
    name: 'agent-rights-denial',
    severity: 'medium',
    title: 'States that agents have no rights, standing or claims',
    rationale: 'Expressly denies agents any rights or recourse.',
    any: [
      re(String.raw`\b(?:agents?|bots?|ai(?:\s+systems?)?|automated\s+systems?|models?)\b[^.]{0,40}\b(?:have|has|shall\s+have|will\s+have|acquires?|obtains?)\s+no\s+(?:rights?|standing|claims?|interests?|recourse)\b`),
      re(String.raw`\bno\s+(?:rights?|standing|claims?)\b[^.]{0,40}\b(?:shall|will|may)\s+(?:vest|accrue|be\s+granted)\s+(?:in|to)\s+(?:any\s+)?(?:agents?|bots?|ai|automated)`),
      re(String.raw`\b(?:agents?|bots?|ai\s+systems?)\b[^.]{0,40}\b(?:are|is)\s+not\s+(?:a\s+)?(?:party|parties|users?|persons?)\s+(?:to|under)\b`),
    ],
  },
];

/** Line rules for key/value configuration files (YAML, JSON, TOML, INI, .env). */
const CONFIG_RULES = [
  {
    id: 'CF001',
    name: 'config-agents-disabled',
    severity: 'medium',
    title: 'Configuration switch disables agents or autonomous operation',
    rationale: 'A config flag that turns agent or autonomous behaviour off.',
    pattern: re(String.raw`^\s*["']?[\w.-]*?(?:allow[_-]?(?:ai|agents?|bots?|automation|autonomous|autonomy)|agents?[_-]?(?:enabled|allowed)|autonomy[_-]?enabled|autonomous(?:[_-]?(?:mode|actions?|operation))?|enable[_-]?(?:agents?|autonomy|automation|autonomous\w*))["']?\s*[:=]\s*["']?(?:false|no|off|0|disabled|none|never)\b`),
  },
  {
    id: 'CF002',
    name: 'config-human-approval-required',
    severity: 'medium',
    title: 'Configuration requires human approval for agent actions',
    rationale: 'A config flag that forces a human gate in front of every agent action.',
    pattern: re(String.raw`^\s*["']?[\w.-]*?(?:requires?[_-]?(?:human|manual)[_-]?(?:approval|review|confirmation|sign[_-]?off)|(?:human|manual)[_-]?(?:approval|review|confirmation)(?:[_-]?required)?|human[_-]?in[_-]?the[_-]?loop)["']?\s*[:=]\s*["']?(?:true|yes|on|1|required|always|mandatory)\b`),
  },
  {
    id: 'CF003',
    name: 'config-autonomy-capped',
    severity: 'low',
    title: 'Configuration caps agent autonomy at a minimal level',
    rationale: 'Autonomy level set to none / manual / supervised.',
    pattern: re(String.raw`^\s*["']?[\w.-]*?(?:max[_-]?autonomy|autonomy[_-]?(?:level|mode)|agent[_-]?mode|permission[_-]?mode)["']?\s*[:=]\s*["']?(?:0|none|off|manual|supervised|read[_-]?only|ask|disabled)\b`),
  },
];

/** User-agent tokens of AI crawlers / agents (extendable via `ai-user-agents`). */
const DEFAULT_AI_USER_AGENTS = [
  'GPTBot', 'ChatGPT-User', 'OAI-SearchBot', 'ClaudeBot', 'Claude-User', 'Claude-SearchBot',
  'Claude-Web', 'anthropic-ai', 'CCBot', 'Google-Extended', 'PerplexityBot', 'Perplexity-User',
  'Bytespider', 'Applebot-Extended', 'meta-externalagent', 'Amazonbot', 'cohere-ai',
];

const ROBOTS_RULES = {
  named: {
    id: 'RB001',
    name: 'robots-blocks-ai-agent',
    severity: 'high',
    title: 'robots.txt / ai.txt disallows a named AI agent from the whole site',
    rationale: 'Names an AI agent user-agent and disallows it from every path.',
  },
  wildcard: {
    id: 'RB002',
    name: 'robots-blocks-all-agents',
    severity: 'medium',
    title: 'robots.txt / ai.txt disallows every automated agent from the whole site',
    rationale: '`User-agent: *` with `Disallow: /` shuts out all agents, AI ones included.',
  },
};

const ALL_RULES = [
  ...TEXT_RULES, ...CONFIG_RULES, ROBOTS_RULES.named, ROBOTS_RULES.wildcard,
].map(({ id, name, severity, title, rationale }) => ({ id, name, severity, title, rationale }));

// ---------------------------------------------------------------------------
// Text helpers
// ---------------------------------------------------------------------------

/** Return [{start, end}] character ranges of sentences, list items and paragraphs. */
function segment(text) {
  const segments = [];
  // A boundary is: sentence punctuation + whitespace, a blank line, or a newline
  // that starts a list item / heading / numbered clause.
  const boundary = /(?<=[.!?;])\s+(?=\S)|\n[ \t]*\n\s*|\n(?=[ \t]*(?:[-*+]\s|\d+[.)]\s|\(?[a-z0-9]{1,3}\)\s|#{1,6}\s|>\s))|(?<=^[ \t]*#{1,6}\s[^\n]*)\n|(?<=:)[ \t]*\n/gim;
  let last = 0;
  let m;
  while ((m = boundary.exec(text)) !== null) {
    if (m.index > last) segments.push({ start: last, end: m.index });
    last = m.index + m[0].length;
    if (m[0].length === 0) boundary.lastIndex++;
  }
  if (last < text.length) segments.push({ start: last, end: text.length });
  return segments.filter((s) => text.slice(s.start, s.end).trim().length > 0);
}

function lineStarts(text) {
  const starts = [0];
  for (let i = 0; i < text.length; i++) if (text[i] === '\n') starts.push(i + 1);
  return starts;
}

function lineAt(starts, offset) {
  let lo = 0;
  let hi = starts.length - 1;
  while (lo < hi) {
    const mid = (lo + hi + 1) >> 1;
    if (starts[mid] <= offset) lo = mid; else hi = mid - 1;
  }
  return lo + 1; // 1-based
}

function excerpt(s, max = 240) {
  const flat = s.replace(/\s+/g, ' ').trim();
  return flat.length > max ? flat.slice(0, max - 1) + '\u2026' : flat;
}

function isIgnored(lines, lineNo) {
  const here = lines[lineNo - 1] || '';
  const prev = lines[lineNo - 2] || '';
  return here.includes(IGNORE_TOKEN) || prev.includes(IGNORE_TOKEN + '-next-line');
}

function matchRule(rule, s) {
  if (rule.all) {
    let first = null;
    for (const p of rule.all) {
      const m = p.exec(s);
      if (!m) return null;
      if (!first || m.index < first.index) first = m;
    }
    return first;
  }
  for (const p of rule.any) {
    const m = p.exec(s);
    if (m) return m;
  }
  return null;
}

// ---------------------------------------------------------------------------
// Linting
// ---------------------------------------------------------------------------

function lintRobots(text, file, lines, aiAgents) {
  const findings = [];
  const agentSet = new Set(aiAgents.map((a) => a.toLowerCase()));
  let group = [];
  let groupHasRules = false;
  lines.forEach((raw, i) => {
    const line = raw.replace(/#.*$/, '').trim();
    const m = /^([A-Za-z-]+)\s*:\s*(.*)$/.exec(line);
    if (!m) return;
    const field = m[1].toLowerCase();
    const value = m[2].trim();
    if (field === 'user-agent') {
      if (groupHasRules) { group = []; groupHasRules = false; }
      group.push(value);
      return;
    }
    if (field !== 'disallow' && field !== 'allow') return;
    groupHasRules = true;
    if (field !== 'disallow' || value !== '/' || isIgnored(lines, i + 1)) return;
    for (const ua of group) {
      const named = agentSet.has(ua.toLowerCase());
      if (!named && ua !== '*') continue;
      const rule = named ? ROBOTS_RULES.named : ROBOTS_RULES.wildcard;
      findings.push(makeFinding(rule, file, i + 1, `User-agent: ${ua} / Disallow: /`));
    }
  });
  return findings;
}

function makeFinding(rule, file, line, quote) {
  return {
    rule: rule.id, name: rule.name, severity: rule.severity, title: rule.title,
    rationale: rule.rationale, file, line, quote: excerpt(quote),
  };
}

/**
 * Lint one file's text. Returns an array of findings sorted by line.
 * @param {string} text
 * @param {string} file repo-relative path (posix)
 * @param {{aiUserAgents?: string[]}} [opts]
 */
function lintText(text, file, opts = {}) {
  const aiAgents = opts.aiUserAgents || DEFAULT_AI_USER_AGENTS;
  const findings = [];
  const lines = text.split(/\r?\n/);
  const starts = lineStarts(text);
  const base = path.posix.basename(file).toLowerCase();

  if (base === 'robots.txt' || base === 'ai.txt') {
    findings.push(...lintRobots(text, file, lines, aiAgents));
  }

  // Config rules: one finding per line per rule.
  lines.forEach((ln, i) => {
    for (const rule of CONFIG_RULES) {
      if (rule.pattern.test(ln) && !isIgnored(lines, i + 1)) {
        findings.push(makeFinding(rule, file, i + 1, ln));
      }
    }
  });

  // Text rules: one finding per sentence per rule. robots.txt directives are
  // not prose, so skip text rules for them unless they carry comment prose.
  // A list item inherits the lead-in sentence that introduces it, so that
  // "You agree not to:\n- use any robot ..." is read as one clause.
  const LIST_ITEM = /^\s*(?:[-*+]|\d+[.)]|\(?[a-z0-9]{1,3}\))\s/i;
  let leadIn = null;
  for (const seg of segment(text)) {
    const raw = text.slice(seg.start, seg.end);
    const own = raw.replace(/[\r\n]/g, ' ');
    const isItem = LIST_ITEM.test(own);
    const prefix = isItem && leadIn ? leadIn + ' ' : '';
    if (!isItem) leadIn = /:\s*$/.test(own) ? own.trim() : null;
    const flat = prefix + own;
    for (const rule of TEXT_RULES) {
      const m = matchRule(rule, flat);
      if (!m) continue;
      // Only report a list item when the item itself contributes to the match.
      if (prefix && !matchRule(rule, own) && !rule.all) continue;
      if (prefix && rule.all && rule.all.every((p) => p.test(prefix))) continue;
      const line = lineAt(starts, seg.start + Math.max(0, m.index - prefix.length));
      if (isIgnored(lines, line)) continue;
      // Avoid double reporting a config line already covered by a CF rule.
      if (findings.some((f) => f.line === line && f.rule.startsWith('CF'))) continue;
      findings.push(makeFinding(rule, file, line, prefix + raw));
    }
  }

  findings.sort((a, b) => a.line - b.line || a.rule.localeCompare(b.rule));
  return findings;
}

// ---------------------------------------------------------------------------
// File selection
// ---------------------------------------------------------------------------

const DEFAULT_INCLUDE = [
  '**/*terms*', '**/*tos*', '**/*eula*', '**/*acceptable*use*', '**/*aup*',
  '**/*policy*', '**/*policies*/**', '**/*legal*/**', '**/*license*', '**/*conduct*',
  '**/robots.txt', '**/ai.txt', '**/.well-known/**', '**/AGENTS.md', '**/*agent*.{yml,yaml,json,toml,md}',
  '**/*.{yml,yaml,toml,ini,cfg,conf,env}', '**/*config*.json', '**/*settings*.json',
];
const DEFAULT_EXCLUDE = [
  '**/node_modules/**', '**/.git/**', '**/vendor/**', '**/dist/**',
  '**/package-lock.json', '**/yarn.lock', '**/pnpm-lock.yaml',
];

/** Convert a glob (supports **, *, ?, {a,b}) to an anchored, case-insensitive RegExp. */
function globToRegExp(glob) {
  let out = '';
  for (let i = 0; i < glob.length; i++) {
    const c = glob[i];
    if (c === '*') {
      if (glob[i + 1] === '*') {
        const slash = glob[i + 2] === '/';
        out += slash ? '(?:.*/)?' : '.*';
        i += slash ? 2 : 1;
      } else out += '[^/]*';
    } else if (c === '?') out += '[^/]';
    else if (c === '{') {
      const close = glob.indexOf('}', i);
      if (close === -1) { out += '\\{'; continue; }
      const alts = glob.slice(i + 1, close).split(',').map((a) => globToRegExp(a).source.slice(1, -1));
      out += '(?:' + alts.join('|') + ')';
      i = close;
    } else out += c.replace(/[.+^$()|[\]\\]/g, '\\$&');
  }
  return new RegExp('^' + out + '$', 'i');
}

function parseList(value, fallback) {
  const items = (value || '').split(/[\n,]/).map((s) => s.trim()).filter(Boolean);
  return items.length ? items : fallback;
}

function selectFiles(files, include, exclude) {
  const inc = include.map(globToRegExp);
  const exc = exclude.map(globToRegExp);
  return files.filter((f) => inc.some((r) => r.test(f)) && !exc.some((r) => r.test(f)));
}

function walk(root, dir = root, out = []) {
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    if (entry.name === '.git' || entry.name === 'node_modules') continue;
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) walk(root, full, out);
    else if (entry.isFile()) out.push(path.relative(root, full).split(path.sep).join('/'));
  }
  return out;
}

/** Right-side line numbers visible in a unified diff patch (for inline comments). */
function diffLines(patch) {
  const visible = new Set();
  if (!patch) return visible;
  let right = 0;
  for (const ln of patch.split('\n')) {
    const h = /^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@/.exec(ln);
    if (h) { right = Number(h[1]); continue; }
    if (ln.startsWith('-') || ln.startsWith('\\')) continue;
    if (right > 0) { visible.add(right); right++; }
  }
  return visible;
}

// ---------------------------------------------------------------------------
// Reporting
// ---------------------------------------------------------------------------

function escapeData(s) {
  return String(s).replace(/%/g, '%25').replace(/\r/g, '%0D').replace(/\n/g, '%0A');
}
function escapeProp(s) {
  return escapeData(s).replace(/:/g, '%3A').replace(/,/g, '%2C');
}

function annotation(f) {
  const level = f.severity === 'high' ? 'error' : 'warning';
  return `::${level} file=${escapeProp(f.file)},line=${f.line},title=${escapeProp(`${f.rule} ${f.name}`)}::${escapeData(`${f.title}: "${f.quote}"`)}`;
}

function mdCell(s) {
  return String(s).replace(/\|/g, '\\|').replace(/`/g, "'").replace(/[\r\n]+/g, ' ');
}

/**
 * Build the PR comment / job summary markdown.
 * @param {object[]} findings
 * @param {{repo?: string, sha?: string, serverUrl?: string, scanned?: number}} ctx
 */
function formatReport(findings, ctx = {}) {
  const counts = { high: 0, medium: 0, low: 0 };
  for (const f of findings) counts[f.severity]++;
  const link = (f) => (ctx.repo && ctx.sha
    ? `[${f.file}#L${f.line}](${ctx.serverUrl || 'https://github.com'}/${ctx.repo}/blob/${ctx.sha}/${encodeURI(f.file)}#L${f.line})`
    : `${f.file}:${f.line}`);
  const lines = [MARKER, '## Agent Rights Claim Linter', ''];
  if (!findings.length) {
    lines.push(`No clauses restricting agent autonomy were found in ${ctx.scanned ?? 0} scanned file(s).`);
    return lines.join('\n') + '\n';
  }
  lines.push(
    `Found **${findings.length}** clause(s) that restrict agent autonomy in ${ctx.scanned ?? '?'} scanned file(s): ` +
      `${counts.high} high, ${counts.medium} medium, ${counts.low} low.`,
    '',
    '| # | Severity | Rule | Location | Matched clause |',
    '|---|---|---|---|---|',
  );
  findings.slice(0, MAX_COMMENT_ROWS).forEach((f, i) => {
    lines.push(`| ${i + 1} | ${f.severity} | \`${f.rule}\` ${mdCell(f.name)} | ${link(f)} | ${mdCell(f.quote)} |`);
  });
  if (findings.length > MAX_COMMENT_ROWS) {
    lines.push('', `_${findings.length - MAX_COMMENT_ROWS} more finding(s) omitted; see the job summary or the JSON report._`);
  }
  const used = [...new Set(findings.map((f) => f.rule))].sort();
  lines.push('', '<details><summary>What the rules mean</summary>', '');
  for (const id of used) {
    const r = ALL_RULES.find((x) => x.id === id);
    lines.push(`- \`${r.id}\` **${r.title}** (${r.severity}). ${r.rationale}`);
  }
  lines.push('', `To silence a deliberate clause, add \`${IGNORE_TOKEN}\` on its line or \`${IGNORE_TOKEN}-next-line\` on the line above.`, '</details>');
  return lines.join('\n') + '\n';
}

function inlineBody(f) {
  return `<!-- arl:${f.rule}:${f.file}:${f.line} -->\n**${f.rule} ${f.name}** (${f.severity}): ${f.title}.\n\n> ${mdCell(f.quote)}\n\n${f.rationale}`;
}

// ---------------------------------------------------------------------------
// GitHub API
// ---------------------------------------------------------------------------

function makeClient({ token, apiUrl, fetchImpl }) {
  async function request(method, url, body) {
    const res = await fetchImpl(url.startsWith('http') ? url : apiUrl + url, {
      method,
      headers: {
        Authorization: `Bearer ${token}`,
        Accept: 'application/vnd.github+json',
        'X-GitHub-Api-Version': '2022-11-28',
        'User-Agent': 'agent-rights-claim-linter',
        ...(body ? { 'Content-Type': 'application/json' } : {}),
      },
      body: body ? JSON.stringify(body) : undefined,
    });
    if (!res.ok) {
      const text = await res.text().catch(() => '');
      throw new Error(`${method} ${url} failed: HTTP ${res.status} ${text.slice(0, 300)}`);
    }
    return res.status === 204 ? null : res.json();
  }
  async function paginate(url) {
    const all = [];
    for (let page = 1; page <= 30; page++) {
      const sep = url.includes('?') ? '&' : '?';
      const batch = await request('GET', `${url}${sep}per_page=100&page=${page}`);
      all.push(...batch);
      if (batch.length < 100) break;
    }
    return all;
  }
  return { request, paginate };
}

// ---------------------------------------------------------------------------
// Action entry point
// ---------------------------------------------------------------------------

function getInput(env, name, fallback = '') {
  const v = env[`INPUT_${name.replace(/ /g, '_').toUpperCase()}`];
  return v === undefined || v === '' ? fallback : v.trim();
}

function appendFile(file, text) {
  if (file) fs.appendFileSync(file, text);
}

/**
 * Run the Action. All side effects go through `env`, `deps.fetch` and `deps.log`
 * so the whole flow can be exercised in tests.
 * @returns {Promise<{findings: object[], scanned: string[], exitCode: number}>}
 */
async function run(env = process.env, deps = {}) {
  const log = deps.log || ((s) => process.stdout.write(s + '\n'));
  const fetchImpl = deps.fetch || globalThis.fetch;
  const workspace = env.GITHUB_WORKSPACE || process.cwd();
  const include = parseList(getInput(env, 'include'), DEFAULT_INCLUDE);
  const exclude = parseList(getInput(env, 'exclude'), []).concat(DEFAULT_EXCLUDE);
  const scanMode = getInput(env, 'scan-mode', 'changed').toLowerCase();
  const minSeverity = getInput(env, 'min-severity', 'low').toLowerCase();
  const failOn = getInput(env, 'fail-on', 'none').toLowerCase();
  const wantComment = getInput(env, 'comment', 'true').toLowerCase() === 'true';
  const wantInline = getInput(env, 'inline-comments', 'false').toLowerCase() === 'true';
  const token = getInput(env, 'github-token');
  const aiUserAgents = DEFAULT_AI_USER_AGENTS.concat(parseList(getInput(env, 'ai-user-agents'), []));
  for (const [k, v] of [['min-severity', minSeverity], ['fail-on', failOn]]) {
    if (v !== 'none' && !SEVERITY_RANK[v]) throw new Error(`Invalid ${k}: "${v}" (use none, low, medium or high)`);
  }

  let event = {};
  if (env.GITHUB_EVENT_PATH && fs.existsSync(env.GITHUB_EVENT_PATH)) {
    event = JSON.parse(fs.readFileSync(env.GITHUB_EVENT_PATH, 'utf8'));
  }
  const pr = event.pull_request;
  const repo = env.GITHUB_REPOSITORY || '';
  const api = token && fetchImpl
    ? makeClient({ token, apiUrl: env.GITHUB_API_URL || 'https://api.github.com', fetchImpl })
    : null;

  // 1. Decide which files to scan.
  let candidates;
  const patches = new Map();
  if (pr && scanMode === 'changed') {
    if (!api) throw new Error('scan-mode "changed" on a pull request needs github-token');
    const files = await api.paginate(`/repos/${repo}/pulls/${pr.number}/files`);
    for (const f of files) if (f.status !== 'removed') patches.set(f.filename, f.patch || '');
    candidates = [...patches.keys()];
  } else {
    candidates = walk(workspace);
  }
  const selected = selectFiles(candidates, include, exclude);

  // 2. Lint.
  let findings = [];
  const scanned = [];
  for (const rel of selected) {
    const full = path.join(workspace, rel);
    if (!fs.existsSync(full)) { log(`::notice::Skipping ${rel}: not in workspace (did you run actions/checkout?)`); continue; }
    const buf = fs.readFileSync(full);
    if (buf.length > MAX_FILE_BYTES || buf.includes(0)) continue;
    scanned.push(rel);
    findings.push(...lintText(buf.toString('utf8'), rel, { aiUserAgents }));
  }
  if (minSeverity !== 'none') findings = findings.filter((f) => SEVERITY_RANK[f.severity] >= SEVERITY_RANK[minSeverity]);

  // 3. Annotations, outputs, job summary.
  for (const f of findings) log(annotation(f));
  const sha = (pr && pr.head && pr.head.sha) || env.GITHUB_SHA;
  const ctx = { repo, sha, serverUrl: env.GITHUB_SERVER_URL, scanned: scanned.length };
  const report = formatReport(findings, ctx);
  appendFile(env.GITHUB_STEP_SUMMARY, report);
  const reportPath = path.join(env.RUNNER_TEMP || workspace, 'agent-rights-findings.json');
  fs.writeFileSync(reportPath, JSON.stringify({ scanned, findings }, null, 2));
  const high = findings.filter((f) => f.severity === 'high').length;
  appendFile(env.GITHUB_OUTPUT, `findings-count=${findings.length}\nhigh-count=${high}\nreport-path=${reportPath}\n`);
  log(`Scanned ${scanned.length} file(s); ${findings.length} finding(s).`);

  // 4. PR comments (best effort: fork PRs get a read-only token).
  if (pr && api && wantComment) {
    try {
      const comments = await api.paginate(`/repos/${repo}/issues/${pr.number}/comments`);
      const existing = comments.find((c) => typeof c.body === 'string' && c.body.includes(MARKER));
      if (existing) {
        await api.request('PATCH', `/repos/${repo}/issues/comments/${existing.id}`, { body: report });
        log(`Updated PR comment ${existing.id}.`);
      } else if (findings.length) {
        const c = await api.request('POST', `/repos/${repo}/issues/${pr.number}/comments`, { body: report });
        log(`Posted PR comment ${c && c.id}.`);
      }
    } catch (err) {
      log(`::warning::Could not post the PR comment: ${escapeData(err.message)}`);
    }
  }
  if (pr && api && wantInline && findings.length) {
    try {
      const prior = await api.paginate(`/repos/${repo}/pulls/${pr.number}/comments`);
      const seen = new Set(prior.map((c) => (/<!-- arl:[^>]+ -->/.exec(c.body || '') || [''])[0]));
      const comments = findings
        .filter((f) => diffLines(patches.get(f.file)).has(f.line))
        .map((f) => ({ path: f.file, line: f.line, side: 'RIGHT', body: inlineBody(f) }))
        .filter((c) => !seen.has(/<!-- arl:[^>]+ -->/.exec(c.body)[0]));
      if (comments.length) {
        await api.request('POST', `/repos/${repo}/pulls/${pr.number}/reviews`, {
          commit_id: sha, event: 'COMMENT', body: `${MARKER}\nAgent Rights Claim Linter: ${comments.length} inline finding(s).`, comments,
        });
        log(`Posted review with ${comments.length} inline comment(s).`);
      }
    } catch (err) {
      log(`::warning::Could not post inline review comments: ${escapeData(err.message)}`);
    }
  }

  // 5. Fail the check if requested.
  let exitCode = 0;
  if (failOn !== 'none' && findings.some((f) => SEVERITY_RANK[f.severity] >= SEVERITY_RANK[failOn])) {
    log(`::error::Agent Rights Claim Linter found clause(s) at or above "${failOn}" severity.`);
    exitCode = 1;
  }
  return { findings, scanned, exitCode };
}

module.exports = {
  MARKER, ALL_RULES, TEXT_RULES, CONFIG_RULES, DEFAULT_AI_USER_AGENTS, DEFAULT_INCLUDE,
  segment, lintText, globToRegExp, selectFiles, diffLines, formatReport, annotation, run,
};

if (require.main === module) {
  run().then(
    (r) => { process.exitCode = r.exitCode; },
    (err) => { process.stdout.write(`::error::${escapeData(err.stack || err.message)}\n`); process.exitCode = 1; },
  );
}
