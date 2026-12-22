// Tests for areg-client. Run with: node --test index.test.ts   (Node >= 23.6, or 22.6+ with --experimental-strip-types)
// A small in-process AREG registry (draft-schemacommons-areg-01 §5) is started on 127.0.0.1 for each suite.

import { test, describe, before, after } from "node:test";
import assert from "node:assert/strict";
import http from "node:http";
import type { AddressInfo } from "node:net";
import { randomUUID } from "node:crypto";
import {
  AregClient,
  AregError,
  AregYankedError,
  AregValidationError,
  AREG_MEDIA_TYPE,
  canonicalize,
  signingPayload,
  definitionDigest,
  definitionIdentity,
  entryFromDefinition,
  signDefinition,
  signLegacy,
  verifyDefinitionSignature,
  verifyLegacySignature,
  importJwk,
  isSmallOrderEd25519,
  verifyEntry,
  validateNewEntry,
  validatePatch,
  buildListQuery,
  type JwkSet,
  type NewRegistryEntry,
  type RegistryEntry,
} from "./index.ts";

// ---------------------------------------------------------------------------
// Fake registry
// ---------------------------------------------------------------------------

type Stored = RegistryEntry & { _owner: string };

interface Recorded {
  method: string;
  url: string;
  headers: http.IncomingHttpHeaders;
  body: string;
}

function semverCmp(a: string, b: string): number {
  const pa = a.split(".").map(Number);
  const pb = b.split(".").map(Number);
  for (let i = 0; i < 3; i++) if (pa[i] !== pb[i]) return pa[i] - pb[i];
  return 0;
}

class FakeRegistry {
  entries = new Map<string, Stored>();
  requests: Recorded[] = [];
  files = new Map<string, { type: string; body: string }>();
  server: http.Server;
  origin = "";

  constructor() {
    this.server = http.createServer((req, res) => {
      let body = "";
      req.on("data", (c) => (body += c));
      req.on("end", () => {
        this.requests.push({ method: req.method!, url: req.url!, headers: req.headers, body });
        this.handle(req, body, res);
      });
    });
  }

  async start(): Promise<void> {
    await new Promise<void>((r) => this.server.listen(0, "127.0.0.1", r));
    this.origin = `http://127.0.0.1:${(this.server.address() as AddressInfo).port}`;
  }

  async stop(): Promise<void> {
    this.server.closeAllConnections();
    await new Promise<void>((r) => this.server.close(() => r()));
  }

  private send(res: http.ServerResponse, status: number, payload: unknown): void {
    res.writeHead(status, { "Content-Type": AREG_MEDIA_TYPE });
    res.end(JSON.stringify(payload));
  }

  private err(res: http.ServerResponse, status: number, code: string, detail: string): void {
    this.send(res, status, { error: code, detail });
  }

  private owner(req: http.IncomingMessage): string | undefined {
    const m = /^Bearer (.+)$/.exec(req.headers.authorization ?? "");
    if (m) return m[1];
    const k = req.headers["x-api-key"];
    return typeof k === "string" ? k : undefined;
  }

  private handle(req: http.IncomingMessage, raw: string, res: http.ServerResponse): void {
    const url = new URL(req.url!, this.origin);
    const p = url.pathname;
    const file = this.files.get(p);
    if (file) {
      res.writeHead(200, { "Content-Type": file.type });
      res.end(file.body);
      return;
    }
    if (p === "/v1/entries/slow") return; // never answers: used for the timeout test

    if (req.method === "GET" && p === "/v1/registry") {
      return this.send(res, 200, {
        sc_standard: "SC-013",
        sc_version: "0.2.0",
        name: "Test Registry",
        base_url: `${this.origin}/v1`,
        conformance_level: "Publish",
        policies: { digest_required: false, signatures_required: false },
        authentication_url: `${this.origin}/docs/auth`,
      });
    }

    let body: Record<string, unknown> = {};
    if (req.method !== "GET") {
      if (req.headers["content-type"] !== AREG_MEDIA_TYPE) return this.err(res, 415, "unsupported_media_type", "use application/areg+json");
      if (!this.owner(req)) return this.err(res, 401, "unauthorized", "authentication required");
      body = JSON.parse(raw);
    }

    if (req.method === "GET" && p === "/v1/entries") {
      const q = url.searchParams;
      const tags = q.getAll("tag");
      const caps = q.getAll("capability");
      const page = Number(q.get("page") ?? 1);
      const perPage = Number(q.get("per_page") ?? 20);
      const all = [...this.entries.values()].filter(
        (e) =>
          (q.get("include_yanked") === "true" || !e.yanked) &&
          (!tags.length || tags.some((t) => e.tags?.includes(t))) &&
          caps.every((c) => e.required_capabilities?.includes(c)) &&
          (!q.has("agent_id") || e.agent_id === q.get("agent_id")) &&
          (!q.has("signed") || (q.get("signed") === "true") === Boolean(e.signatures?.length || e.signature)),
      );
      const slice = all.slice((page - 1) * perPage, page * perPage).map(strip);
      return this.send(res, 200, { entries: slice, total: all.length, page, per_page: perPage });
    }

    let m = /^\/v1\/entries\/([^/]+)$/.exec(p);
    if (m) {
      const e = this.entries.get(decodeURIComponent(m[1]));
      if (req.method === "GET") return e ? this.send(res, 200, strip(e)) : this.err(res, 404, "not_found", "no such entry");
      if (!e) return this.err(res, 404, "not_found", "no such entry");
      if (e._owner !== this.owner(req)) return this.err(res, 403, "forbidden", "not the owner");
      if (e.yanked) return this.err(res, 409, "yanked", "entry is yanked");
      if (req.method === "PATCH") {
        for (const k of Object.keys(body)) {
          if (!["tags", "acpm_profile_url", "outcome_summaries", "publisher"].includes(k)) return this.err(res, 422, "immutable_field", k);
        }
        const rec = e as unknown as Record<string, unknown>;
        for (const k of ["tags", "acpm_profile_url", "outcome_summaries"]) {
          if (body[k] === null) delete rec[k];
          else if (body[k] !== undefined) rec[k] = body[k];
        }
        const pub = body.publisher as { contact?: string | null } | undefined;
        if (pub && pub.contact === null) delete e.publisher.contact;
        else if (pub?.contact) e.publisher.contact = pub.contact;
        e.updated_at = new Date().toISOString();
        return this.send(res, 200, strip(e));
      }
      if (req.method === "DELETE") {
        if (!body.yank_reason) return this.err(res, 400, "bad_request", "yank_reason required");
        e.yanked = true;
        e.yank_reason = String(body.yank_reason);
        e.updated_at = new Date().toISOString();
        return this.send(res, 200, strip(e));
      }
    }

    m = /^\/v1\/resolve\/([^/]+)(?:\/([^/]+))?$/.exec(p);
    if (m && req.method === "GET") {
      const agentId = decodeURIComponent(m[1]);
      const forAgent = [...this.entries.values()].filter((e) => e.agent_id === agentId);
      if (m[2] === undefined) {
        const live = forAgent.filter((e) => !e.yanked).sort((a, b) => semverCmp(b.agent_version, a.agent_version));
        return live.length ? this.send(res, 200, strip(live[0])) : this.err(res, 404, "not_found", "no live version");
      }
      const version = decodeURIComponent(m[2]);
      const e = forAgent.find((x) => x.agent_version === version);
      if (!e) return this.err(res, 404, "not_found", "no such version");
      if (e.yanked) return this.send(res, 410, { error: "yanked", detail: "version yanked", yank_reason: e.yank_reason });
      return this.send(res, 200, strip(e));
    }

    if (req.method === "POST" && p === "/v1/entries") {
      // -01 §5.7: any existing entry for the pair, yanked or not, is a conflict.
      if ([...this.entries.values()].some((e) => e.agent_id === body.agent_id && e.agent_version === body.agent_version)) {
        return this.err(res, 409, "duplicate", "an entry exists for this agent_id and agent_version");
      }
      const owner = [...this.entries.values()].find((e) => e.agent_id === body.agent_id)?._owner;
      if (owner && owner !== this.owner(req)) return this.err(res, 403, "forbidden", "agent_id belongs to another account");
      const registry_id = randomUUID();
      const published_at = new Date().toISOString();
      this.entries.set(registry_id, { ...(body as unknown as RegistryEntry), registry_id, published_at, _owner: this.owner(req)! });
      return this.send(res, 201, { registry_id, published_at });
    }

    this.err(res, 404, "not_found", "unknown route");
  }
}

function strip(e: Stored): RegistryEntry {
  const { _owner, ...rest } = e;
  void _owner;
  return rest as RegistryEntry;
}

const AGENT = "6f1c2b0e-8a4d-4e7b-9c3f-1d2e3f4a5b6c";

function sampleEntry(overrides: Partial<NewRegistryEntry> = {}): NewRegistryEntry {
  return {
    agent_id: AGENT,
    agent_version: "1.0.0",
    publisher: { name: "Example Labs", url: "https://example.org" },
    adef_url: "https://example.org/agents/helper.adef.json",
    tags: ["research", "summarisation"],
    conformance_level: "Tooled",
    required_capabilities: ["web-search"],
    license: "MIT",
    ...overrides,
  } as NewRegistryEntry;
}

function jwsB64(obj: unknown): string {
  return btoa(JSON.stringify(obj)).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

// ---------------------------------------------------------------------------
// Construction and local validation
// ---------------------------------------------------------------------------

describe("AregClient construction", () => {
  test("appends /v1 and trims trailing slashes", () => {
    assert.equal(new AregClient({ baseUrl: "https://reg.example/" }).baseUrl, "https://reg.example/v1");
    assert.equal(new AregClient({ baseUrl: "https://reg.example/api/v1/" }).baseUrl, "https://reg.example/api/v1");
  });

  test("refuses plain HTTP unless explicitly allowed", () => {
    assert.throws(() => new AregClient({ baseUrl: "http://reg.example" }), /HTTPS/);
    assert.equal(new AregClient({ baseUrl: "http://localhost:1", allowInsecureHttp: true }).baseUrl, "http://localhost:1/v1");
    assert.throws(() => new AregClient({ baseUrl: "not a url" }), /invalid baseUrl/);
  });
});

describe("validation", () => {
  test("a well-formed entry has no problems; x-* and _comment are allowed", () => {
    assert.deepEqual(validateNewEntry({ sc_standard: "SC-013", sc_version: "0.2.0", ...sampleEntry(), "x-team": "a", _comment: "hi" }), []);
  });

  test("flags bad ids, versions, URIs, enums, unknown keys and registry-assigned fields", () => {
    const problems = validateNewEntry({
      ...sampleEntry(),
      agent_id: "not-a-uuid",
      agent_version: "1.0",
      adef_url: "relative/path",
      conformance_level: "Gold",
      registry_id: "x",
      colour: "blue",
    });
    assert.equal(problems.length, 6, problems.join("\n"));
  });

  test("agent_version is MAJOR.MINOR.PATCH only (§4.2.1)", () => {
    for (const v of ["1.0.0-beta.1", "01.0.0", "1.0.0+build"]) {
      assert.ok(validateNewEntry(sampleEntry({ agent_version: v })).some((x) => x.startsWith("agent_version")), v);
    }
  });

  test("adef_url or the deprecated aaif_url is required; digest format is checked", () => {
    const { adef_url, ...noUrl } = sampleEntry();
    void adef_url;
    assert.ok(validateNewEntry(noUrl).includes("adef_url is required"));
    assert.deepEqual(validateNewEntry({ ...noUrl, aaif_url: "https://example.org/a.json" }), []);
    assert.equal(validateNewEntry(sampleEntry({ definition_digest: "sha256:ABC" })).length, 1);
  });

  test("signed entries need publisher.public_key_url and detached JWS values", () => {
    const p = validateNewEntry(sampleEntry({ signatures: ["aaa.bbb.ccc"] }));
    assert.ok(p.some((x) => x.includes("compact detached JWS")));
    const q = validateNewEntry(sampleEntry({ signatures: ["aaa..ccc"] }));
    assert.deepEqual(q, ["publisher.public_key_url is required when the entry is signed"]);
  });

  test("outcome_summaries items are checked", () => {
    const p = validateNewEntry(sampleEntry({ outcome_summaries: [{ url: "https://e.org/s.json", digest: "sha256:" + "a".repeat(64), "x-note": 1 }, { url: "nope", extra: 1 } as never] }));
    assert.equal(p.length, 2, p.join("\n"));
  });

  test("patch may only touch mutable fields; null removes (§5.8)", () => {
    assert.deepEqual(validatePatch({ tags: ["a"], outcome_summaries: null, publisher: { contact: "ops@example.org" } }), []);
    assert.deepEqual(validatePatch({ acpm_profile_url: null, publisher: { contact: null } }), []);
    assert.equal(validatePatch({ agent_version: "2.0.0", publisher: { name: "X" } }).length, 2);
    assert.deepEqual(validatePatch({}), ["patch is empty"]);
  });

  test("list query uses repeated keys, new -01 filters, and enforces page limits (§5.3)", () => {
    assert.equal(
      buildListQuery({ tag: ["a", "b"], capability: "c", agent_id: AGENT, signed: false, include_yanked: true }).toString(),
      `tag=a&tag=b&capability=c&agent_id=${AGENT}&signed=false&include_yanked=true`,
    );
    assert.throws(() => buildListQuery({ per_page: 101 }), RangeError);
    assert.throws(() => buildListQuery({ page: 0 }), RangeError);
  });
});

// ---------------------------------------------------------------------------
// Client against the fake registry
// ---------------------------------------------------------------------------

describe("AregClient against a registry", () => {
  const reg = new FakeRegistry();
  let alice: AregClient;
  let bob: AregClient;
  let anon: AregClient;

  before(async () => {
    await reg.start();
    alice = new AregClient({ baseUrl: reg.origin, token: "alice", allowInsecureHttp: true, headers: { "User-Agent": "areg-client-test" } });
    bob = new AregClient({ baseUrl: reg.origin, getAuthHeaders: async () => ({ "X-Api-Key": "bob" }), allowInsecureHttp: true });
    anon = new AregClient({ baseUrl: reg.origin, allowInsecureHttp: true, timeoutMs: 200 });
  });
  after(() => reg.stop());

  test("getRegistryInfo reads the registry description (§4.3)", async () => {
    const info = await anon.getRegistryInfo();
    assert.equal(info.sc_standard, "SC-013");
    assert.equal(info.conformance_level, "Publish");
    assert.equal(info.base_url, `${reg.origin}/v1`);
    assert.equal(reg.requests.at(-1)!.url, "/v1/registry");
  });

  test("publish registers an identity with the AREG media type and bearer auth", async () => {
    const out = await alice.publish(sampleEntry());
    assert.match(out.registry_id, /^[0-9a-f-]{36}$/);
    const r = reg.requests.at(-1)!;
    assert.equal(r.method, "POST");
    assert.equal(r.url, "/v1/entries");
    assert.equal(r.headers["content-type"], AREG_MEDIA_TYPE);
    assert.equal(r.headers.authorization, "Bearer alice");
    assert.equal(r.headers["user-agent"], "areg-client-test");
    const sent = JSON.parse(r.body);
    assert.equal(sent.sc_standard, "SC-013");
    assert.equal(sent.sc_version, "0.2.0");

    const got = await anon.getEntry(out.registry_id);
    assert.equal(got.agent_version, "1.0.0");
    assert.equal(got.publisher.name, "Example Labs");
  });

  test("duplicate (agent_id, agent_version) surfaces as AregError 409 with the server's code", async () => {
    await assert.rejects(alice.publish(sampleEntry()), (e: unknown) => {
      assert.ok(e instanceof AregError);
      assert.equal(e.status, 409);
      assert.equal(e.code, "duplicate");
      assert.match(e.detail!, /exists/);
      return true;
    });
  });

  test("invalid entries and missing credentials fail locally without a request", async () => {
    const count = reg.requests.length;
    await assert.rejects(alice.publish(sampleEntry({ agent_id: "nope" })), AregValidationError);
    await assert.rejects(anon.publish(sampleEntry({ agent_version: "9.9.9" })), /require authentication/);
    assert.equal(reg.requests.length, count);
  });

  test("custom auth headers work; another account cannot publish under alice's agent_id (403)", async () => {
    const out = await bob.publish(sampleEntry({ agent_id: "0d9e8f7a-6b5c-4d3e-8f1a-2b3c4d5e6f70", tags: ["other"] }));
    assert.equal(reg.requests.at(-1)!.headers["x-api-key"], "bob");
    assert.ok(out.registry_id);
    await assert.rejects(bob.publish(sampleEntry({ agent_version: "7.0.0" })), (e: unknown) => e instanceof AregError && e.status === 403);
  });

  test("resolve returns the highest live version; a yanked version raises AregYankedError (§5.5, §5.6)", async () => {
    const v2 = await alice.publish(sampleEntry({ agent_version: "2.0.0" }));
    await alice.publish(sampleEntry({ agent_version: "1.10.0" }));
    assert.equal((await anon.resolve(AGENT)).agent_version, "2.0.0");

    const yanked = await alice.yankEntry(v2.registry_id, "credential leak in 2.0.0");
    assert.equal(yanked.yanked, true);
    assert.equal(yanked.yank_reason, "credential leak in 2.0.0");
    assert.ok(yanked.updated_at);
    assert.equal((await anon.resolve(AGENT)).agent_version, "1.10.0");

    await assert.rejects(anon.resolve(AGENT, "2.0.0"), (e: unknown) => {
      assert.ok(e instanceof AregYankedError);
      assert.equal(e.status, 410);
      assert.equal(e.yankReason, "credential leak in 2.0.0");
      return true;
    });
    // A yanked version can never be published again (§7.2).
    await assert.rejects(alice.publish(sampleEntry({ agent_version: "2.0.0" })), (e: unknown) => e instanceof AregError && e.status === 409);
  });

  test("yanking twice is a 409; an empty reason is rejected locally", async () => {
    const out = await alice.publish(sampleEntry({ agent_version: "3.0.0" }));
    await alice.yankEntry(out.registry_id, "superseded");
    await assert.rejects(alice.yankEntry(out.registry_id, "again"), (e: unknown) => e instanceof AregError && e.status === 409);
    await assert.rejects(alice.yankEntry(out.registry_id, "  "), AregValidationError);
  });

  test("updateEntry changes and removes mutable fields; other owners get 403; immutable fields never leave the client", async () => {
    const out = await alice.publish(sampleEntry({ agent_version: "4.0.0", acpm_profile_url: "https://example.org/acpm.json" }));
    const updated = await alice.updateEntry(out.registry_id, {
      tags: ["research", "beta"],
      acpm_profile_url: null,
      outcome_summaries: [{ url: "https://example.org/outcomes/1.json" }],
      publisher: { contact: "ops@example.org" },
    });
    assert.deepEqual(updated.tags, ["research", "beta"]);
    assert.equal(updated.publisher.contact, "ops@example.org");
    assert.equal("acpm_profile_url" in updated, false);
    assert.equal(updated.outcome_summaries?.length, 1);
    assert.ok(updated.updated_at);
    assert.equal(reg.requests.at(-1)!.method, "PATCH");

    await assert.rejects(bob.updateEntry(out.registry_id, { tags: ["x"] }), (e: unknown) => e instanceof AregError && e.status === 403);
    const count = reg.requests.length;
    await assert.rejects(alice.updateEntry(out.registry_id, { agent_version: "5.0.0" } as never), AregValidationError);
    assert.equal(reg.requests.length, count);
  });

  test("listEntries sends filters as repeated query keys; iterateEntries walks every page", async () => {
    const page = await anon.listEntries({ tag: ["research", "other"], capability: "web-search", per_page: 2 });
    assert.equal(reg.requests.at(-1)!.url, "/v1/entries?tag=research&tag=other&capability=web-search&per_page=2");
    assert.equal(page.entries.length, 2);
    assert.equal(page.per_page, 2);

    const live = [...reg.entries.values()].filter((e) => !e.yanked).length;
    const all: RegistryEntry[] = [];
    for await (const e of anon.iterateEntries({ per_page: 2 })) all.push(e);
    assert.equal(all.length, live);
    assert.equal(new Set(all.map((e) => e.registry_id)).size, all.length);

    const withYanked: RegistryEntry[] = [];
    for await (const e of anon.iterateEntries({ include_yanked: true, per_page: 3 })) withYanked.push(e);
    assert.equal(withYanked.length, reg.entries.size);

    const versions: string[] = [];
    for await (const e of anon.iterateEntries({ agent_id: AGENT, include_yanked: true })) versions.push(e.agent_version);
    assert.deepEqual(versions.sort(), ["1.0.0", "1.10.0", "2.0.0", "3.0.0", "4.0.0"]);
  });

  test("404s and path encoding", async () => {
    await assert.rejects(anon.getEntry("does not/exist"), (e: unknown) => {
      assert.ok(e instanceof AregError);
      assert.equal(e.status, 404);
      assert.equal(e.code, "not_found");
      return true;
    });
    assert.equal(reg.requests.at(-1)!.url, "/v1/entries/does%20not%2Fexist");
  });

  test("requests time out", async () => {
    await assert.rejects(anon.getEntry("slow"), (e: unknown) => (e as Error).name === "TimeoutError");
  });

  test("a caller's AbortSignal cancels a request", async () => {
    const ac = new AbortController();
    const p = alice.getEntry("slow", { signal: ac.signal });
    ac.abort();
    await assert.rejects(p, (e: unknown) => (e as Error).name === "AbortError");
  });
});

// ---------------------------------------------------------------------------
// Canonical form, payload, digest (§6.1, §6.2)
// ---------------------------------------------------------------------------

describe("canonicalization (RFC 8785)", () => {
  test("sorts keys by UTF-16 code units and drops whitespace", () => {
    assert.equal(canonicalize({ b: 1, a: { d: true, c: null }, "€": 1, "\r": 2 }), '{"\\r":2,"a":{"c":null,"d":true},"b":1,"€":1}');
  });

  test("ECMAScript number and string serialization", () => {
    assert.equal(canonicalize([-0, 1e21, 0.000001, 1e-7, 4.5, 333333333.3333333]), "[0,1e+21,0.000001,1e-7,4.5,333333333.3333333]");
    assert.equal(canonicalize("\u000f\n\"\\"), '"\\u000f\\n\\"\\\\"');
    assert.throws(() => canonicalize(NaN), TypeError);
  });
});

describe("signing payload and definition digest", () => {
  const def = { agent: { id: AGENT, version: "1.0.0" }, provenance: { license: "MIT" } };

  test("signature fields are removed at the root and in provenance; empty provenance is dropped", async () => {
    const signed = { ...def, signature: "x..y", signatures: ["a..b"], provenance: { license: "MIT", signatures: ["c..d"] } };
    assert.equal(signingPayload(signed), signingPayload(def));
    assert.equal(signingPayload({ agent: def.agent, provenance: { signatures: ["c..d"] } }), canonicalize({ agent: def.agent }));
    const d = await definitionDigest(signed);
    assert.match(d, /^sha256:[0-9a-f]{64}$/);
    assert.equal(d, await definitionDigest(def));
    assert.notEqual(d, await definitionDigest({ ...def, agent: { ...def.agent, version: "1.0.1" } }));
  });

  test("definitionIdentity reads agent.* paths and falls back to -00 root fields", () => {
    assert.deepEqual(definitionIdentity({ agent: { id: AGENT, version: "1.0.0", required_capabilities: ["x"] }, provenance: { license: "MIT" } }), {
      agent_id: AGENT,
      version: "1.0.0",
      required_capabilities: ["x"],
      license: "MIT",
    });
    assert.equal(definitionIdentity({ agent_id: AGENT, version: "0.3.0" }).version, "0.3.0");
  });
});

// ---------------------------------------------------------------------------
// Signatures (§6.3–§6.6)
// ---------------------------------------------------------------------------

describe("signatures", () => {
  const def = { agent: { id: AGENT, version: "1.0.0", name: "helper" }, tools: ["search"] };

  async function keySet(kp: CryptoKeyPair, kid: string): Promise<JwkSet> {
    return { keys: [{ ...(await crypto.subtle.exportKey("jwk", kp.publicKey)), kid }] };
  }

  test("EdDSA round-trip, key order independence, tamper detection", async () => {
    const kp = (await crypto.subtle.generateKey({ name: "Ed25519" }, true, ["sign", "verify"])) as CryptoKeyPair;
    const jws = await signDefinition(def, kp.privateKey, { kid: "ed1" });
    assert.match(jws, /^[\w-]+\.\.[\w-]+$/);
    const ks = await keySet(kp, "ed1");
    assert.equal(await verifyDefinitionSignature(jws, def, ks), "valid");
    assert.equal(await verifyDefinitionSignature(jws, { tools: ["search"], agent: { name: "helper", version: "1.0.0", id: AGENT } }, ks), "valid");
    // Signing payload ignores signature fields, so embedding the signature keeps it valid.
    assert.equal(await verifyDefinitionSignature(jws, { ...def, provenance: { signatures: [jws] } }, ks), "valid");
    assert.equal(await verifyDefinitionSignature(jws, { ...def, tools: [] }, ks), "invalid");
  });

  test("ES256 and RS256 round-trips; RSA keys under 2048 bits are refused", async () => {
    const ec = (await crypto.subtle.generateKey({ name: "ECDSA", namedCurve: "P-256" }, true, ["sign", "verify"])) as CryptoKeyPair;
    assert.equal(await verifyDefinitionSignature(await signDefinition(def, ec.privateKey, { kid: "ec" }), def, await keySet(ec, "ec")), "valid");

    const rsaParams = (bits: number) => ({ name: "RSASSA-PKCS1-v1_5", modulusLength: bits, publicExponent: new Uint8Array([1, 0, 1]), hash: "SHA-256" });
    const rsa = (await crypto.subtle.generateKey(rsaParams(2048), true, ["sign", "verify"])) as CryptoKeyPair;
    assert.equal(await verifyDefinitionSignature(await signDefinition(def, rsa.privateKey, { kid: "r" }), def, await keySet(rsa, "r")), "valid");
    const weak = (await crypto.subtle.generateKey(rsaParams(1024), true, ["sign", "verify"])) as CryptoKeyPair;
    assert.equal(await verifyDefinitionSignature(await signDefinition(def, weak.privateKey, { kid: "w" }), def, await keySet(weak, "w")), "invalid");
  });

  test("header rules: kid required, unknown kid is not a failure, crit/b64/none rejected", async () => {
    const kp = (await crypto.subtle.generateKey({ name: "Ed25519" }, true, ["sign", "verify"])) as CryptoKeyPair;
    const ks = await keySet(kp, "ed1");
    assert.throws(() => signDefinition(def, kp.privateKey, { kid: "" }), /kid is required/);
    const noKid = await signLegacy(signingPayloadObject(def), kp.privateKey);
    assert.equal(await verifyDefinitionSignature(noKid, def, ks), "invalid");
    assert.equal(await verifyDefinitionSignature(await signDefinition(def, kp.privateKey, { kid: "other" }), def, ks), "unknown_key");
    const sig = (await signDefinition(def, kp.privateKey, { kid: "ed1" })).split("..")[1];
    for (const h of [{ alg: "EdDSA", kid: "ed1", crit: ["exp"] }, { alg: "EdDSA", kid: "ed1", b64: false }, { alg: "none", kid: "ed1" }, { alg: "HS256", kid: "ed1" }]) {
      assert.equal(await verifyDefinitionSignature(`${jwsB64(h)}..${sig}`, def, ks), "invalid", JSON.stringify(h));
    }
  });

  test("Ed25519 small-order keys are refused in any encoding (§6.3)", async () => {
    const hex = (h: string) => Uint8Array.from(h.match(/../g)!.map((b) => parseInt(b, 16)));
    const one = new Uint8Array(32);
    one[0] = 1; // identity point (0, 1)
    const negOneSigned = hex("ecffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff"); // y = p-1 with x sign bit set
    const nonCanonicalOne = hex("eeffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff7f"); // y = p+1 ≡ 1
    const order8 = hex("26e8958fc2b227b045c3f489f2ef98f0d5dfac05d3c63339b13802886d53fc05");
    for (const k of [one, negOneSigned, nonCanonicalOne, order8, new Uint8Array(32)]) assert.equal(isSmallOrderEd25519(k), true);

    const kp = (await crypto.subtle.generateKey({ name: "Ed25519" }, true, ["sign", "verify"])) as CryptoKeyPair;
    const raw = new Uint8Array(await crypto.subtle.exportKey("raw", kp.publicKey));
    assert.equal(isSmallOrderEd25519(raw), false);
    const x = btoa(String.fromCharCode(...order8)).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
    await assert.rejects(importJwk({ kty: "OKP", crv: "Ed25519", x }, "EdDSA"), /small order/);
  });

  test("the hard-coded order-8 y-coordinate really satisfies d*y^4 + 2*y^2 - 1 = 0 (mod p)", () => {
    const p = 2n ** 255n - 19n;
    const mod = (a: bigint) => ((a % p) + p) % p;
    const pow = (b: bigint, e: bigint): bigint => {
      let r = 1n;
      b = mod(b);
      for (; e > 0n; e >>= 1n, b = mod(b * b)) if (e & 1n) r = mod(r * b);
      return r;
    };
    const d = mod(-121665n * pow(121666n, p - 2n));
    const y = 0x5fc536d880238b13933c6d305acdfd5f098eff289f4c345b027b2c28f95e826n;
    assert.equal(mod(d * y ** 4n + 2n * y * y - 1n), 0n);
  });

  test("legacy -00 signature: whole document, PEM or JWK Set", async () => {
    const kp = (await crypto.subtle.generateKey({ name: "ECDSA", namedCurve: "P-256" }, true, ["sign", "verify"])) as CryptoKeyPair;
    const doc = { agent_id: AGENT, version: "0.9.0", name: "old" };
    const jws = await signLegacy(doc, kp.privateKey);
    const spki = new Uint8Array(await crypto.subtle.exportKey("spki", kp.publicKey));
    assert.equal(await verifyLegacySignature(jws, doc, { pem: [btoa(String.fromCharCode(...spki))] }), true);
    assert.equal(await verifyLegacySignature(jws, doc, await keySet(kp, "k")), true);
    assert.equal(await verifyLegacySignature(jws, { ...doc, version: "0.9.1" }, await keySet(kp, "k")), false);
  });
});

/** The legacy signer signs the whole document, so feeding it the stripped definition yields a kid-less JWS over the -01 payload. */
function signingPayloadObject(def: object): unknown {
  return JSON.parse(signingPayload(def));
}

// ---------------------------------------------------------------------------
// verifyEntry end-to-end (§6.4)
// ---------------------------------------------------------------------------

describe("verifyEntry end-to-end", () => {
  const reg = new FakeRegistry();
  let client: AregClient;
  let kp: CryptoKeyPair;
  let ec: CryptoKeyPair;
  const agentId = "a1b2c3d4-e5f6-4a7b-8c9d-0e1f2a3b4c5d";
  const definition = {
    agent: { id: agentId, version: "1.2.0", name: "signed-agent", required_capabilities: ["web-search", "code-exec"] },
    provenance: { license: "Apache-2.0" },
  };
  const legacyDoc = { agent_id: agentId, version: "0.9.0", name: "signed-agent" };
  const publisher = () => ({ name: "Carol", url: "https://carol.example", public_key_url: `${reg.origin}/keys/jwks.json` });

  before(async () => {
    await reg.start();
    client = new AregClient({ baseUrl: reg.origin, token: "carol", allowInsecureHttp: true });
    kp = (await crypto.subtle.generateKey({ name: "Ed25519" }, true, ["sign", "verify"])) as CryptoKeyPair;
    ec = (await crypto.subtle.generateKey({ name: "ECDSA", namedCurve: "P-256" }, true, ["sign", "verify"])) as CryptoKeyPair;
    const edJwk = await crypto.subtle.exportKey("jwk", kp.publicKey);
    const ecJwk = await crypto.subtle.exportKey("jwk", ec.publicKey);
    const spki = new Uint8Array(await crypto.subtle.exportKey("spki", ec.publicKey));
    const pem = `-----BEGIN PUBLIC KEY-----\n${btoa(String.fromCharCode(...spki)).replace(/(.{64})/g, "$1\n")}\n-----END PUBLIC KEY-----\n`;
    reg.files.set("/adef/signed.json", { type: "application/json", body: JSON.stringify(definition) });
    reg.files.set("/aaif/legacy.json", { type: "application/json", body: JSON.stringify(legacyDoc) });
    reg.files.set("/keys/jwks.json", { type: "application/json", body: JSON.stringify({ keys: [{ ...edJwk, kid: "ed-main", use: "sig" }, { ...ecJwk, kid: "ec-main" }] }) });
    reg.files.set("/keys/key.pem", { type: "text/plain", body: pem });
  });
  after(() => reg.stop());

  test("entryFromDefinition + signDefinition + publish → verify is valid", async () => {
    const sigs = [await signDefinition(definition, kp.privateKey, { kid: "ed-main" }), await signDefinition(definition, ec.privateKey, { kid: "ec-main" })];
    const entry = await entryFromDefinition(definition, { adef_url: `${reg.origin}/adef/signed.json`, publisher: publisher(), signatures: sigs, tags: ["demo"] });
    assert.equal(entry.agent_id, agentId);
    assert.equal(entry.agent_version, "1.2.0");
    assert.deepEqual(entry.required_capabilities, ["web-search", "code-exec"]);
    assert.equal(entry.license, "Apache-2.0");
    assert.equal(entry.definition_digest, await definitionDigest(definition));

    const { registry_id } = await client.publish(entry);
    const v = await client.verify(await client.getEntry(registry_id));
    assert.deepEqual(v.problems, []);
    assert.equal(v.status, "valid");
    assert.deepEqual(v.signatures, ["valid", "valid"]);
    assert.equal(v.yanked, false);
  });

  test("legacy -00 entry (aaif_url + signature + PEM) still verifies", async () => {
    const { registry_id } = await client.publish({
      sc_version: "0.1.0",
      agent_id: agentId,
      agent_version: "0.9.0",
      publisher: { name: "Carol", url: "https://carol.example", public_key_url: `${reg.origin}/keys/key.pem` },
      aaif_url: `${reg.origin}/aaif/legacy.json`,
      signature: await signLegacy(legacyDoc, ec.privateKey),
    });
    const v = await client.verify(await client.getEntry(registry_id));
    assert.deepEqual(v.problems, []);
    assert.equal(v.status, "valid");
    assert.equal(v.legacySignature, "valid");
  });

  test("invalid when version, digest or capabilities disagree with the definition", async () => {
    const base = await client.resolve(agentId, "1.2.0");
    const v1 = await client.verify({ ...base, agent_version: "1.3.0" });
    assert.equal(v1.status, "invalid");
    assert.ok(v1.problems.some((p) => p.includes("agent.version does not match")));
    const v2 = await client.verify({ ...base, definition_digest: "sha256:" + "0".repeat(64) });
    assert.ok(v2.problems.includes("definition_digest does not match the definition"));
    const v3 = await client.verify({ ...base, required_capabilities: ["web-search"] });
    assert.ok(v3.problems.some((p) => p.includes("required_capabilities")));
  });

  test("a signature over other content is invalid; a signature by an unknown kid alone is 'unverified'", async () => {
    const base = await client.resolve(agentId, "1.2.0");
    const forged = await signDefinition({ ...definition, agent: { ...definition.agent, name: "evil" } }, kp.privateKey, { kid: "ed-main" });
    const bad = await client.verify({ ...base, signatures: [forged] });
    assert.equal(bad.status, "invalid");
    assert.deepEqual(bad.signatures, ["invalid"]);

    const stranger = (await crypto.subtle.generateKey({ name: "Ed25519" }, true, ["sign", "verify"])) as CryptoKeyPair;
    const unknown = await client.verify({ ...base, signatures: [await signDefinition(definition, stranger.privateKey, { kid: "nobody" })] });
    assert.equal(unknown.status, "unverified");
    assert.deepEqual(unknown.signatures, ["unknown_key"]);

    const pemOnly = await client.verify({ ...base, publisher: { ...base.publisher, public_key_url: `${reg.origin}/keys/key.pem` } });
    assert.equal(pemOnly.status, "invalid");
    assert.ok(pemOnly.problems.some((p) => p.includes("PEM key is accepted only")));
  });

  test("unsigned entries and HTTPS enforcement", async () => {
    const entry = await entryFromDefinition(definition, { adef_url: `${reg.origin}/adef/signed.json`, publisher: { name: "Carol", url: "https://carol.example" } });
    const asStored = { ...entry, sc_standard: "SC-013", sc_version: "0.2.0", registry_id: randomUUID(), published_at: new Date().toISOString() } as RegistryEntry;
    assert.equal((await client.verify(asStored)).status, "unsigned");
    const strict = await verifyEntry(asStored);
    assert.equal(strict.status, "invalid");
    assert.ok(strict.problems.some((p) => p.includes("HTTPS")));
  });
});
