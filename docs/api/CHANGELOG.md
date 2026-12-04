# Changelog

The release notes of the HTTP contract of the NVC Maps job service. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/); the version is the `info.version` of
[reference/openapi.json](reference/openapi.json) and follows
[Semantic Versioning](https://semver.org/) as [concepts/versioning.md](concepts/versioning.md)
describes. How a change is made is in the same page.

## [1.4.1] - 2026-12-04

### Fixed

- `POST /api/jobs`: a declared body over the size limit (`413`) and the answer `503` while 8
  captures are being received no longer use up one of the phone's 20 uploads an hour.
- `POST /api/jobs`: sending the same capture again while three builds are in progress returns
  its job (`200`), as for any other repeat, instead of `429`.
- `POST /api/jobs`: `terms` takes only the digits 0–9 (`^[0-9]{4}-[0-9]{2}-[0-9]{2}$`); other
  Unicode digits answered `500`, they now answer `422`.
- `POST /api/jobs`: a zip whose file names Python cannot read, or which needs a zip version it
  does not support, answers `400` "This file is not a zip archive." instead of `500`; a zip with a
  file outside it (`../`, an absolute path) answers `400` at once instead of failing in the build.
- `POST /api/samples/{sample_id}/build`: a sample whose build the service failed is built again,
  as `POST /api/jobs` does for a capture.
- The refusals of the request guard (`401`, `403`, `413`, `429`, `503`) carry the same security
  headers as every other answer.

## [1.4.0] - 2026-12-03

### Added

- `POST /api/jobs` may answer `503` with "The service is busy receiving other captures. Try again
  in a minute." when 8 captures are being received at once: each takes up to 400 MB of disk
  until the route has it.

### Changed

- `POST /api/jobs` checks the device key or session, the permission to upload and the uploads
  rate limit before it reads the body. The answers (`401`, `403`, `429`) and their texts are the
  same; a refused upload is no longer received first.
- Over HTTPS the cookies are named `__Host-nvc_session` and `__Host-nvc_pairing` (Secure,
  `Path=/`, no `Domain`), so another site under `cloudapp.azure.com` cannot set them. A browser
  signed in before the change keeps its `nvc_session` cookie until that session expires. Over
  plain HTTP (the local stack) the names stay `nvc_session` and `nvc_pairing`.

### Fixed

- A capture whose `metadata.json` cannot be read (an unknown compression method, an encrypted
  entry, a broken deflate stream, JSON nested too deep) is taken with its values unknown, as a
  capture without the file, instead of answering `500`.
- A zip whose central directory is too large is refused even when a second end record or a
  ZIP64 record would have shown the check other numbers than the ones zipfile then uses.

## [1.3.0] - 2026-11-26

### Added

- `POST /api/jobs` takes the optional form field `terms`: the version (date, `YYYY-MM-DD`) of the
  capture terms the user accepted (own place or the owner's permission, no people, documents or
  screens in the frame). The phone app asks for them on first launch, the web dialog with its
  consent checkbox; the service keeps the version with the capture (migration 0007) as the
  record of that consent. Another format answers `422`. A request without the field works as
  before.

## [1.2.1] - 2026-11-25

### Changed

- `422` has examples, as every other error status: the real answers of FastAPI for a body that
  is not JSON or has a field of the wrong type, a missing field, a number that is not one, a file
  sent as text and an unknown `status` filter. A test sends each example's request and compares
  the answer.
- `422` is no longer documented for `start_pairing`, `open_test_link`, `get_job`, `delete_job` and
  `job_file`: their parameters are free text, so no request fails validation. No answer of the
  service changed.

## [1.2.0] - 2026-11-25

### Added

- `DELETE /api/jobs/{job_id}`: the phone app deletes one of its maps from the service: the job,
  its capture and every package file, the same as an erasure request by e-mail but without one.
  Device key only (`403` to a browser session); `204` when deleted, `404` for a job of another
  owner, one that does not exist or one already deleted, `409` while the map is being built,
  `429` over 60 deletions an hour per phone. The database function `delete_phone_job` checks the
  owner (migration 0006).

## [1.1.0] - 2026-11-24

### Added

- `GET /api/health` (tag `Service`, schema `Health`) and `GET /t/{token}` (the reviewer link: a
  303 redirect with the session cookie, or to `/login?link=expired`; 429 over the rate limit) are
  described in the document. Both existed before and answer exactly as before; they were left out
  of the document because they are not JSON calls of the clients.

## [1.0.0] - 2026-11-19

The first documented contract. No operation or field changed; the phone-only operations answer
`401`/`403` instead of `422` to a malformed body from a browser (see Changed).

### Added

- OpenAPI 3.1 document generated from the code, with `info.version` `1.0.0`, an overview, two
  servers (the Azure server for reviews and the local stack) and five tags: `Devices`, `Sign-in`,
  `Computers`, `Jobs`, `Samples`.
- Three security schemes: `deviceKey` (HTTP bearer), `browserSession` (cookie `nvc_session`),
  `pairingCookie` (cookie `nvc_pairing`). Every operation names who may call it; the three open
  operations declare `security: []`.
- `operationId` equal to the route function name (`list_jobs`, `create_job`, ...).
- Examples for every error status (except `422`) of every operation, quoted from the constants the service
  sends, and examples in the data models.
- Descriptions of fields, parameters and operations; the status filter of `GET /api/jobs` and the
  file names of `GET /api/jobs/{job_id}/files/{name}` are described.
- Generated reference: [reference/endpoints.md](reference/endpoints.md) with
  `nvc-service api-docs`; a pytest drift test; the CI job "API document" with Redocly CLI 2.73.0.
- Guides, concepts, architecture, runnable examples:
  [README.md](README.md).

### Changed

- The phone-only operations (`inspect_pairing`, `approve_pairing`, `list_computers`,
  `disconnect_computer`) check the device key before they read the body: a missing credential is
  `401` and a browser session `403`.

### Not in the contract

- `GET /t/{token}` (the reviewer link, a redirect), `GET /api/health`, `GET /metrics` and the
  files of the web client are not part of the OpenAPI document.

## Earlier history

Before 1.0.0 the contract was not versioned; the entries below are summarised from the history of
`src/nvc/service/api` and `src/nvc/service/schemas.py` (`git log`). Versions 0.x are labels given
afterwards.

## [0.4.1] - 2026-11-19

### Changed

- Opening the reviewer link in a browser that is already signed in keeps its session: a link on
  another site cannot sign it out of the phone's maps, and a reviewer who opens the link again
  keeps the workspace and its builds.

- The daily purge also deletes expired sessions, spent or expired one-time links, and
  long-expired pairings instead of keeping them.

## [0.4.0] - 2026-11-18

### Changed

- The service is layered (routes, domain, repositories); the OpenAPI document was byte-identical
  to the one before.
- Unexpected errors answer a JSON `500` with `{"detail": ...}`; every answer carries
  `X-Request-ID`.
- Builds go through a RabbitMQ queue: a job published after commit, redelivered once when a
  worker dies.
- Device key lookups and `GET /api/jobs` are cached in Redis; rate limits are shared by all API
  processes.

### Added

- Prometheus metrics at `/metrics` (inside the compose network).

## [0.3.1] - 2026-11-18

### Changed

- Every write but the capture upload is limited to 64 KB before it is parsed (`413`); an upload
  without a device key or a session is refused before it is read (`401`); a streamed body that
  grows too large gets `413`.
- The cap of three active builds holds for requests that arrive together.
- Only phone sessions upload captures.
- Rate limits forget idle keys and count an IPv6 client per `/64`.

## [0.3.0] - 2026-11-16

### Added

- QR sign-in: `POST /api/pairings`, `POST /api/pairings/claim`, `POST /api/pairings/inspect`,
  `POST /api/pairings/approve`, with the 8 character code.
- `GET /api/computers`, `DELETE /api/computers/{computer_id}` and sign-out of a browser.
- The reviewer link `GET /t/{token}`: a guest workspace with sample captures;
  `GET /api/samples`, `POST /api/samples/{sample_id}/build`.

### Changed

- Messages and rejection texts are in English.
- Reviewers cannot upload their own files.

### Removed

- E-mail links.

## [0.2.0] - 2026-11-12

### Added

- `frame.jpg` and `frame.json` package files: a photo of the place and its camera.
- Sending the same capture after a service error queues it again.

### Changed

- The service keeps its data in PostgreSQL (migrations, roles, status view); job answers read a
  status view. Response models in `schemas.py` were extended.

## [0.1.0] - 2026-11-03

### Added

- The first job service: a FastAPI API with device keys, one-time browser links, a test link for
  the reference jobs, upload of a capture bundle, job status, package files, rate limits and a
  size limit, with a build worker and a Docker image.
