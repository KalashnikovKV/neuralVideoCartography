# Versioning

## The contract version

The version of the HTTP contract is `info.version` of
[openapi.json](../reference/openapi.json): `1.4.1`. It is the constant `API_VERSION` in
`src/nvc/service/api/openapi.py`. It follows Semantic Versioning and is separate from the version
of the Python package.

The version is not in the URL. Paths start with `/api/`. The contract is the only one alive; two
first-party clients (`nvc-capture`, `nvc-walk`) are updated with the service.

| Part | Raised when |
| ---- | ----------- |
| MAJOR | A change that can break a client that follows the contract (below) |
| MINOR | An addition that cannot break one: a new operation, a new optional field, a new optional parameter, a new status value that clients are told to ignore, a new documented error |
| PATCH | A correction of the document or a fix that keeps the contract: a description, an example, a wording of an error text |

Every change is written in [../CHANGELOG.md](../CHANGELOG.md).

## What is a breaking change

| Breaking (MAJOR) | Not breaking (MINOR or PATCH) |
| ---------------- | ----------------------------- |
| Removing or renaming a path, a method, a field or an `operationId` | Adding an operation |
| Making an optional field or parameter required | Adding an optional field to an answer, or an optional parameter to a request |
| Changing the type or the meaning of a field | Adding a value to a response enum that is documented as open |
| Removing a value from a request enum | Changing the text of an error `detail` (clients show it, they do not parse it) |
| Changing a status code of a documented answer (for example `200` to `201`) | Adding a new error status for a new case |
| Changing a credential, cookie name or its scheme | Changing a rate limit within the same buckets |
| Tightening a limit so that a documented request is refused (400 MB to 100 MB) | Raising a limit |

A cookie rename is MAJOR when a client that holds the old cookie stops working. Version 1.4.0
renamed the cookies only over HTTPS (`__Host-nvc_session`, `__Host-nvc_pairing`) and kept
accepting the old `nvc_session` for sessions opened before the change, so no client broke: it was
a MINOR change.

Clients must ignore fields they do not know. The status of a job is documented as four values;
a fifth would be a MAJOR change.

The wording of `detail` is not part of the contract, but texts that the code treats specially
should not change in a PATCH: the phone treats a `401` with a JSON `detail` as "unknown device
key".

## How a change is made

1. Edit the code: route, model, error constant, `api/openapi.py` (version, description, tags).
2. Raise `API_VERSION` as the table above says.
3. Regenerate the reference:

   ```bash
   nvc-service api-docs
   ```

   This rewrites `docs/api/reference/openapi.json` and `docs/api/reference/endpoints.md`.
4. Add an entry to [../CHANGELOG.md](../CHANGELOG.md).
5. Update the guides and concepts that the change touches.
6. Commit the code and the regenerated files together.

Two checks keep this honest:

- The pytest job runs `tests/contract/test_api_docs.py`, which fails while the committed reference
  differs from what the code generates ("the API changed: run `nvc-service api-docs` and commit
  docs/api/reference").
- The CI job "API document" lints `openapi.json` with Redocly CLI 2.73.0 using `redocly.yaml`.

The browser client follows the contract with generated types. In `nvc-walk`:

```bash
npm run api:spec && npm run api:types
```

`api:spec` runs `nvc-service openapi > openapi/nvc-service.json`; `api:types` runs
`openapi-typescript` to write `src/data/types/schema.d.ts`. A removed or renamed field then stops
the TypeScript build. The phone app (`nvc-capture`) keeps its own hand-written types in
`src/data/types`; check them by hand after a MAJOR or MINOR change.

## Deprecation policy

Used if a breaking change is ever needed. None is deprecated today.

1. Announce in the CHANGELOG (`Deprecated`) and mark the operation `deprecated: true` in the
   document, with the replacement in its description.
2. Keep the old behaviour for at least 90 days, and until the phone app version that needs it is
   out of use (the app is installed from a development profile today; with a store release, the
   time for users to update).
3. For a MAJOR change, serve the new contract under `/api/v2/` next to `/api/` (v1) so old
   clients keep working; give `info.version` `2.0.0` to the new document and keep the old one in
   `docs/api/reference/` until it is removed.
4. Remove the old path in a release that the CHANGELOG lists under `Removed`.

A change that only the service team's clients feel (the first-party clients are released with
the service) can be made in one release without the 90 days, but still raises MAJOR and is
written in the CHANGELOG.
