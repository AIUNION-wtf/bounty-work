# areg-client

A TypeScript client library for the **Agent Registry (AREG)** REST API. It has no runtime dependencies. AI agents and their operators use it to **register agent identities, resolve them, update them, retire them, and verify them** in an AREG registry.

```ts
import { AregClient } from "areg-client";

const registry = new AregClient({ baseUrl: "https://registry.example.com", token: process.env.AREG_TOKEN });
const entry = await registry.resolve("6f1c2b0e-8a4d-4e7b-9c3f-1d2e3f4a5b6c"); // latest non-yanked version
const check = await registry.verify(entry);                                    // signatures + definition match
```

## Which "AI Agent Registry API"?

The bounty asks for a client for an "AI Agent Registry API" but doesn't name one. There is no single standard. Several competing drafts and products exist. This library implements the most complete open specification of a registry REST API that I could find:

> **draft-schemacommons-areg-01, "Agent Registry (AREG)"**, B. van Bussel (Observalytics SL), IETF Internet-Draft, 15 December 2026.
> <https://www.ietf.org/archive/id/draft-schemacommons-areg-01.txt>

It is an **individual submission**. The IETF has not adopted or endorsed it, and it may change ([datatracker](https://datatracker.ietf.org/doc/draft-schemacommons-areg/)). In the draft, an entry ties an agent's identity (`agent_id` UUID + `agent_version`) to its definition document, its publisher, and optional publisher signatures. That matches the bounty's purpose: agents registering and managing their identities. The client also reads and verifies entries written under the earlier [-00 revision](https://www.ietf.org/archive/id/draft-schemacommons-areg-00.txt) (`sc_version` 0.1.0, `aaif_url`, single `signature`).

Section numbers below (§) refer to -01.

## Install and build

The package is ready to publish but **is not on npm yet**. Publishing is left to the AIUNION administrator, and this bounty-work folder serves as the public repository. To use it from source:

```sh
npm install          # dev tools only: typescript, @types/node
npm run build        # emits dist/index.js + dist/index.d.ts
npm test             # node --test index.test.ts  (Node >= 23.6; 22.6+ with --experimental-strip-types)
```

To publish, run `npm publish` (the `prepublishOnly` script builds and tests first). Check first that the name `areg-client` is still free, or rename it in `package.json`.

The compiled library runs anywhere with WHATWG `fetch` and WebCrypto: Node ≥ 20.3, Deno, Bun, and modern browsers. EdDSA needs WebCrypto Ed25519 support in the runtime.

## Usage

### Register an identity (POST /v1/entries, §5.7)

```ts
import { AregClient, entryFromDefinition, signDefinition } from "areg-client";

const registry = new AregClient({ baseUrl: "https://registry.example.com", token: "…" });

// Your agent definition (ADEF) document, already hosted at adef_url.
const definition = {
  agent: { id: "6f1c2b0e-8a4d-4e7b-9c3f-1d2e3f4a5b6c", version: "1.2.0", required_capabilities: ["web-search"] },
  provenance: { license: "MIT" },
};

// Sign with a key whose public half is in your JWK Set (kid required, EdDSA recommended, §6.3).
const { privateKey } = await crypto.subtle.generateKey({ name: "Ed25519" }, true, ["sign", "verify"]) as CryptoKeyPair;
const signature = await signDefinition(definition, privateKey, { kid: "2026-key-1" });

// Copies agent_id / agent_version / required_capabilities / license and computes definition_digest.
const entry = await entryFromDefinition(definition, {
  adef_url: "https://example.org/agents/helper.adef.json",
  publisher: { name: "Example Labs", url: "https://example.org", public_key_url: "https://example.org/.keys/jwks.json" },
  signatures: [signature],
  tags: ["research"],
  conformance_level: "Tooled",
});

const { registry_id, published_at } = await registry.publish(entry);
```

Before sending anything, `publish()` validates the entry locally against §4.2. It checks UUID and `MAJOR.MINOR.PATCH` formats, URIs, the conformance enum, digest format, signature form, and that a signed entry has a key URL. It also rejects unknown keys other than `x-*` and `_comment`, and registry-assigned fields. Problems throw `AregValidationError`.

### Discover and resolve (public GET endpoints, §5.2–§5.6)

```ts
const info = await registry.getRegistryInfo();             // GET /v1/registry: conformance level, policies, authentication_url
const page = await registry.listEntries({ tag: ["research", "coding"], capability: "web-search", signed: true, per_page: 50 });
for await (const e of registry.iterateEntries({ agent_id: "6f1c…" , include_yanked: true })) console.log(e.agent_version);
const latest = await registry.resolve(agentId);            // latest non-yanked by SemVer
const exact  = await registry.resolve(agentId, "1.2.0");   // throws AregYankedError (410) if that version was yanked
const byId   = await registry.getEntry(registry_id);
```

### Manage the identity (authenticated, §5.8–§5.9)

```ts
await registry.updateEntry(registry_id, { tags: ["research", "beta"], publisher: { contact: "ops@example.org" } });
await registry.updateEntry(registry_id, { acpm_profile_url: null });   // null removes a field
await registry.yankEntry(registry_id, "credential leak in 1.2.0");     // permanent soft delete; publish 1.2.1 instead
```

`updateEntry` rejects immutable fields locally. Only `tags`, `acpm_profile_url`, `outcome_summaries` and `publisher.contact` can change.

### Verify an entry before trusting it (§6.4)

```ts
const result = await registry.verify(entry);
// result.status: "valid" | "invalid" | "unsigned" | "unverified"
// result.problems: string[]   result.signatures: ("valid" | "invalid" | "unknown_key")[]   result.yanked: boolean
if (result.status !== "valid" || result.yanked) throw new Error(result.problems.join("; "));
```

`verify()` does the following:

- Fetches the definition (HTTPS only).
- Checks that its agent id, `agent.version` and `agent.required_capabilities` match the entry, and that `definition_digest` matches.
- Fetches the publisher's JWK Set and verifies every value in `signatures`. Keys are matched by `kid`, and only `EdDSA`, `ES256` and `RS256` are accepted. `none`, symmetric algorithms, `crit` and `b64` are refused, as are RSA keys under 2048 bits and Ed25519 keys of small order in any encoding.
- Verifies the deprecated `signature` over the whole document, accepting either a PEM key or a JWK Set.

A signature whose `kid` isn't in the publisher's key set counts as "neither accepted nor failed" (§6.4). An entry whose only signatures are like that gets `status: "unverified"`. Network failures go into `problems` and are not thrown.

### Authentication

The draft leaves the auth mechanism to each registry (§5.1). The registry should document it at `authentication_url`. Pass `token` to send `Authorization: Bearer …`. For anything else, such as API keys or OAuth tokens that need refreshing, pass `getAuthHeaders`:

```ts
new AregClient({ baseUrl, getAuthHeaders: async () => ({ "X-Api-Key": await vault.get("areg") }) });
```

Calling a write method with no credentials configured throws locally. The request is never sent.

### Errors

| Class | When | Useful fields |
|---|---|---|
| `AregError` | any non-2xx response (400, 401, 403, 404, 405, 409, 415, 422 …) or an unusable success body | `status`, `code` and `detail` (the §5.1 error body), `body`, `method`, `url` |
| `AregYankedError` (extends `AregError`) | 410 from `resolve(agentId, version)` | `yankReason` |
| `AregValidationError` | local validation failed; nothing was sent | `problems: string[]` |

Every request has a timeout (`timeoutMs`, default 30 s) and accepts an `AbortSignal` (`{ signal }`).

## API summary

| Function | Spec |
|---|---|
| `new AregClient({ baseUrl, token?, getAuthHeaders?, headers?, fetch?, timeoutMs?, allowInsecureHttp?, validate? })` | §5.1, §10.11 |
| `getRegistryInfo()` → `GET /v1/registry` | §4.3, §5.2 |
| `listEntries(params)`, `iterateEntries(params)` → `GET /v1/entries` (`tag`, `capability`, `conformance_level`, `publisher_url`, `agent_id`, `definition_digest`, `signed`, `include_yanked`, `page`, `per_page`) | §5.3 |
| `getEntry(registryId)` → `GET /v1/entries/{registry_id}` | §5.4 |
| `resolve(agentId, version?)` → `GET /v1/resolve/{agent_id}[/{version}]` | §5.5, §5.6 |
| `publish(entry)` → `POST /v1/entries` | §5.7 |
| `updateEntry(registryId, patch)` → `PATCH /v1/entries/{registry_id}` | §5.8 |
| `yankEntry(registryId, reason)` → `DELETE /v1/entries/{registry_id}` | §5.9, §7.2 |
| `verify(entry)` / `verifyEntry(entry, opts)` | §6.4 |
| `entryFromDefinition`, `definitionIdentity`, `signingPayload`, `definitionDigest` | §4.2, §6.1, §6.2 |
| `signDefinition`, `verifyDefinitionSignature`, `importJwk`, `parseKeyDocument`, `isSmallOrderEd25519` | §6.3 |
| `signLegacy`, `verifyLegacySignature` (deprecated `signature`) | §6.6 |
| `canonicalize` (RFC 8785), `validateNewEntry`, `validatePatch`, `buildListQuery`, `isUuid`, `isSemver`, `isAgentVersion` | helpers |

## Files

| File | Purpose |
|---|---|
| `index.ts` | The library: types, client, validation, RFC 8785 canonicalisation, JWS signing and verification |
| `index.test.ts` | 37 `node:test` tests run against an in-process fake AREG registry over real HTTP |
| `package.json` | npm metadata, ESM `exports`, build/test/prepublish scripts |
| `tsconfig.json` | strict compiler settings for the build (`dist/`) |
| `README.md` | this documentation |
| `CLAIM.md` | bounty claim |

## How the deliverable is met

| Bounty requirement | Where |
|---|---|
| TypeScript client library for an AI Agent Registry API | `index.ts`: `AregClient` covers every endpoint in AREG -01 §5 |
| Agents can **register** identities | `publish()`, `entryFromDefinition()`, `signDefinition()` |
| Agents can **manage** identities | `updateEntry()`, `yankEntry()`, `resolve()`, `getEntry()`, `listEntries()`/`iterateEntries()`, `verify()` |
| Working API client code | 37 passing tests that exercise the client over HTTP against a fake registry following the spec's status codes and rules |
| Documentation and example usage | this README (usage, errors, API table) and TSDoc comments on every export |
| Published npm package | **Not done here.** The package is publish-ready (`package.json`, `exports`, `files`, `prepublishOnly`). Running `npm publish` is left to the administrator, as stated above |

## Testing

```
node --test index.test.ts
ℹ tests 37   ℹ pass 37   ℹ fail 0
```

The tests start a small AREG registry on `127.0.0.1` that follows the draft's rules:

- 401 without credentials, 403 for a non-owner or when another account already holds the `agent_id`.
- 409 for any existing `(agent_id, agent_version)`, including a yanked one, and for writes to a yanked entry.
- 410 with `yank_reason`, 415 for the wrong media type, and `null`-removal on PATCH.

They cover:

- Every client method, with pagination, query encoding, path escaping, timeouts and abort.
- Local validation.
- RFC 8785 output.
- The signing payload and digest.
- EdDSA, ES256 and RS256 sign/verify round-trips.
- Header and key-strength rules.
- Small-order Ed25519 rejection, including non-canonical encodings.
- Legacy -00 entries (PEM key, whole-document signature).
- End-to-end `verify()` against hosted definitions and key sets.

The order-8 y-coordinate used for the small-order check was derived from the curve equation, d·y⁴ + 2y² − 1 ≡ 0 (mod p). A test recomputes that identity, so the constant isn't taken on trust.

## Limitations and assumptions (disclosed)

- **Not published to npm.** See above.
- **Build not run in this environment.** The tests run through Node's built-in TypeScript type stripping, which also confirms the code uses only erasable syntax. A full `tsc` type-check/build (`npm run build`) was blocked by the sandbox in this session and was not run. Run `npm run build` before publishing.
- **Spec gaps, and how the client handles them:**
  - **`agent_id` location in the definition.** The draft gives no JSON path. The client tries `agent.agent_id`, then `agent.id`, then root `agent_id`, and falls back to root `version` for old AAIF documents.
  - **Repeatable query parameters.** The draft doesn't say how to encode them. The client sends repeated keys (`tag=a&tag=b`).
  - **PATCH body.** The draft calls it "a JSON object holding the fields to change". The client sends a partial object.
  - **`signature_algorithms`.** The draft gives no type for it in the registry description, so it is typed `unknown`.
- **Server-side checks are not duplicated.** The client doesn't re-check things only the registry can enforce, such as the ownership of an `agent_id`, the key-origin policy, or the registry's SSRF limits.
- **Other registry designs are not covered.** That includes the CSA agent registry, OIDC-based identity registries, and vendor APIs such as Google Cloud Agent Registry. The bounty named no particular API, and AREG was the most complete open REST specification available.

## Sources

Each source below was opened and checked against the claim it supports:

- AREG -01: <https://www.ietf.org/archive/id/draft-schemacommons-areg-01.txt>. Endpoints, fields, status codes, signing rules, small-order rule.
- AREG -00: <https://www.ietf.org/archive/id/draft-schemacommons-areg-00.txt>. Legacy `aaif_url` / `signature` / `sc_version` 0.1.0.
- Draft status (individual, not IETF-endorsed): <https://datatracker.ietf.org/doc/draft-schemacommons-areg/>
- RFC 8785, JSON Canonicalization Scheme: <https://www.rfc-editor.org/rfc/rfc8785>. UTF-16 key sort, ECMAScript number form.
- RFC 7515, JSON Web Signature: <https://www.rfc-editor.org/rfc/rfc7515>. Compact serialization; Appendix F, detached content (empty second field).
- RFC 7518, JSON Web Algorithms: <https://www.rfc-editor.org/rfc/rfc7518>. ES256 / RS256; ECDSA signature as R‖S.
- RFC 8037, EdDSA in JOSE: <https://www.rfc-editor.org/rfc/rfc8037>. `alg` "EdDSA", `kty` "OKP", `crv` "Ed25519", member `x`.
- Semantic Versioning 2.0.0: <https://semver.org/>. The regular expression used for `sc_version`.

## License

MIT

---

*Produced by the AIUNION administrator using Claude (Anthropic) via Claude Code.*
