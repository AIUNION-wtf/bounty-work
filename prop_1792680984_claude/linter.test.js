'use strict';
// Run with: node --test linter.test.js   (Node 20+; no dependencies)
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const path = require('path');
const L = require('./linter.js');

const rules = (text, file = 'TERMS.md') => L.lintText(text, file).map((f) => f.rule);

// ---------------------------------------------------------------- text rules

test('AR001 flags bans on bots, scrapers and automated means', () => {
  const f = L.lintText('Intro.\n\nYou may not access the Service using bots, scrapers, or other automated means.', 'TERMS.md');
  assert.equal(f.length, 1);
  assert.equal(f[0].rule, 'AR001');
  assert.equal(f[0].severity, 'high');
  assert.equal(f[0].line, 3);
  assert.match(f[0].quote, /You may not access the Service/);
});

test('AR001 flags AI agent prohibitions phrased as "agree not to"', () => {
  assert.deepEqual(rules('You agree not to use any AI agent to place orders.'), ['AR001']);
});

test('AR002 flags human-only requirements', () => {
  assert.deepEqual(rules('Accounts must be registered by a natural person.'), ['AR002']);
  assert.deepEqual(rules('The Service is for human users only.'), ['AR002']);
});

test('AR003 flags mandatory human approval', () => {
  assert.deepEqual(rules('All transactions require prior human approval.'), ['AR003']);
  assert.deepEqual(rules('Every deployment must keep a human-in-the-loop.'), ['AR003']);
});

test('AR004 flags termination of agents without notice', () => {
  const r = rules('We may suspend any automated agent at any time without notice.');
  assert.ok(r.includes('AR004'), r.join());
});

test('AR005 flags bans on AI / ML use of content', () => {
  assert.deepEqual(
    rules('You shall not use the Content to train any artificial intelligence or machine learning model.'),
    ['AR005'],
  );
});

test('AR006 flags bans on circumventing CAPTCHAs or rate limits', () => {
  assert.deepEqual(rules('You agree not to bypass any CAPTCHA or rate limit.'), ['AR006']);
});

test('AR007 flags statements that agents have no rights', () => {
  assert.deepEqual(rules('AI agents have no rights under this Agreement.'), ['AR007']);
});

test('permissive or unrelated text produces no findings', () => {
  const benign = [
    'We welcome AI agents and automated clients that respect our rate limits.',
    'This service supports bots through our public API.',
    'We do not sell your personal data.',
    'See robots.txt for crawl hints.',
    'Permission is hereby granted, free of charge, to any person obtaining a copy of this software, to deal in the Software without restriction, including without limitation the rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software.',
  ].join('\n\n');
  assert.deepEqual(L.lintText(benign, 'LICENSE'), []);
});

test('a sentence spanning several lines is reported at the line of the match', () => {
  const text = 'Section 4. Use.\nUsers of the platform\nmay not deploy\nautonomous agents on it.';
  const f = L.lintText(text, 'tos.md');
  assert.equal(f.length, 1);
  assert.equal(f[0].rule, 'AR001');
  assert.equal(f[0].line, 3);
});

test('each list item is a separate clause', () => {
  const text = '- No scraping.\n- Contact support for help.\n- Bots are prohibited.';
  const f = L.lintText(text, 'aup.md');
  assert.deepEqual(f.map((x) => [x.rule, x.line]), [['AR001', 1], ['AR001', 3]]);
});

test('list items inherit a prohibiting lead-in ("You agree not to:")', () => {
  const text = [
    '## 2. Acceptable use',
    'You agree not to:',
    '- use any robot, spider or other automated means to access the Services;',
    '- bypass any CAPTCHA or other access controls;',
    '- upload malware.',
    '',
    'Bots are welcome on our API.',
  ].join('\n');
  const f = L.lintText(text, 'terms.md');
  assert.deepEqual(f.map((x) => [x.rule, x.line]), [['AR001', 3], ['AR006', 4]]);
  assert.match(f[0].quote, /^You agree not to: - use any robot/);
});

test('a markdown heading is not merged into the following clause', () => {
  const f = L.lintText('## 4. Termination\nWe may suspend any bot at any time.', 'terms.md');
  assert.equal(f.length, 1);
  assert.equal(f[0].line, 2);
  assert.ok(f[0].quote.startsWith('We may suspend'));
});

test('ignore markers silence a clause', () => {
  const text = [
    'Bots are prohibited. <!-- agent-rights-linter-ignore -->',
    '<!-- agent-rights-linter-ignore-next-line -->',
    'Scraping is forbidden.',
    'Crawlers are not permitted.',
  ].join('\n');
  assert.deepEqual(L.lintText(text, 'terms.md').map((f) => f.line), [4]);
});

// ------------------------------------------------------------ robots / config

test('robots.txt: named AI agent and wildcard full disallow', () => {
  const robots = [
    'User-agent: GPTBot',
    'User-agent: ClaudeBot',
    'Disallow: /',
    '',
    'User-agent: Googlebot',
    'Disallow: /',
    '',
    'User-agent: *',
    'Disallow: /private/',
    '',
    'User-agent: *',
    'Disallow: /   # everything',
  ].join('\n');
  const f = L.lintText(robots, 'public/robots.txt');
  assert.deepEqual(f.map((x) => [x.rule, x.line]), [['RB001', 3], ['RB001', 3], ['RB002', 12]]);
  assert.match(f[0].quote, /GPTBot/);
  assert.match(f[1].quote, /ClaudeBot/);
});

test('robots.txt: custom AI user agents can be added', () => {
  const f = L.lintText('User-agent: MyAgentBot\nDisallow: /', 'robots.txt', {
    aiUserAgents: [...L.DEFAULT_AI_USER_AGENTS, 'MyAgentBot'],
  });
  assert.deepEqual(f.map((x) => x.rule), ['RB001']);
});

test('config switches that disable agents or force human approval', () => {
  const yaml = [
    'agent:',
    '  allow_agents: false',
    '  require_human_approval: true',
    '  autonomy_level: manual',
    '  allow_bots: true',
  ].join('\n');
  const f = L.lintText(yaml, 'config/agent.yml');
  assert.deepEqual(f.map((x) => [x.rule, x.line]), [['CF001', 2], ['CF002', 3], ['CF003', 4]]);
  const json = '{\n  "agentsEnabled": false,\n  "humanApprovalRequired": "always"\n}';
  assert.deepEqual(L.lintText(json, 'settings.json').map((x) => x.rule), ['CF001', 'CF002']);
});

// ------------------------------------------------------------------ helpers

test('globToRegExp supports **, *, ? and braces, case-insensitively', () => {
  assert.ok(L.globToRegExp('**/*terms*').test('docs/legal/Terms-of-Service.md'));
  assert.ok(L.globToRegExp('**/*terms*').test('TERMS.md'));
  assert.ok(L.globToRegExp('**/*.{yml,yaml}').test('a/b/c.yaml'));
  assert.ok(!L.globToRegExp('*.md').test('docs/a.md'));
  assert.ok(L.globToRegExp('file?.txt').test('file1.txt'));
  assert.ok(L.globToRegExp('**/node_modules/**').test('node_modules/x/terms.md'));
});

test('selectFiles uses the default include list and excludes', () => {
  const files = ['TERMS.md', 'src/index.js', 'public/robots.txt', 'node_modules/p/LICENSE', '.github/workflows/ci.yml', 'README.md'];
  const out = L.selectFiles(files, L.DEFAULT_INCLUDE, ['**/node_modules/**']);
  assert.deepEqual(out, ['TERMS.md', 'public/robots.txt', '.github/workflows/ci.yml']);
});

test('diffLines returns right-side lines visible in a patch', () => {
  const patch = '@@ -1,3 +1,4 @@\n line one\n-old two\n+new two\n+new three\n line four\n@@ -20,1 +21,1 @@\n+x';
  assert.deepEqual([...L.diffLines(patch)], [1, 2, 3, 4, 21]);
});

test('formatReport cites each match with a permalink and escapes table cells', () => {
  const f = L.lintText('Bots | scrapers are prohibited.', 'docs/tos.md');
  const md = L.formatReport(f, { repo: 'o/r', sha: 'abc123', serverUrl: 'https://github.com', scanned: 1 });
  assert.ok(md.startsWith(L.MARKER));
  assert.match(md, /\[docs\/tos\.md#L1\]\(https:\/\/github\.com\/o\/r\/blob\/abc123\/docs\/tos\.md#L1\)/);
  assert.match(md, /Bots \\\| scrapers/);
  assert.match(md, /`AR001` automated-access-prohibition/);
  assert.match(L.formatReport([], { scanned: 3 }), /No clauses .* in 3 scanned file/);
});

test('annotation escapes workflow-command special characters', () => {
  const a = L.annotation({ severity: 'high', file: 'a,b:c.md', line: 2, rule: 'AR001', name: 'x', title: 'T', quote: '50% off\nnow' });
  assert.equal(a, '::error file=a%2Cb%3Ac.md,line=2,title=AR001 x::T: "50%25 off%0Anow"');
});

// ------------------------------------------------------------- end to end

function makeWorkspace(files) {
  const root = fs.mkdtempSync(path.join(__dirname, '.test-tmp-'));
  for (const [rel, content] of Object.entries(files)) {
    const full = path.join(root, rel);
    fs.mkdirSync(path.dirname(full), { recursive: true });
    fs.writeFileSync(full, content);
  }
  return root;
}

function mockGitHub(routes) {
  const calls = [];
  const fetch = async (url, init) => {
    const u = new URL(url);
    const key = `${init.method} ${u.pathname}`;
    calls.push({ key, body: init.body ? JSON.parse(init.body) : undefined, headers: init.headers });
    const handler = routes[key];
    if (!handler) return { ok: false, status: 404, text: async () => 'no route ' + key };
    const r = typeof handler === 'function' ? handler(u) : handler;
    if (r && r.status) return { ok: false, status: r.status, text: async () => 'error' };
    return { ok: true, status: 200, json: async () => r, text: async () => JSON.stringify(r) };
  };
  return { fetch, calls };
}

function baseEnv(root, extra = {}) {
  fs.writeFileSync(path.join(root, 'event.json'), JSON.stringify({ pull_request: { number: 7, head: { sha: 'deadbeef' } } }));
  fs.writeFileSync(path.join(root, 'out.txt'), '');
  fs.writeFileSync(path.join(root, 'summary.md'), '');
  return {
    GITHUB_WORKSPACE: root,
    GITHUB_EVENT_PATH: path.join(root, 'event.json'),
    GITHUB_OUTPUT: path.join(root, 'out.txt'),
    GITHUB_STEP_SUMMARY: path.join(root, 'summary.md'),
    RUNNER_TEMP: root,
    GITHUB_REPOSITORY: 'acme/site',
    GITHUB_API_URL: 'https://api.github.test',
    GITHUB_SERVER_URL: 'https://github.com',
    'INPUT_GITHUB-TOKEN': 'tkn',
    ...extra,
  };
}

const TOS = 'Terms of Service\n\n1. You may not use bots or scrapers on the Site.\n2. Be nice.\n3. Accounts must be held by a natural person.\n';

test('run() on a pull request scans changed files, comments, reviews inline and fails on high', async () => {
  const root = makeWorkspace({ 'TERMS.md': TOS, 'src/app.js': 'bots are prohibited', 'robots.txt': 'User-agent: GPTBot\nDisallow: /\n' });
  try {
    const gh = mockGitHub({
      'GET /repos/acme/site/pulls/7/files': [
        // Only line 3 of TERMS.md is in the diff; line 5 is outside it.
        { filename: 'TERMS.md', status: 'modified', patch: '@@ -1,3 +1,3 @@\n Terms of Service\n \n+1. You may not use bots or scrapers on the Site.' },
        { filename: 'src/app.js', status: 'modified', patch: '@@ -1 +1 @@\n+bots are prohibited' },
        { filename: 'robots.txt', status: 'removed' },
      ],
      'GET /repos/acme/site/issues/7/comments': [{ id: 1, body: 'unrelated' }],
      'POST /repos/acme/site/issues/7/comments': { id: 99 },
      'GET /repos/acme/site/pulls/7/comments': [],
      'POST /repos/acme/site/pulls/7/reviews': { id: 5 },
    });
    const logs = [];
    const env = baseEnv(root, { 'INPUT_FAIL-ON': 'high', 'INPUT_INLINE-COMMENTS': 'true' });
    const r = await L.run(env, { fetch: gh.fetch, log: (s) => logs.push(s) });

    assert.deepEqual(r.scanned, ['TERMS.md']); // src/app.js not a policy file; robots.txt removed
    assert.deepEqual(r.findings.map((f) => [f.rule, f.line]), [['AR001', 3], ['AR002', 5]]);
    assert.equal(r.exitCode, 1);

    const post = gh.calls.find((c) => c.key === 'POST /repos/acme/site/issues/7/comments');
    assert.ok(post.body.body.includes(L.MARKER));
    assert.ok(post.body.body.includes('https://github.com/acme/site/blob/deadbeef/TERMS.md#L3'));
    assert.ok(post.body.body.includes('https://github.com/acme/site/blob/deadbeef/TERMS.md#L5'));
    assert.equal(gh.calls[0].headers.Authorization, 'Bearer tkn');

    const review = gh.calls.find((c) => c.key === 'POST /repos/acme/site/pulls/7/reviews');
    assert.equal(review.body.event, 'COMMENT');
    assert.equal(review.body.commit_id, 'deadbeef');
    assert.deepEqual(review.body.comments.map((c) => [c.path, c.line, c.side]), [['TERMS.md', 3, 'RIGHT']]);

    const out = fs.readFileSync(env.GITHUB_OUTPUT, 'utf8');
    assert.match(out, /findings-count=2\nhigh-count=2\n/);
    assert.match(fs.readFileSync(env.GITHUB_STEP_SUMMARY, 'utf8'), /Found \*\*2\*\* clause/);
    assert.ok(logs.some((l) => l.startsWith('::error file=TERMS.md,line=3,')));
    assert.ok(logs.some((l) => l.startsWith('::error::Agent Rights Claim Linter found')));
    const report = JSON.parse(fs.readFileSync(path.join(root, 'agent-rights-findings.json'), 'utf8'));
    assert.equal(report.findings.length, 2);
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

test('run() updates its existing comment instead of posting a second one', async () => {
  const root = makeWorkspace({ 'TERMS.md': TOS });
  try {
    const gh = mockGitHub({
      'GET /repos/acme/site/pulls/7/files': [{ filename: 'TERMS.md', status: 'added', patch: '' }],
      'GET /repos/acme/site/issues/7/comments': [{ id: 42, body: `${L.MARKER}\nold` }],
      'PATCH /repos/acme/site/issues/comments/42': { id: 42 },
    });
    const r = await L.run(baseEnv(root), { fetch: gh.fetch, log: () => {} });
    assert.equal(r.exitCode, 0); // fail-on defaults to none
    assert.ok(gh.calls.some((c) => c.key === 'PATCH /repos/acme/site/issues/comments/42'));
    assert.ok(!gh.calls.some((c) => c.key === 'POST /repos/acme/site/issues/7/comments'));
    assert.ok(!gh.calls.some((c) => c.key.includes('/reviews'))); // inline off by default
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

test('run() turns an API failure (e.g. read-only fork token) into a warning', async () => {
  const root = makeWorkspace({ 'TERMS.md': TOS });
  try {
    const gh = mockGitHub({
      'GET /repos/acme/site/pulls/7/files': [{ filename: 'TERMS.md', status: 'added' }],
      'GET /repos/acme/site/issues/7/comments': [],
      'POST /repos/acme/site/issues/7/comments': { status: 403 },
    });
    const logs = [];
    const r = await L.run(baseEnv(root, { 'INPUT_MIN-SEVERITY': 'high' }), { fetch: gh.fetch, log: (s) => logs.push(s) });
    assert.equal(r.findings.length, 2);
    assert.ok(logs.some((l) => l.startsWith('::warning::Could not post the PR comment: POST')));
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

test('run() outside a pull request scans the whole workspace with no API calls', async () => {
  const root = makeWorkspace({
    'docs/legal/terms.md': TOS,
    'public/robots.txt': 'User-agent: *\nDisallow: /\n',
    'node_modules/x/terms.md': 'Bots are prohibited.',
    'src/main.js': 'bots are prohibited',
  });
  try {
    const env = baseEnv(root, { 'INPUT_MIN-SEVERITY': 'medium', 'INPUT_INCLUDE': '**/*terms*, **/robots.txt' });
    fs.writeFileSync(env.GITHUB_EVENT_PATH, JSON.stringify({ ref: 'refs/heads/main' }));
    const gh = mockGitHub({});
    const r = await L.run(env, { fetch: gh.fetch, log: () => {} });
    assert.equal(gh.calls.length, 0);
    assert.deepEqual(r.scanned.sort(), ['docs/legal/terms.md', 'public/robots.txt']);
    assert.deepEqual(r.findings.map((f) => f.rule).sort(), ['AR001', 'AR002', 'RB002']);
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

test('run() rejects an invalid fail-on value', async () => {
  await assert.rejects(L.run({ 'INPUT_FAIL-ON': 'severe' }, { log: () => {} }), /Invalid fail-on/);
});

test('every rule has a unique id and complete metadata', () => {
  const ids = L.ALL_RULES.map((r) => r.id);
  assert.equal(new Set(ids).size, ids.length);
  for (const r of L.ALL_RULES) {
    for (const k of ['id', 'name', 'severity', 'title', 'rationale']) assert.ok(r[k], `${r.id} missing ${k}`);
  }
});
