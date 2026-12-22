/**
 * areg-client — a dependency-free TypeScript client for the Agent Registry (AREG) REST API.
 *
 * Specification implemented: IETF Internet-Draft draft-schemacommons-areg-01,
 * "Agent Registry (AREG)", B. van Bussel, 15 December 2026 (an individual submission,
 * not an IETF standard). Entries written under -00 (sc_version 0.1.0: `aaif_url`,
 * single `signature`) are still read and verified.
 *   https://www.ietf.org/archive/id/draft-schemacommons-areg-01.txt
 *
 * Section references in comments ("§5.7") point at -01.
 * Runs anywhere with WHATWG fetch + WebCrypto: Node >= 20.3, Deno, Bun, modern browsers.
 */

// ---------------------------------------------------------------------------
// Constants
// ---------------------------------------------------------------------------

/** Value of `sc_standard` in every entry and registry description (§4.2.1). */
export const SC_STANDARD = "SC-013" as const;
/** AREG version this client writes by default (-01 uses 0.2.0; 0.1.0 entries remain valid). */
export const SC_VERSION = "0.2.0";
/** Media type for request and response bodies (§5.1, §11). */
export const AREG_MEDIA_TYPE = "application/areg+json";
/** Largest page size a registry must serve (§5.3). */
export const MAX_PER_PAGE = 100;
/** Allowed values of an entry's `conformance_level` (§4.2.4). */
export const CONFORMANCE_LEVELS = [
  "Core",
  "Tooled",
  "Portable",
  "Multi-agent",
  "Observable",
  "Enterprise",
  "Stateful",
] as const;
export type ConformanceLevel = (typeof CONFORMANCE_LEVELS)[number];
/** Conformance levels a registry itself can claim in its description (§4.3, §9). */
export type RegistryConformanceLevel = "Discover" | "Publish" | "Signed" | "Full";
/** JWS algorithms a verifier must (EdDSA, ES256) or should (RS256) support (§6.3). */
export type JwsAlgorithm = "EdDSA" | "ES256" | "RS256";

/** Every root key §4.1 defines for an entry. Anything else must be `x-*` or `_comment`. */
const ENTRY_KEYS = new Set([
  "sc_standard",
  "sc_version",
  "registry_id",
  "agent_id",
  "agent_version",
  "published_at",
  "updated_at",
  "publisher",
  "adef_url",
  "aaif_url",
  "definition_digest",
  "signatures",
  "signature",
  "tags",
  "conformance_level",
  "required_capabilities",
  "acpm_profile_url",
  "outcome_summaries",
  "yanked",
  "yank_reason",
  "license",
  "_comment",
]);
/** Fields a publisher may change after publication (§5.8). */
const MUTABLE_TOP_LEVEL = new Set(["tags", "acpm_profile_url", "outcome_summaries", "publisher"]);
/** Fields the registry assigns (§4.2.1, §5.7). */
const REGISTRY_ASSIGNED = ["registry_id", "published_at", "updated_at"] as const;

// ---------------------------------------------------------------------------
// Types (§4)
// ---------------------------------------------------------------------------

/** `x-*` extension keys allowed at the root of an entry or registry description (§4.2.1). */
export type ExtensionFields = { [key: `x-${string}`]: unknown };

/** The publisher block of a registry entry (§4.2.2). */
export interface Publisher {
  name: string;
  url: string;
  /** REQUIRED when the entry is signed. A JWK Set (PEM only for the deprecated `signature`). */
  public_key_url?: string;
  /** Email address or URI. The only publisher field that can be changed later. */
  contact?: string;
}

/** A pointer to an outcome summary for this agent version (§4.1, §4.2.4). */
export interface OutcomeSummary {
  url: string;
  /** "sha256:" + lowercase hex, computed like the definition digest. */
  digest?: string;
  contract_id?: string;
  [key: `x-${string}`]: unknown;
}

interface RegistryEntryFields {
  sc_standard: typeof SC_STANDARD;
  sc_version: string;
  registry_id: string;
  agent_id: string;
  agent_version: string;
  published_at: string;
  updated_at?: string | null;
  publisher: Publisher;
  /** URL of the agent definition (ADEF). REQUIRED unless the deprecated `aaif_url` is given. */
  adef_url?: string;
  /** @deprecated -00 name for `adef_url`. */
  aaif_url?: string;
  /** "sha256:" + lowercase hex SHA-256 of the definition's signing payload (§6.2). */
  definition_digest?: string;
  /** Compact detached JWS values, one per signer (§6.3). */
  signatures?: string[];
  /** @deprecated single compact detached JWS over the whole definition (§6.6). */
  signature?: string | null;
  tags?: string[];
  conformance_level?: ConformanceLevel;
  required_capabilities?: string[];
  acpm_profile_url?: string | null;
  outcome_summaries?: OutcomeSummary[];
  yanked?: boolean;
  yank_reason?: string | null;
  license?: string;
  _comment?: string;
}

/** A registry entry as returned by an AREG server (§4.1, §4.2). */
export type RegistryEntry = RegistryEntryFields & ExtensionFields;

/**
 * What a publisher sends to `POST /v1/entries` (§5.7): the entry without registry-assigned
 * and lifecycle fields. `sc_standard` and `sc_version` are filled in when omitted.
 */
export type NewRegistryEntry = Omit<
  RegistryEntryFields,
  "registry_id" | "published_at" | "updated_at" | "yanked" | "yank_reason" | "sc_standard" | "sc_version"
> & {
  sc_standard?: typeof SC_STANDARD;
  sc_version?: string;
} & ExtensionFields;

/** Body of `PATCH /v1/entries/{registry_id}`: only mutable fields; `null` removes a field (§5.8). */
export interface EntryPatch {
  tags?: string[] | null;
  acpm_profile_url?: string | null;
  outcome_summaries?: OutcomeSummary[] | null;
  publisher?: { contact?: string | null };
}

/** Query parameters of `GET /v1/entries` (§5.3). */
export interface ListEntriesParams {
  /** Repeatable; entries matching ANY tag are returned. */
  tag?: string | string[];
  /** Repeatable; entries must have ALL listed `required_capabilities`. */
  capability?: string | string[];
  conformance_level?: ConformanceLevel;
  /** Exact match on `publisher.url`. */
  publisher_url?: string;
  /** Every version of one agent. */
  agent_id?: string;
  /** Entries registered for one exact definition document. */
  definition_digest?: string;
  /** true: only signed entries; false: only unsigned entries. */
  signed?: boolean;
  include_yanked?: boolean;
  /** 1-based page number (default 1). */
  page?: number;
  /** Page size, 1..100 (server default 20). */
  per_page?: number;
}

/** Response of `GET /v1/entries` (§5.3). Ordered by `published_at` descending, then `registry_id`. */
export interface ListEntriesResponse {
  entries: RegistryEntry[];
  total: number;
  page: number;
  per_page: number;
}

/** Response of `POST /v1/entries` (§5.7). */
export interface PublishResult {
  registry_id: string;
  published_at: string;
}

/** Response of `GET /v1/registry` (§4.3). */
export type RegistryDescription = {
  sc_standard: typeof SC_STANDARD;
  sc_version: string;
  name: string;
  /** Base URL of the API, ending in "/v1". */
  base_url: string;
  operator?: { name: string; url?: string; contact?: string };
  conformance_level: RegistryConformanceLevel;
  signature_algorithms?: unknown;
  policies?: {
    definition_fetched?: boolean;
    digest_required?: boolean;
    signatures_required?: boolean;
    key_origin_checked?: boolean;
    [key: `x-${string}`]: unknown;
  };
  /** Where the registry documents its (registry-defined) authentication mechanism. */
  authentication_url?: string;
  terms_url?: string;
  _comment?: string;
} & ExtensionFields;

/** Error body every AREG error response uses (§5.1). */
export interface AregErrorBody {
  error: string;
  detail?: string;
}

/** Per-call options. */
export interface RequestOptions {
  /** Abort the request early (combined with the client timeout). */
  signal?: AbortSignal;
}

type FetchLike = (input: string, init?: RequestInit) => Promise<Response>;
type HeaderMap = Record<string, string>;

export interface AregClientOptions {
  /** Registry server or its base URL, e.g. "https://registry.example.com" ("/v1" is added if missing). */
  baseUrl: string;
  /** Convenience: sent as `Authorization: Bearer <token>` on POST/PATCH/DELETE. */
  token?: string;
  /**
   * The draft leaves authentication to each registry (§5.1; see `authentication_url` in
   * `getRegistryInfo()`). Use this for API keys, refreshing OAuth tokens, etc. Wins over `token`.
   */
  getAuthHeaders?: () => HeaderMap | Promise<HeaderMap>;
  /** Extra headers sent on every request (e.g. a User-Agent). */
  headers?: HeaderMap;
  /** Custom fetch implementation (defaults to globalThis.fetch). */
  fetch?: FetchLike;
  /** Per-request timeout in milliseconds (default 30000). */
  timeoutMs?: number;
  /** The draft requires HTTPS (§10.11). Set true only for local development and tests. */
  allowInsecureHttp?: boolean;
  /** Validate entries and patches locally before sending (default true). */
  validate?: boolean;
}

// ---------------------------------------------------------------------------
// Errors
// ---------------------------------------------------------------------------

interface ErrorInit {
  status: number;
  body: unknown;
  method: string;
  url: string;
}

/** An AREG server answered with a non-2xx status, or with an unreadable body. */
export class AregError extends Error {
  /** HTTP status code (0 when a success response could not be used). */
  readonly status: number;
  /** The `error` short code from the body (§5.1), when present. */
  readonly code: string | undefined;
  /** The `detail` text from the body (§5.1), when present. */
  readonly detail: string | undefined;
  /** The parsed (or raw text) response body. */
  readonly body: unknown;
  readonly method: string;
  readonly url: string;

  constructor(message: string, init: ErrorInit) {
    super(message);
    this.name = "AregError";
    this.status = init.status;
    this.body = init.body;
    this.method = init.method;
    this.url = init.url;
    const b = isRecord(init.body) ? init.body : undefined;
    this.code = b && typeof b.error === "string" ? b.error : undefined;
    this.detail = b && typeof b.detail === "string" ? b.detail : undefined;
  }
}

/** `410 Gone` from `GET /v1/resolve/{agent_id}/{version}`: that version was yanked (§5.6). */
export class AregYankedError extends AregError {
  /** The publisher's stated reason, which the 410 body must include. */
  readonly yankReason: string | undefined;

  constructor(message: string, init: ErrorInit) {
    super(message, init);
    this.name = "AregYankedError";
    const b = isRecord(init.body) ? init.body : undefined;
    this.yankReason = b && typeof b.yank_reason === "string" ? b.yank_reason : undefined;
  }
}

/** Local validation failed; nothing was sent to the registry. */
export class AregValidationError extends Error {
  readonly problems: string[];

  constructor(problems: string[]) {
    super(`AREG validation failed: ${problems.join("; ")}`);
    this.name = "AregValidationError";
    this.problems = problems;
  }
}

// ---------------------------------------------------------------------------
// Validation helpers (§4.2)
// ---------------------------------------------------------------------------

const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
// Semantic Versioning 2.0.0 regular expression (semver.org FAQ) — used for sc_version.
const SEMVER_RE =
  /^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-((?:0|[1-9]\d*|\d*[a-zA-Z-][0-9a-zA-Z-]*)(?:\.(?:0|[1-9]\d*|\d*[a-zA-Z-][0-9a-zA-Z-]*))*))?(?:\+([0-9a-zA-Z-]+(?:\.[0-9a-zA-Z-]+)*))?$/;
// agent_version: MAJOR.MINOR.PATCH, ASCII digits, no leading zeros (§4.2.1).
const AGENT_VERSION_RE = /^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$/;
const DIGEST_RE = /^sha256:[0-9a-f]{64}$/;
const DETACHED_JWS_RE = /^[A-Za-z0-9_-]+\.\.[A-Za-z0-9_-]+$/;
const EMAIL_RE = /^[^\s@]+@[^\s@]+$/;

export function isUuid(value: unknown): value is string {
  return typeof value === "string" && UUID_RE.test(value);
}

/** Full Semantic Versioning 2.0.0 check (pre-release and build metadata allowed). */
export function isSemver(value: unknown): value is string {
  return typeof value === "string" && SEMVER_RE.test(value);
}

/** The stricter `agent_version` form: MAJOR.MINOR.PATCH only (§4.2.1). */
export function isAgentVersion(value: unknown): value is string {
  return typeof value === "string" && AGENT_VERSION_RE.test(value);
}

function isUri(value: unknown): value is string {
  if (typeof value !== "string" || value === "") return false;
  try {
    new URL(value);
    return true;
  } catch {
    return false;
  }
}

function isStringArray(value: unknown): value is string[] {
  return Array.isArray(value) && value.every((v) => typeof v === "string");
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isContact(value: unknown): boolean {
  return typeof value === "string" && (EMAIL_RE.test(value) || isUri(value));
}

function validateOutcomeSummaries(value: unknown, p: string[]): void {
  if (!Array.isArray(value)) {
    p.push("outcome_summaries must be an array");
    return;
  }
  value.forEach((item, i) => {
    if (!isRecord(item)) return void p.push(`outcome_summaries[${i}] must be an object`);
    if (!isUri(item.url)) p.push(`outcome_summaries[${i}].url must be an absolute URI`);
    if (item.digest !== undefined && !(typeof item.digest === "string" && DIGEST_RE.test(item.digest))) {
      p.push(`outcome_summaries[${i}].digest must be "sha256:" + 64 lowercase hex digits`);
    }
    if (item.contract_id !== undefined && typeof item.contract_id !== "string") {
      p.push(`outcome_summaries[${i}].contract_id must be a string`);
    }
    for (const k of Object.keys(item)) {
      if (!["url", "digest", "contract_id"].includes(k) && !k.startsWith("x-")) {
        p.push(`outcome_summaries[${i}].${k} is not a defined key (only x-* extensions are allowed)`);
      }
    }
  });
}

/**
 * Check an entry against the rules of §4.2 that a client can check on its own.
 * Returns a list of problems (empty when acceptable). Agreement with the definition at
 * `adef_url` is checked by the registry (422) or locally by `verifyEntry`.
 */
export function validateNewEntry(entry: unknown): string[] {
  const p: string[] = [];
  if (!isRecord(entry)) return ["entry must be a JSON object"];

  for (const k of Object.keys(entry)) {
    if (!ENTRY_KEYS.has(k) && !k.startsWith("x-")) p.push(`${k} is not a defined entry key (only x-* extensions and _comment are allowed)`);
  }
  for (const f of REGISTRY_ASSIGNED) {
    if (entry[f] !== undefined) p.push(`${f} is assigned by the registry and must not be supplied`);
  }
  if (entry.yanked !== undefined || entry.yank_reason !== undefined) {
    p.push("yanked/yank_reason cannot be set on publication; use yankEntry()");
  }
  if (entry.sc_standard !== undefined && entry.sc_standard !== SC_STANDARD) p.push(`sc_standard must be "${SC_STANDARD}"`);
  if (entry.sc_version !== undefined && !isSemver(entry.sc_version)) p.push("sc_version must be a semantic version");
  if (!isUuid(entry.agent_id)) p.push("agent_id must be a UUID");
  if (!isAgentVersion(entry.agent_version)) p.push("agent_version must be MAJOR.MINOR.PATCH with no leading zeros (e.g. 1.2.0)");

  if (entry.adef_url === undefined && entry.aaif_url === undefined) p.push("adef_url is required");
  if (entry.adef_url !== undefined && !isUri(entry.adef_url)) p.push("adef_url must be an absolute URI");
  if (entry.aaif_url !== undefined && !isUri(entry.aaif_url)) p.push("aaif_url must be an absolute URI");
  if (entry.definition_digest !== undefined && !(typeof entry.definition_digest === "string" && DIGEST_RE.test(entry.definition_digest))) {
    p.push('definition_digest must be "sha256:" + 64 lowercase hex digits');
  }

  const pub = entry.publisher;
  if (!isRecord(pub)) {
    p.push("publisher must be an object");
  } else {
    if (typeof pub.name !== "string" || pub.name.trim() === "") p.push("publisher.name is required");
    if (!isUri(pub.url)) p.push("publisher.url must be an absolute URI");
    if (pub.public_key_url !== undefined && !isUri(pub.public_key_url)) p.push("publisher.public_key_url must be an absolute URI");
    if (pub.contact !== undefined && !isContact(pub.contact)) p.push("publisher.contact must be an email address or URI");
  }

  let signed = false;
  if (entry.signatures !== undefined) {
    if (!Array.isArray(entry.signatures) || !entry.signatures.every((s) => typeof s === "string" && DETACHED_JWS_RE.test(s))) {
      p.push("signatures must be an array of compact detached JWS strings (header..signature)");
    } else if (entry.signatures.length > 0) {
      signed = true;
    }
  }
  if (entry.signature !== undefined && entry.signature !== null) {
    if (typeof entry.signature !== "string" || !DETACHED_JWS_RE.test(entry.signature)) {
      p.push("signature must be a compact detached JWS (header..signature) or null");
    }
    signed = true;
  }
  if (signed && (!isRecord(pub) || pub.public_key_url === undefined)) {
    p.push("publisher.public_key_url is required when the entry is signed");
  }

  if (entry.tags !== undefined && !isStringArray(entry.tags)) p.push("tags must be an array of strings");
  if (entry.required_capabilities !== undefined && !isStringArray(entry.required_capabilities)) {
    p.push("required_capabilities must be an array of strings");
  }
  if (entry.conformance_level !== undefined && !(CONFORMANCE_LEVELS as readonly unknown[]).includes(entry.conformance_level)) {
    p.push(`conformance_level must be one of ${CONFORMANCE_LEVELS.join(", ")}`);
  }
  if (entry.acpm_profile_url !== undefined && entry.acpm_profile_url !== null && !isUri(entry.acpm_profile_url)) {
    p.push("acpm_profile_url must be an absolute URI or null");
  }
  if (entry.outcome_summaries !== undefined) validateOutcomeSummaries(entry.outcome_summaries, p);
  if (entry.license !== undefined && (typeof entry.license !== "string" || entry.license.trim() === "")) {
    p.push("license must be a non-empty SPDX identifier");
  }
  if (entry._comment !== undefined && typeof entry._comment !== "string") p.push("_comment must be a string");
  return p;
}

/** Check that a patch only touches the fields §5.8 allows to change (`null` removes a field). */
export function validatePatch(patch: unknown): string[] {
  const p: string[] = [];
  if (!isRecord(patch)) return ["patch must be a JSON object"];
  if (Object.keys(patch).length === 0) return ["patch is empty"];
  for (const key of Object.keys(patch)) {
    if (!MUTABLE_TOP_LEVEL.has(key)) {
      p.push(`${key} is immutable after publication (only tags, acpm_profile_url, outcome_summaries, publisher.contact may change)`);
    }
  }
  if (patch.tags !== undefined && patch.tags !== null && !isStringArray(patch.tags)) p.push("tags must be an array of strings or null");
  if (patch.acpm_profile_url !== undefined && patch.acpm_profile_url !== null && !isUri(patch.acpm_profile_url)) {
    p.push("acpm_profile_url must be an absolute URI or null");
  }
  if (patch.outcome_summaries !== undefined && patch.outcome_summaries !== null) validateOutcomeSummaries(patch.outcome_summaries, p);
  if (patch.publisher !== undefined) {
    if (!isRecord(patch.publisher)) {
      p.push("publisher must be an object");
    } else {
      for (const key of Object.keys(patch.publisher)) {
        if (key !== "contact") p.push(`publisher.${key} is immutable after publication`);
      }
      const c = patch.publisher.contact;
      if (c !== undefined && c !== null && !isContact(c)) p.push("publisher.contact must be an email address, URI or null");
    }
  }
  return p;
}

// ---------------------------------------------------------------------------
// Client (§5)
// ---------------------------------------------------------------------------

interface InternalRequest {
  query?: URLSearchParams;
  body?: unknown;
  auth?: boolean;
  signal?: AbortSignal;
}

export class AregClient {
  /** Normalised base URL ending in "/v1". */
  readonly baseUrl: string;
  private readonly fetchImpl: FetchLike;
  private readonly token: string | undefined;
  private readonly getAuthHeaders: (() => HeaderMap | Promise<HeaderMap>) | undefined;
  private readonly extraHeaders: HeaderMap;
  private readonly timeoutMs: number;
  private readonly validate: boolean;
  private readonly allowInsecureHttp: boolean;

  constructor(options: AregClientOptions) {
    if (!options || typeof options.baseUrl !== "string") throw new TypeError("AregClient: baseUrl is required");
    let url: URL;
    try {
      url = new URL(options.baseUrl);
    } catch {
      throw new TypeError(`AregClient: invalid baseUrl ${JSON.stringify(options.baseUrl)}`);
    }
    if (url.protocol !== "https:" && !(options.allowInsecureHttp && url.protocol === "http:")) {
      throw new TypeError("AregClient: AREG registries must be reached over HTTPS (§10.11); pass allowInsecureHttp for local testing");
    }
    let base = `${url.origin}${url.pathname}`.replace(/\/+$/, "");
    if (!/\/v1$/.test(base)) base += "/v1";
    this.baseUrl = base;

    if (!options.fetch && typeof globalThis.fetch !== "function") throw new TypeError("AregClient: no fetch implementation available");
    this.fetchImpl = options.fetch ?? ((input, init) => globalThis.fetch(input, init));
    this.token = options.token;
    this.getAuthHeaders = options.getAuthHeaders;
    this.extraHeaders = { ...(options.headers ?? {}) };
    this.timeoutMs = options.timeoutMs ?? 30_000;
    this.validate = options.validate ?? true;
    this.allowInsecureHttp = options.allowInsecureHttp ?? false;
  }

  // ----- Discovery (public, §5.2–§5.6) -----

  /** `GET /v1/registry` — the registry description: conformance level, policies, auth docs (§4.3, §5.2). */
  getRegistryInfo(opts: RequestOptions = {}): Promise<RegistryDescription> {
    return this.request<RegistryDescription>("GET", "/registry", { signal: opts.signal });
  }

  /** `GET /v1/entries` — search the registry (§5.3). */
  async listEntries(params: ListEntriesParams = {}, opts: RequestOptions = {}): Promise<ListEntriesResponse> {
    const res = await this.request<ListEntriesResponse>("GET", "/entries", { query: buildListQuery(params), signal: opts.signal });
    if (!Array.isArray(res.entries)) {
      throw new AregError("AREG list response has no entries array", { status: 0, body: res, method: "GET", url: `${this.baseUrl}/entries` });
    }
    return res;
  }

  /**
   * Iterate over every matching entry, fetching pages on demand.
   * Stops when a page is empty or `total` entries have been seen.
   */
  async *iterateEntries(params: ListEntriesParams = {}, opts: RequestOptions = {}): AsyncGenerator<RegistryEntry> {
    let page = params.page ?? 1;
    let seen = 0;
    for (;;) {
      const res = await this.listEntries({ ...params, page }, opts);
      for (const entry of res.entries) yield entry;
      seen += res.entries.length;
      const perPage = res.per_page || params.per_page || res.entries.length;
      if (res.entries.length === 0 || page * perPage >= res.total || seen >= res.total) return;
      page += 1;
    }
  }

  /** `GET /v1/entries/{registry_id}` (§5.4). */
  getEntry(registryId: string, opts: RequestOptions = {}): Promise<RegistryEntry> {
    return this.request<RegistryEntry>("GET", `/entries/${seg(registryId)}`, { signal: opts.signal });
  }

  /**
   * Resolve an agent identity. Without `version`: `GET /v1/resolve/{agent_id}` returns the
   * latest non-yanked version (§5.5). With `version`: `GET /v1/resolve/{agent_id}/{version}`
   * (§5.6), which throws `AregYankedError` (410) when that version was yanked.
   */
  resolve(agentId: string, version?: string, opts: RequestOptions = {}): Promise<RegistryEntry> {
    const path = version === undefined ? `/resolve/${seg(agentId)}` : `/resolve/${seg(agentId)}/${seg(version)}`;
    return this.request<RegistryEntry>("GET", path, { signal: opts.signal });
  }

  // ----- Publication (authenticated, §5.7–§5.9) -----

  /** `POST /v1/entries` — register a new `(agent_id, agent_version)` identity (§5.7). */
  async publish(entry: NewRegistryEntry, opts: RequestOptions = {}): Promise<PublishResult> {
    const body = { sc_standard: SC_STANDARD, sc_version: SC_VERSION, ...entry };
    if (this.validate) {
      const problems = validateNewEntry(body);
      if (problems.length) throw new AregValidationError(problems);
    }
    return this.request<PublishResult>("POST", "/entries", { body, auth: true, signal: opts.signal });
  }

  /**
   * `PATCH /v1/entries/{registry_id}` — change tags, acpm_profile_url, outcome_summaries or
   * publisher.contact; set a field to `null` to remove it (§5.8).
   */
  async updateEntry(registryId: string, patch: EntryPatch, opts: RequestOptions = {}): Promise<RegistryEntry> {
    if (this.validate) {
      const problems = validatePatch(patch);
      if (problems.length) throw new AregValidationError(problems);
    }
    return this.request<RegistryEntry>("PATCH", `/entries/${seg(registryId)}`, { body: patch, auth: true, signal: opts.signal });
  }

  /**
   * `DELETE /v1/entries/{registry_id}` — yank (soft-delete) an entry (§5.9, §7.2). Permanent:
   * the same version can never be published again; publish a new `agent_version` instead.
   */
  async yankEntry(registryId: string, yankReason: string, opts: RequestOptions = {}): Promise<RegistryEntry> {
    if (typeof yankReason !== "string" || yankReason.trim() === "") throw new AregValidationError(["yank_reason is required"]);
    return this.request<RegistryEntry>("DELETE", `/entries/${seg(registryId)}`, {
      body: { yank_reason: yankReason },
      auth: true,
      signal: opts.signal,
    });
  }

  /** Verify an entry against its definition and publisher keys with this client's fetch settings (§6.4). */
  verify(entry: RegistryEntry, opts: RequestOptions = {}): Promise<VerifyResult> {
    return verifyEntry(entry, { fetch: this.fetchImpl, allowInsecureHttp: this.allowInsecureHttp, timeoutMs: this.timeoutMs, signal: opts.signal });
  }

  // ----- Transport -----

  private async request<T>(method: string, path: string, req: InternalRequest): Promise<T> {
    const qs = req.query && req.query.toString() !== "" ? `?${req.query.toString()}` : "";
    const url = `${this.baseUrl}${path}${qs}`;
    const headers: HeaderMap = { Accept: `${AREG_MEDIA_TYPE}, application/json;q=0.9`, ...this.extraHeaders };
    if (req.body !== undefined) headers["Content-Type"] = AREG_MEDIA_TYPE;
    if (req.auth) Object.assign(headers, await this.authHeaders());

    const res = await this.fetchImpl(url, {
      method,
      headers,
      body: req.body === undefined ? undefined : JSON.stringify(req.body),
      signal: combineSignals(this.timeoutMs, req.signal),
    });

    const text = await res.text();
    let parsed: unknown = undefined;
    if (text !== "") {
      try {
        parsed = JSON.parse(text);
      } catch {
        parsed = text;
      }
    }

    if (!res.ok) {
      const b = isRecord(parsed) ? parsed : undefined;
      const summary = b && typeof b.error === "string" ? `${b.error}${typeof b.detail === "string" ? `: ${b.detail}` : ""}` : res.statusText;
      const msg = `AREG ${method} ${path} failed with HTTP ${res.status}${summary ? ` (${summary})` : ""}`;
      const init = { status: res.status, body: parsed, method, url };
      throw res.status === 410 ? new AregYankedError(msg, init) : new AregError(msg, init);
    }
    if (!isRecord(parsed)) {
      throw new AregError(`AREG ${method} ${path} returned a non-JSON success body`, { status: 0, body: parsed, method, url });
    }
    return parsed as T;
  }

  private async authHeaders(): Promise<HeaderMap> {
    if (this.getAuthHeaders) return await this.getAuthHeaders();
    if (this.token) return { Authorization: `Bearer ${this.token}` };
    throw new AregValidationError(["publication endpoints require authentication (§5.1); pass `token` or `getAuthHeaders` to AregClient"]);
  }
}

function seg(value: string): string {
  if (typeof value !== "string" || value === "") throw new TypeError("path parameter must be a non-empty string");
  return encodeURIComponent(value);
}

/** Build the §5.3 query string. Repeatable parameters are sent as repeated keys (`tag=a&tag=b`). */
export function buildListQuery(params: ListEntriesParams): URLSearchParams {
  const q = new URLSearchParams();
  for (const t of toArray(params.tag)) q.append("tag", t);
  for (const c of toArray(params.capability)) q.append("capability", c);
  if (params.conformance_level !== undefined) q.set("conformance_level", params.conformance_level);
  if (params.publisher_url !== undefined) q.set("publisher_url", params.publisher_url);
  if (params.agent_id !== undefined) q.set("agent_id", params.agent_id);
  if (params.definition_digest !== undefined) q.set("definition_digest", params.definition_digest);
  if (params.signed !== undefined) q.set("signed", String(params.signed));
  if (params.include_yanked !== undefined) q.set("include_yanked", String(params.include_yanked));
  if (params.page !== undefined) {
    if (!Number.isInteger(params.page) || params.page < 1) throw new RangeError("page must be an integer >= 1");
    q.set("page", String(params.page));
  }
  if (params.per_page !== undefined) {
    if (!Number.isInteger(params.per_page) || params.per_page < 1 || params.per_page > MAX_PER_PAGE) {
      throw new RangeError(`per_page must be an integer from 1 to ${MAX_PER_PAGE}`);
    }
    q.set("per_page", String(params.per_page));
  }
  return q;
}

function toArray(v: string | string[] | undefined): string[] {
  return v === undefined ? [] : Array.isArray(v) ? v : [v];
}

function combineSignals(timeoutMs: number, signal?: AbortSignal): AbortSignal {
  const timeout = AbortSignal.timeout(timeoutMs);
  return signal ? AbortSignal.any([timeout, signal]) : timeout;
}

// ---------------------------------------------------------------------------
// Canonical form, signing payload and digest (§6.1, §6.2)
// ---------------------------------------------------------------------------

/**
 * JSON Canonicalization Scheme (RFC 8785). Object keys are sorted by UTF-16 code units,
 * numbers use the ECMAScript shortest round-trip form, and no whitespace is emitted.
 */
export function canonicalize(value: unknown): string {
  if (value === null) return "null";
  switch (typeof value) {
    case "boolean":
      return value ? "true" : "false";
    case "number":
      if (!Number.isFinite(value)) throw new TypeError("RFC 8785 cannot represent NaN or Infinity");
      return JSON.stringify(value);
    case "string":
      return JSON.stringify(value);
    case "object": {
      if (Array.isArray(value)) return `[${value.map((v) => (v === undefined ? "null" : canonicalize(v))).join(",")}]`;
      const obj = value as Record<string, unknown>;
      const keys = Object.keys(obj)
        .filter((k) => obj[k] !== undefined)
        .sort();
      return `{${keys.map((k) => `${JSON.stringify(k)}:${canonicalize(obj[k])}`).join(",")}}`;
    }
    default:
      throw new TypeError(`RFC 8785 cannot represent a value of type ${typeof value}`);
  }
}

/**
 * The signing payload of a definition (§6.1): its RFC 8785 canonical JSON without
 * `signature` and `signatures` at the root and inside `provenance` (an emptied
 * `provenance` is dropped).
 */
export function signingPayload(definition: unknown): string {
  if (!isRecord(definition)) throw new TypeError("definition must be a JSON object");
  const copy: Record<string, unknown> = { ...definition };
  delete copy.signature;
  delete copy.signatures;
  if (isRecord(copy.provenance)) {
    const prov: Record<string, unknown> = { ...copy.provenance };
    delete prov.signature;
    delete prov.signatures;
    if (Object.keys(prov).length === 0) delete copy.provenance;
    else copy.provenance = prov;
  }
  return canonicalize(copy);
}

/** `definition_digest` (§6.2): "sha256:" + lowercase hex SHA-256 of the signing payload. */
export async function definitionDigest(definition: unknown): Promise<string> {
  const hash = new Uint8Array(await crypto.subtle.digest("SHA-256", utf8(signingPayload(definition))));
  return `sha256:${[...hash].map((b) => b.toString(16).padStart(2, "0")).join("")}`;
}

/**
 * Read identity fields from a definition document. The draft names `agent.version` and
 * `agent.required_capabilities` (§4.2.1, §4.2.4) but gives no JSON path for `agent_id`, so
 * `agent.agent_id`, `agent.id` and root `agent_id` are tried in that order. Root `version`
 * is accepted as a fallback for older AAIF documents (-00).
 */
export function definitionIdentity(definition: unknown): {
  agent_id?: string;
  version?: string;
  required_capabilities?: string[];
  license?: string;
} {
  if (!isRecord(definition)) return {};
  const agent = isRecord(definition.agent) ? definition.agent : {};
  const prov = isRecord(definition.provenance) ? definition.provenance : {};
  const str = (...vals: unknown[]) => vals.find((v): v is string => typeof v === "string");
  return {
    agent_id: str(agent.agent_id, agent.id, definition.agent_id),
    version: str(agent.version, definition.version),
    required_capabilities: isStringArray(agent.required_capabilities) ? agent.required_capabilities : undefined,
    license: str(prov.license),
  };
}

/** Options for {@link entryFromDefinition}. */
export interface EntryFromDefinitionOptions {
  adef_url: string;
  publisher: Publisher;
  /** Signatures to include; defaults to `provenance.signatures` of the definition, if any. */
  signatures?: string[];
  tags?: string[];
  conformance_level?: ConformanceLevel;
  acpm_profile_url?: string | null;
  outcome_summaries?: OutcomeSummary[];
}

/**
 * Build a publishable entry from an agent definition: copies `agent_id`, `agent_version`,
 * `required_capabilities` and `license` from the definition and computes `definition_digest`,
 * so the entry matches what the registry checks on publication (§5.7).
 */
export async function entryFromDefinition(definition: unknown, opts: EntryFromDefinitionOptions): Promise<NewRegistryEntry> {
  const id = definitionIdentity(definition);
  if (!id.agent_id || !id.version) throw new AregValidationError(["definition has no agent id or agent.version"]);
  const provSigs = isRecord(definition) && isRecord(definition.provenance) && isStringArray(definition.provenance.signatures)
    ? definition.provenance.signatures
    : undefined;
  const entry: NewRegistryEntry = {
    agent_id: id.agent_id,
    agent_version: id.version,
    publisher: opts.publisher,
    adef_url: opts.adef_url,
    definition_digest: await definitionDigest(definition),
  };
  const sigs = opts.signatures ?? provSigs;
  if (sigs && sigs.length) entry.signatures = sigs;
  if (id.required_capabilities) entry.required_capabilities = id.required_capabilities;
  if (id.license) entry.license = id.license;
  if (opts.tags) entry.tags = opts.tags;
  if (opts.conformance_level) entry.conformance_level = opts.conformance_level;
  if (opts.acpm_profile_url !== undefined) entry.acpm_profile_url = opts.acpm_profile_url;
  if (opts.outcome_summaries) entry.outcome_summaries = opts.outcome_summaries;
  return entry;
}

// ---------------------------------------------------------------------------
// Signatures (§6.3–§6.6)
// ---------------------------------------------------------------------------

type SignParams = AlgorithmIdentifier | EcdsaParams;
type ImportParams = AlgorithmIdentifier | EcKeyImportParams | RsaHashedImportParams;

const ALG: Record<JwsAlgorithm, { importParams: ImportParams; signParams: SignParams; kty: string }> = {
  EdDSA: { importParams: { name: "Ed25519" }, signParams: { name: "Ed25519" }, kty: "OKP" },
  ES256: { importParams: { name: "ECDSA", namedCurve: "P-256" }, signParams: { name: "ECDSA", hash: "SHA-256" }, kty: "EC" },
  RS256: { importParams: { name: "RSASSA-PKCS1-v1_5", hash: "SHA-256" }, signParams: { name: "RSASSA-PKCS1-v1_5" }, kty: "RSA" },
};

function isJwsAlg(v: unknown): v is JwsAlgorithm {
  return v === "EdDSA" || v === "ES256" || v === "RS256";
}

function algForKey(key: CryptoKey): JwsAlgorithm {
  const a = key.algorithm as { name: string; namedCurve?: string; hash?: { name: string } };
  if (a.name === "Ed25519") return "EdDSA";
  if (a.name === "ECDSA" && a.namedCurve === "P-256") return "ES256";
  if (a.name === "RSASSA-PKCS1-v1_5" && a.hash?.name === "SHA-256") return "RS256";
  throw new TypeError("key must be Ed25519 (EdDSA), ECDSA P-256 (ES256) or RSASSA-PKCS1-v1_5 SHA-256 (RS256)");
}

async function jwsSign(payload: string, key: CryptoKey, kid: string | undefined): Promise<string> {
  const alg = algForKey(key);
  const header: Record<string, string> = { alg };
  if (kid !== undefined) header.kid = kid;
  const h = b64url(utf8(JSON.stringify(header)));
  const sig = await crypto.subtle.sign(ALG[alg].signParams, key, utf8(`${h}.${b64url(utf8(payload))}`));
  return `${h}..${b64url(new Uint8Array(sig))}`;
}

/**
 * Sign a definition for the entry's `signatures` array (§6.3): a compact JWS with a detached
 * payload over the signing payload. `kid` is required and must name the key in the publisher's
 * JWK Set. EdDSA (Ed25519) is the recommended algorithm; ES256 and RS256 are also accepted.
 */
export function signDefinition(definition: unknown, privateKey: CryptoKey, opts: { kid: string }): Promise<string> {
  if (!opts || typeof opts.kid !== "string" || opts.kid === "") throw new TypeError("signDefinition: kid is required (§6.3)");
  return jwsSign(signingPayload(definition), privateKey, opts.kid);
}

/** @deprecated Produce a -00 style `signature`: detached JWS over the whole canonical document (§6.6). */
export function signLegacy(definition: unknown, privateKey: CryptoKey, opts: { kid?: string } = {}): Promise<string> {
  return jwsSign(canonicalize(definition), privateKey, opts.kid);
}

/** Decode the protected header of a compact JWS. */
export function decodeJwsHeader(jws: string): Record<string, unknown> {
  const parts = jws.split(".");
  if (parts.length !== 3) throw new TypeError("not a compact JWS");
  const header = JSON.parse(new TextDecoder().decode(b64urlDecode(parts[0])));
  if (!isRecord(header)) throw new TypeError("JWS header is not an object");
  return header;
}

// y-coordinates (mod p) of the eight small-order points of edwards25519: the identity (y=1),
// the order-2 point (y=-1), the order-4 points (y=0) and the order-8 points (y=±Y8).
// Y8 solves d*y^4 + 2*y^2 - 1 = 0 (from x^2 = -y^2 on -x^2 + y^2 = 1 + d*x^2*y^2).
const ED_P = 2n ** 255n - 19n;
const ED_Y8 = 0x5fc536d880238b13933c6d305acdfd5f098eff289f4c345b027b2c28f95e826n;
const SMALL_ORDER_Y = new Set([0n, 1n, ED_P - 1n, ED_Y8, ED_P - ED_Y8]);

/**
 * True when a 32-byte Ed25519 public key encodes a point of small order, in any encoding
 * (either sign bit, canonical or not). §6.3 requires verifiers to reject such keys.
 */
export function isSmallOrderEd25519(publicKey: Uint8Array): boolean {
  if (publicKey.length !== 32) return false;
  let y = 0n;
  for (let i = 31; i >= 0; i--) y = (y << 8n) | BigInt(i === 31 ? publicKey[i] & 0x7f : publicKey[i]);
  return SMALL_ORDER_Y.has(y % ED_P);
}

/** A JWK Set as published at `publisher.public_key_url`. */
export interface JwkSet {
  keys: (JsonWebKey & { kid?: string })[];
}

/** Import one public JWK for `alg`, enforcing the draft's key rules (§6.3). Throws on unusable keys. */
export async function importJwk(jwk: JsonWebKey, alg: JwsAlgorithm): Promise<CryptoKey> {
  if (jwk.kty !== ALG[alg].kty) throw new TypeError(`JWK kty ${jwk.kty} does not fit ${alg}`);
  let clean: JsonWebKey;
  if (alg === "EdDSA") {
    if (jwk.crv !== "Ed25519" || typeof jwk.x !== "string") throw new TypeError("EdDSA keys must be OKP Ed25519");
    if (isSmallOrderEd25519(b64urlDecode(jwk.x))) throw new TypeError("Ed25519 key of small order refused (§6.3)");
    clean = { kty: "OKP", crv: "Ed25519", x: jwk.x };
  } else if (alg === "ES256") {
    if (jwk.crv !== "P-256") throw new TypeError("ES256 keys must use P-256");
    clean = { kty: "EC", crv: "P-256", x: jwk.x, y: jwk.y };
  } else {
    clean = { kty: "RSA", n: jwk.n, e: jwk.e };
  }
  const key = await crypto.subtle.importKey("jwk", clean, ALG[alg].importParams, false, ["verify"]);
  checkRsaSize(key);
  return key;
}

function checkRsaSize(key: CryptoKey): void {
  const a = key.algorithm as { name: string; modulusLength?: number };
  if (a.name === "RSASSA-PKCS1-v1_5" && (a.modulusLength ?? 0) < 2048) throw new TypeError("RSA keys must be at least 2048 bits (§6.3)");
}

/** Parse the document at `publisher.public_key_url`: a JWK Set, or (legacy only) PEM text. */
export function parseKeyDocument(text: string): JwkSet | { pem: string[] } {
  const trimmed = text.trim();
  if (trimmed.startsWith("-----BEGIN")) {
    const pem = [...trimmed.matchAll(/-----BEGIN PUBLIC KEY-----([\s\S]*?)-----END PUBLIC KEY-----/g)].map((m) => m[1].replace(/\s+/g, ""));
    if (!pem.length) throw new TypeError("PEM document has no PUBLIC KEY block");
    return { pem };
  }
  const doc: unknown = JSON.parse(trimmed);
  if (!isRecord(doc) || !Array.isArray(doc.keys)) throw new TypeError("key document must be a JWK Set");
  return doc as unknown as JwkSet;
}

async function importPem(spkiB64: string, alg: JwsAlgorithm): Promise<CryptoKey> {
  const der = b64Decode(spkiB64);
  if (alg === "EdDSA" && der.length >= 32 && isSmallOrderEd25519(der.subarray(der.length - 32))) {
    throw new TypeError("Ed25519 key of small order refused (§6.3)");
  }
  const key = await crypto.subtle.importKey("spki", der, ALG[alg].importParams, false, ["verify"]);
  checkRsaSize(key);
  return key;
}

async function verifyRaw(jws: string, payload: string, key: CryptoKey, alg: JwsAlgorithm): Promise<boolean> {
  const [h, , s] = jws.split(".");
  try {
    return await crypto.subtle.verify(ALG[alg].signParams, key, b64urlDecode(s), utf8(`${h}.${b64url(utf8(payload))}`));
  } catch {
    return false;
  }
}

/** Outcome of checking one signature. "unknown_key": its kid is not in the publisher's key set (neither accepted nor failed, §6.4). */
export type SignatureCheck = "valid" | "invalid" | "unknown_key";

/**
 * Verify one value of `signatures` against a definition (§6.3, §6.4): detached compact JWS,
 * protected header with `alg` (EdDSA, ES256 or RS256) and `kid`, no `crit` or `b64`; the key is
 * the JWK with that `kid` in the publisher's JWK Set.
 */
export async function verifyDefinitionSignature(jws: string, definition: unknown, keySet: JwkSet): Promise<SignatureCheck> {
  if (typeof jws !== "string" || !DETACHED_JWS_RE.test(jws)) return "invalid";
  let header: Record<string, unknown>;
  try {
    header = decodeJwsHeader(jws);
  } catch {
    return "invalid";
  }
  if (!isJwsAlg(header.alg) || typeof header.kid !== "string" || "crit" in header || "b64" in header) return "invalid";
  const jwk = keySet.keys.find((k) => k.kid === header.kid);
  if (!jwk) return "unknown_key";
  let key: CryptoKey;
  try {
    key = await importJwk(jwk, header.alg);
  } catch {
    return "invalid";
  }
  return (await verifyRaw(jws, signingPayload(definition), key, header.alg)) ? "valid" : "invalid";
}

/**
 * @deprecated Verify a -00 style `signature` over the whole canonical document (§6.6).
 * The key may come from a JWK Set (matched by `kid` when the header has one) or PEM.
 */
export async function verifyLegacySignature(jws: string, definition: unknown, keys: JwkSet | { pem: string[] }): Promise<boolean> {
  if (typeof jws !== "string" || !DETACHED_JWS_RE.test(jws)) return false;
  let header: Record<string, unknown>;
  try {
    header = decodeJwsHeader(jws);
  } catch {
    return false;
  }
  const alg = header.alg;
  if (!isJwsAlg(alg) || "crit" in header || "b64" in header) return false;
  const payload = canonicalize(definition);
  const candidates: Promise<CryptoKey>[] =
    "pem" in keys
      ? keys.pem.map((k) => importPem(k, alg))
      : keys.keys.filter((k) => typeof header.kid !== "string" || k.kid === header.kid).map((k) => importJwk(k, alg));
  for (const pending of candidates) {
    try {
      if (await verifyRaw(jws, payload, await pending, alg)) return true;
    } catch {
      // unusable key: try the next one
    }
  }
  return false;
}

// ---------------------------------------------------------------------------
// Consumer-side entry verification (§6.4)
// ---------------------------------------------------------------------------

export interface VerifyOptions {
  fetch?: FetchLike;
  allowInsecureHttp?: boolean;
  timeoutMs?: number;
  signal?: AbortSignal;
}

export interface VerifyResult {
  /**
   * "valid": definition matches and at least one signature verifies.
   * "unsigned": definition matches and the entry carries no signature.
   * "unverified": definition matches but no signature's key is in the publisher's key set.
   * "invalid": something failed — see `problems`.
   */
  status: "valid" | "invalid" | "unsigned" | "unverified";
  problems: string[];
  /** One result per value of `signatures`, in order. */
  signatures: SignatureCheck[];
  /** Result for the deprecated `signature`, when present. */
  legacySignature?: "valid" | "invalid";
  /** Consumers should not deploy yanked entries. */
  yanked: boolean;
  /** The fetched definition document, when it could be retrieved. */
  definition?: unknown;
}

/**
 * Full consumer-side check of an entry: fetch the definition, confirm its agent id, version,
 * required capabilities and digest match the entry, fetch the publisher's keys and verify every
 * signature. Network failures are reported in `problems`, not thrown.
 */
export async function verifyEntry(entry: RegistryEntry, opts: VerifyOptions = {}): Promise<VerifyResult> {
  const fetchImpl: FetchLike = opts.fetch ?? ((i, init) => globalThis.fetch(i, init));
  const problems: string[] = [];
  const result: VerifyResult = { status: "invalid", problems, signatures: [], yanked: entry.yanked === true };

  const get = async (url: string, what: string): Promise<string | undefined> => {
    let parsed: URL;
    try {
      parsed = new URL(url);
    } catch {
      problems.push(`${what} is not a valid URL`);
      return undefined;
    }
    if (parsed.protocol !== "https:" && !(opts.allowInsecureHttp && parsed.protocol === "http:")) {
      problems.push(`${what} must use HTTPS`);
      return undefined;
    }
    try {
      const res = await fetchImpl(url, { signal: combineSignals(opts.timeoutMs ?? 30_000, opts.signal) });
      if (!res.ok) {
        problems.push(`${what} returned HTTP ${res.status}`);
        return undefined;
      }
      return await res.text();
    } catch (e) {
      problems.push(`${what} could not be fetched: ${(e as Error).message}`);
      return undefined;
    }
  };

  const defUrl = entry.adef_url ?? entry.aaif_url;
  let definition: Record<string, unknown> | undefined;
  if (!defUrl) {
    problems.push("entry has no adef_url");
  } else {
    const text = await get(defUrl, entry.adef_url ? "adef_url" : "aaif_url");
    if (text !== undefined) {
      try {
        const doc: unknown = JSON.parse(text);
        if (isRecord(doc)) definition = doc;
        else problems.push("definition is not a JSON object");
      } catch {
        problems.push("definition is not valid JSON");
      }
    }
  }

  if (definition) {
    result.definition = definition;
    const id = definitionIdentity(definition);
    if (id.agent_id !== entry.agent_id) problems.push("definition agent id does not match entry.agent_id");
    if (id.version !== entry.agent_version) problems.push("definition agent.version does not match entry.agent_version");
    if (entry.required_capabilities && id.required_capabilities && !sameSet(entry.required_capabilities, id.required_capabilities)) {
      problems.push("entry.required_capabilities differ from the definition's agent.required_capabilities");
    }
    if (entry.definition_digest !== undefined && entry.definition_digest !== (await definitionDigest(definition))) {
      problems.push("definition_digest does not match the definition");
    }
  }

  const sigs = Array.isArray(entry.signatures) ? entry.signatures : [];
  const legacy = typeof entry.signature === "string" ? entry.signature : undefined;
  if (sigs.length || legacy) {
    const keyUrl = entry.publisher?.public_key_url;
    let keys: JwkSet | { pem: string[] } | undefined;
    if (!keyUrl) {
      problems.push("signed entry has no publisher.public_key_url");
    } else {
      const text = await get(keyUrl, "publisher.public_key_url");
      if (text !== undefined) {
        try {
          keys = parseKeyDocument(text);
        } catch (e) {
          problems.push(`publisher key document unusable: ${(e as Error).message}`);
        }
      }
    }
    if (keys && definition) {
      for (const [i, jws] of sigs.entries()) {
        if ("pem" in keys) {
          result.signatures.push("invalid");
          problems.push(`signatures[${i}]: a PEM key is accepted only for the deprecated signature field`);
          continue;
        }
        const r = await verifyDefinitionSignature(jws, definition, keys);
        result.signatures.push(r);
        if (r === "invalid") problems.push(`signatures[${i}] does not verify`);
      }
      if (legacy) {
        result.legacySignature = (await verifyLegacySignature(legacy, definition, keys)) ? "valid" : "invalid";
        if (result.legacySignature === "invalid") problems.push("signature (deprecated) does not verify");
      }
    }
  }

  if (problems.length) result.status = "invalid";
  else if (result.signatures.includes("valid") || result.legacySignature === "valid") result.status = "valid";
  else if (sigs.length || legacy) result.status = "unverified";
  else result.status = "unsigned";
  return result;
}

function sameSet(a: string[], b: string[]): boolean {
  const sa = new Set(a);
  const sb = new Set(b);
  return sa.size === sb.size && [...sa].every((x) => sb.has(x));
}

// ---------------------------------------------------------------------------
// Encoding helpers (no Buffer, so the library also runs in browsers)
// ---------------------------------------------------------------------------

function utf8(s: string): Uint8Array<ArrayBuffer> {
  return new TextEncoder().encode(s) as Uint8Array<ArrayBuffer>;
}

function b64url(bytes: Uint8Array): string {
  let bin = "";
  for (const b of bytes) bin += String.fromCharCode(b);
  return btoa(bin).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

function b64Decode(s: string): Uint8Array<ArrayBuffer> {
  const bin = atob(s);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}

function b64urlDecode(s: string): Uint8Array<ArrayBuffer> {
  const std = s.replace(/-/g, "+").replace(/_/g, "/");
  return b64Decode(std + "=".repeat((4 - (std.length % 4)) % 4));
}
