# Criterion: API Documentation

The documentation of the HTTP API of the NVC Maps job service. This page is the criterion
document and the entry point: the table of contents below lists every file of the set.

## Contents

| Part | File | What it answers |
| ---- | ---- | --------------- |
| Reference | [reference/openapi.json](reference/openapi.json) | The contract: OpenAPI 3.1, generated from the code |
| Reference | [reference/endpoints.md](reference/endpoints.md) | Every endpoint, parameter, status, example and data model, as a readable page |
| Architecture | [architecture.md](architecture.md) | How the API fits the system: context, components, request lifecycle, sequences, job states |
| Guide | [guides/getting-started.md](guides/getting-started.md) | Run the stack, get a credential, make the first calls |
| Guide | [guides/phone-integration.md](guides/phone-integration.md) | Tutorial for a phone-like client: register, upload, poll, download, approve a browser |
| Guide | [guides/browser-sign-in.md](guides/browser-sign-in.md) | Tutorial for a browser client: QR sign-in, team links, the reviewer link |
| Concept | [concepts/authentication.md](concepts/authentication.md) | Three access schemes, lifetimes, storage, token handling |
| Concept | [concepts/errors.md](concepts/errors.md) | Error structure, taxonomy, recovery steps |
| Concept | [concepts/rate-limits.md](concepts/rate-limits.md) | Buckets, quota of maps in progress, size limits, backoff |
| Concept | [concepts/idempotency.md](concepts/idempotency.md) | Which calls are safe to repeat |
| Concept | [concepts/lists-and-polling.md](concepts/lists-and-polling.md) | Lists without pagination, polling, server cache, retention |
| Concept | [concepts/versioning.md](concepts/versioning.md) | Contract version, breaking changes, how a change is made |
| Release notes | [CHANGELOG.md](CHANGELOG.md) | What changed in the contract, by version |
| Examples | [examples/README.md](examples/README.md) | Runnable scripts and real answers captured from the service |

Related: the back-end criterion [../backend.md](../backend.md), the system design in
[architecture.md](architecture.md) and the pipeline sections of the [README](../../README.md#pipeline).

## Architecture Decision Record

### Status

**Status:** Accepted

**Date:** 2026-11-19

### Context

The service has two kinds of client that other people write or maintain: a phone app
(`nvc-capture`) and a browser client (`nvc-walk`). Reviewers and the team also call it by hand.
There are no accounts: a phone is the only identity, a computer signs in by a QR code that the
phone approves, a reviewer by a link. A developer who meets this model for the first time
cannot guess it from the routes, and the errors are texts for end users, not codes.

So the documentation has to:

- state the contract in a form that a tool can read, because the browser client generates its
  TypeScript types from it;
- stay true while the code changes, without a person remembering to edit a file;
- explain what a list of endpoints cannot: who may call what, how a credential is made and how
  long it lives, which calls are safe to repeat, what to do after each error;
- be usable offline and in a repository review, without a hosted site.

### Decision

The contract is generated, the explanation is written by hand and kept next to it.

- **Generated:** FastAPI builds an OpenAPI 3.1 document from the routes and the pydantic models
  (descriptions, examples, security schemes, tags, error examples). `nvc-service api-docs` writes
  it to `reference/openapi.json` and a readable `reference/endpoints.md`. A pytest drift test
  fails when the committed files differ from what the code generates; CI lints the document with
  Redocly CLI.
- **Written:** `guides/` (tutorials), `concepts/` (the advanced topics), `architecture.md`,
  `CHANGELOG.md`. They link to the reference and never repeat it.
- **Runnable:** `examples/` holds scripts and real answers captured from the running service.
- **Read as:** Markdown in the repository, plus Swagger UI at `/api/docs` when the service runs
  with `NVC_API_DOCS=1`.

### Alternatives Considered

| Alternative | Pros | Cons | Why Not Chosen |
| ----------- | ---- | ---- | -------------- |
| Hand-written OpenAPI YAML first | Full control of wording; design before code | A second copy of the truth: drifts from the routes; the code would need a test per field | The code is the truth: the reference is generated and a test keeps it equal |
| GraphQL | One endpoint, typed schema, client picks fields | File upload and binary downloads are awkward; caching of polled lists is harder; no gain for 19 operations | The API is a few resource calls with file transfer; REST and OpenAPI fit |
| Postman collection only | Easy to try calls | A tool-specific file, not a standard contract; no types for the browser client; hard to review in a diff | OpenAPI is the standard and Postman can import it |
| Docusaurus or GitBook site | Search, navigation, versions | A site to build and host; a second toolchain for a small API; content still has to be written | Markdown in the repository is readable on GitHub; a site can be built from it later |
| Redoc static site | Clean three-pane reference | Needs a build and hosting; adds nothing that Swagger UI and `endpoints.md` do not give | Not needed for a repository review |

### Consequences

**Positive:**

- The reference cannot drift: a changed route fails the pytest job until `nvc-service api-docs`
  is run and the result committed.
- The browser client regenerates its types from the same file (`npm run api:spec && npm run api:types`).
- Examples in the models are validated against the models by a test.
- The error texts in the documentation are the texts the service sends: they are constants in
  the code and are written into the document from there.

**Negative:**

- The wording of descriptions lives in Python source; a writer has to edit code strings.
- The guides and concepts are written by hand and can drift. Nothing tests them except review.
- There is no hosted site and no mock server.

**Neutral:**

- The contract version (`info.version`) is separate from the package version.

## Implementation Details

### Project Structure

```text
docs/api/
├── README.md               this file: the criterion document and the table of contents
├── architecture.md         system context, components, lifecycle, sequences, job states
├── CHANGELOG.md            release notes of the contract (Keep a Changelog)
├── reference/              GENERATED by `nvc-service api-docs`; never edited by hand
│   ├── openapi.json        OpenAPI 3.1 contract (version, servers, security schemes, schemas)
│   └── endpoints.md        the same content as a readable page, with anchors per endpoint
├── guides/                 step-by-step tutorials
│   ├── getting-started.md  run the stack, first calls
│   ├── phone-integration.md
│   └── browser-sign-in.md
├── concepts/               advanced topics, one per file
│   ├── authentication.md   errors.md   rate-limits.md   idempotency.md
│   └── lists-and-polling.md   versioning.md
└── examples/               runnable scripts and captured answers
    ├── README.md           how to run them
    ├── phone-flow.sh       register, upload a capture, poll, download
    ├── reviewer-flow.sh    reviewer link, samples, build, poll, download
    └── responses/          real JSON answers captured from the running service
```

The code that produces the reference:

```text
src/nvc/service/
├── api/openapi.py          version, title, overview, tags, servers, operationId rule
├── api/context.py          security schemes, error examples, rate limit buckets
├── api/routes/*.py         summaries, descriptions, status codes per operation
├── schemas.py              response models with descriptions and examples
├── apidoc.py               document() and page(): writes openapi.json and endpoints.md
└── cli.py                  `nvc-service api-docs`, `nvc-service openapi`
tests/contract/test_api_docs.py drift test, access table test, example validation
redocly.yaml                lint rules (Redocly recommended set)
.github/workflows/ci.yml    job "API document": Redocly CLI 2.73.0 lint
```

### Documentation strategy

**Tools**

| Tool | Role |
| ---- | ---- |
| FastAPI | Generates OpenAPI 3.1 from routes and models (`app.openapi()`) |
| pydantic models | Field descriptions and `examples` in `schemas.py` |
| `nvc-service api-docs` | Writes `reference/openapi.json` and `reference/endpoints.md` from the code, without a database, broker or cache |
| Redocly CLI 2.73.0 | Lints the document in CI with the recommended rule set (`redocly.yaml`) |
| pytest drift test | `tests/contract/test_api_docs.py`: committed files equal generated ones; every operation names its access; every error response, `422` included, has an example, and each `422` example is the real answer (`tests/integration/test_api_examples.py`); model examples validate |
| Swagger UI | `/api/docs`, served only when `NVC_API_DOCS=1` |
| Mermaid | Diagrams in Markdown, rendered by GitHub |

**Standards**

- OpenAPI 3.1.0 for the contract; JSON Schema 2020-12 for models (as OpenAPI 3.1 defines).
- HTTP status codes as RFC 9110 defines them; each one is mapped from a domain error in one
  table (`api/errors.py`, see [concepts/errors.md](concepts/errors.md)).
- JSON for every request and answer, except the capture upload (`multipart/form-data`) and the
  package files (binary).
- Keep a Changelog and Semantic Versioning for the release notes.

**Naming conventions**

| Thing | Rule | Example |
| ----- | ---- | ------- |
| `operationId` | snake_case, equal to the route function name (`generate_unique_id_function`) | `list_jobs`, not `list_jobs_api_jobs_get` |
| Fields | snake_case | `created_at`, `can_upload` |
| Paths | `/api/` + plural nouns for collections; the id follows the noun | `/api/jobs/{job_id}`, `/api/computers/{computer_id}` |
| Actions that are not CRUD | a verb as the last segment of a POST | `/api/pairings/claim`, `/api/samples/{sample_id}/build` |
| Tags | one per resource group, title case | `Devices`, `Sign-in`, `Computers`, `Jobs`, `Samples` |
| Schemas | PascalCase | `Job`, `PairingStatus`, `BundleRejected` |
| Examples | named by the situation | `missing_parts`, `not_a_zip`, `rate_limit`, `busy` |

**Versioning approach:** `info.version` of the document (now `1.4.1`) follows Semantic
Versioning and is not part of the URL. See [concepts/versioning.md](concepts/versioning.md).

**Formatting rules**

- Plain, short sentences; tables for lists of facts; no marketing words.
- Error texts are quoted exactly as the service sends them.
- Commands are copyable: `curl` with `$BASE` and `$KEY` variables, no real secrets.
- Relative links between files; endpoint links point at the anchors of
  [reference/endpoints.md](reference/endpoints.md) (`#post-apijobs`).
- Guides and concepts do not repeat the reference; they link to it.
- Diagrams are Mermaid code blocks.

### Key Implementation Decisions

| Decision | Rationale |
| -------- | --------- |
| The reference is generated from the code, not written | One source of truth; a drift test and CI keep it current |
| Error and access descriptions are code constants used by both the route and the document | The text in the document is the text the service sends |
| `operationId` equals the route function name | Stable, readable names for generated clients; `nvc-walk` generates its types from them |
| Every operation declares its access (`security`), including `[]` for open ones | A reader sees who may call it; a test fixes the table |
| Phone-only operations check the device key before they read the body | A browser session gets 403 and a missing key 401, not a validation error |
| Swagger UI is served only when `NVC_API_DOCS=1`; `compose.yaml` sets it | Client developers and reviewers can try calls on the local stack and the server; the code default stays off |
| Examples are real answers of a sample build | They match the actual shapes; `examples/responses/` holds answers captured from the running service |
| No pagination, documented as a decision | Lists are per owner and kept 90 days; see [concepts/lists-and-polling.md](concepts/lists-and-polling.md) |
| Version in `info.version`, not in the URL | One live contract and two first-party clients; a `/api/v2` is only for a break |

### Diagrams

All in [architecture.md](architecture.md): system context, component diagram, request lifecycle
through the middleware, sequence diagrams (capture upload and build, QR sign-in, reviewer link),
job state diagram, dependency map. The sign-in flows are told step by step in
[guides/browser-sign-in.md](guides/browser-sign-in.md).

## Requirements Checklist

### Minimum

| # | Requirement | Status | Evidence / Notes |
| - | ----------- | ------ | ---------------- |
| 1 | Structured API documentation set: endpoints, parameters, request and response formats, authentication, errors | ✅ | [reference/endpoints.md](reference/endpoints.md); [concepts/authentication.md](concepts/authentication.md); [concepts/errors.md](concepts/errors.md) |
| 2 | Complete specification in an industry standard, validated with a tool, version-controlled file | ✅ | [reference/openapi.json](reference/openapi.json) (OpenAPI 3.1.0); `redocly.yaml`; CI job "API document" (Redocly CLI 2.73.0) in `.github/workflows/ci.yml` |
| 3 | Each endpoint has sample requests, sample responses, status codes, error messages, data model descriptions | ✅ | Per operation in [reference/endpoints.md](reference/endpoints.md): request bodies, a response example per status, error texts, [data models](reference/endpoints.md#data-models). Multipart upload and package downloads have no JSON request example; the guides show them with `curl` |
| 4 | Examples cover typical and edge cases | ✅ | Typical: 200/201/204 answers. Edge: rejected bundle (`missing_parts`, `not_a_zip`), `busy`, `rate_limit`, spent link, wrong code, phone-only 403. Runnable: [examples/](examples/README.md) |
| 5 | A "Getting Started" guide | ✅ | [guides/getting-started.md](guides/getting-started.md) |
| 6 | At least one step-by-step integration tutorial with authentication and a practical workflow | ✅ | [guides/phone-integration.md](guides/phone-integration.md), [guides/browser-sign-in.md](guides/browser-sign-in.md) |
| 7 | High-level architecture overview: system context, request flow, modules | ✅ | [architecture.md](architecture.md) |
| 8 | Published or prepared in a developer-accessible format | ✅ | Markdown repository; Swagger UI at `/api/docs`, served by the compose stack and the Azure server |
| 9 | Documentation strategy in the report: tools, standards, naming, versioning, formatting, known gaps | ✅ | This file: Documentation strategy, Known Limitations |
| 10 | Consistent formatting and naming; clear folder structure | ✅ | `reference/ guides/ concepts/ examples/`; naming table above |

### Maximum

| # | Requirement | Status | Evidence / Notes |
| - | ----------- | ------ | ---------------- |
| 1 | Comprehensive system: reference, conceptual guides, best practices, tutorials, onboarding, release notes, versioning | ⚠️ | All present: [concepts/](concepts/authentication.md), [guides/](guides/getting-started.md), [CHANGELOG.md](CHANGELOG.md), [concepts/versioning.md](concepts/versioning.md). Best practices are advice inside the concept pages; there is no separate page |
| 2 | Complex request flows | ✅ | [architecture.md](architecture.md) sequences; [guides/browser-sign-in.md](guides/browser-sign-in.md) |
| 3 | Pagination strategies | ⚠️ | The API has no pagination. [concepts/lists-and-polling.md](concepts/lists-and-polling.md) says why and what replaces it (status filter, server cache) |
| 4 | Rate limits | ✅ | [concepts/rate-limits.md](concepts/rate-limits.md) |
| 5 | Authentication and authorization deep dive | ✅ | [concepts/authentication.md](concepts/authentication.md) |
| 6 | Error taxonomy | ✅ | [concepts/errors.md](concepts/errors.md) |
| 7 | Idempotency | ✅ | [concepts/idempotency.md](concepts/idempotency.md). The API has no `Idempotency-Key` header; repeats are safe by design of each operation |
| 8 | Versioning strategy | ✅ | [concepts/versioning.md](concepts/versioning.md) |
| 9 | Sequence diagrams, component diagrams, dependency maps, request-response lifecycles | ✅ | [architecture.md](architecture.md) |
| 10 | Cross-service contract explanations (multi-service API) | ✅ | The API and the worker share a contract through the `jobs` table and the `builds` queue (a message carries only a job id): [architecture.md](architecture.md) |
| 11 | API linting or schema validation | ✅ | Redocly CLI in CI; `tests/contract/test_api_docs.py` (drift, access table, example validation) |
| 12 | Contract testing (for example Pact) | ❌ | No consumer-driven contracts. The nearest thing is the drift test and the generated TypeScript types in `nvc-walk` that fail to compile when the contract changes |
| 13 | Auto-generated examples | ⚠️ | Error examples are generated from the code constants; model examples are written by hand and validated by a test; `examples/responses/` holds answers captured from the running service |
| 14 | API mock server | ❌ | None. The real stack runs locally with one command |
| 15 | Developer sandbox environment | ⚠️ | The local stack (`docker compose up --build`) and, on demand, the Azure server with the reviewer link. No always-on public sandbox |

## Known Limitations

| Limitation | Impact | Potential Solution |
| ---------- | ------ | ------------------ |
| No contract tests (Pact) | A client change that the spec allows but the server rejects is found only by hand or by the typed client | Add provider verification of the TypeScript client's expectations |
| No mock server | A client developer needs the running stack | Run Prism on `reference/openapi.json` |
| No hosted docs site | Reading needs the repository; Swagger UI needs a running service | Build a Redoc or Docusaurus site from this folder in CI |
| Documentation is in English only | The user-facing error texts are English too | Translate guides when a second market exists |
| Version is not in the URL | A breaking change would need a new prefix, `/api/v2`, side by side | See [concepts/versioning.md](concepts/versioning.md) |
| Hand-written pages are not tested | They can drift from the code | Link checker and a test that runs the example scripts |
| Errors have no machine-readable code | A client can only branch on the status and, for some, the text | Add a `code` field in a MINOR release |
| `429` answers have no `Retry-After` header | A client must guess its backoff | Send the header; see [concepts/rate-limits.md](concepts/rate-limits.md) |
| Middleware answers (`403` "A request from another site was rejected." on every write, `413` "The request is too large." on JSON writes) are not in `openapi.json` per operation | Documented only in [concepts/errors.md](concepts/errors.md) | Describe them as shared responses |

## References

- [reference/endpoints.md](reference/endpoints.md), [reference/openapi.json](reference/openapi.json)
- [OpenAPI Specification 3.1.0](https://spec.openapis.org/oas/v3.1.0)
- [RFC 9110: HTTP Semantics](https://www.rfc-editor.org/rfc/rfc9110)
- [Redocly CLI](https://redocly.com/docs/cli/), [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), [Semantic Versioning](https://semver.org/)
- Code: `src/nvc/service/apidoc.py`, `src/nvc/service/api/openapi.py`, `tests/contract/test_api_docs.py`, `redocly.yaml`
- [../backend.md](../backend.md), [the README's pipeline sections](../../README.md#pipeline)
