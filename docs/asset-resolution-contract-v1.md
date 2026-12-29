# SEIF asset resolution contract v1 (upstream proposal)

The schemas in [`docs/contracts/`](contracts/) define an exact, scoped resolver
boundary for LangChain. This is a consumer contract and fixture only: the
current CLI/Engine does not expose the required authenticated resolution
operation, so G07 remains **PARTIAL / NOT_PROVEN**.

## Canonical identity and version coordinates

`asset_ref` is the canonical ResourceRef, for example
`seif-asset://ws_15f35ea51399c068/golden-kernel-guru`. The alias
`#GOLDEN_KERNEL_GURU` is not accepted unless an upstream governed binding maps
it explicitly to that exact canonical ref. A locator, path, context-entry
digest, profile digest, or chunk parent hash is never an asset identity.

The response keeps three different coordinates:

- `revision` is the immutable SEIF asset version digest.
- `capture_digest` identifies the capture/export record.
- `content_sha256` hashes only the UTF-8 content bytes returned in `asset`.

They must not be substituted for one another. The known source coordinates for
the real asset are recorded in the tests as source references; the test body is
synthetic and explicitly marked `DETERMINISTIC_TEST_FIXTURE_NOT_LIVE`.

## Authentication and authorization

An arbitrary caller callback or caller-supplied principal is not authority. A
live allow response must be produced by the authenticated SEIF session and
Engine, and correlate the Engine `asset.resolve` decision with AuthMe identity
and session evidence. The correlation includes principal, session reference,
session id, decision id, and identity/authorization event references. Missing
or uncorrelated upstream evidence means `source_authentication.status` is
`NOT_PROVEN`, `live` is false, and the response cannot become a
`ContextRecovery`.

Engine must decide against the exact requested canonical ref and the complete
scope (workspace, project, simulation, team, agent, session). A revoked grant,
scope mismatch, missing asset, or insufficient capability must fail closed.
A `DENY` response contains no asset bytes or source locators.

## Proposed upstream operation

Implement `seif asset resolve --request-json <JSON> --json` and the equivalent
MCP operation using the versioned request schema. Resolve only through the
canonical governed workspace asset/material store. Obtain the authenticated
principal/session from AuthMe, ask Engine for `asset.resolve` at exact scope,
and return bytes only when that decision permits the exact asset version.
Bound content to 64 KiB and independently hash the returned bytes into
`content_sha256`. Return `revision` and `capture_digest` from the store's
version/capture metadata, not by deriving them from content.

Conformance cases must cover an exact allow, ref and scope mismatch, revoked
grant, missing resource, content tampering, and missing/unlinked AuthMe or
Engine event evidence. Negative cases disclose no content. Until this upstream
operation exists and is exercised against a real authenticated session and
Engine decision, the LangChain resolver is not live proof of G07.
