# Errors

Every error is JSON. The text is written for the end user: it says what happened and what to do,
in English. Quote it to the user as it is.

## Structure

| Shape | When | Example |
| ----- | ---- | ------- |
| `{"detail": "<text>"}` | Every error of the service ([`Problem`](../reference/endpoints.md#problem)) | `{"detail": "This map was not found."}` |
| `{"detail": {"missing": [...], "message": "<text>"}}` | A rejected capture bundle, `400` on `POST /api/jobs` ([`BundleRejected`](../reference/endpoints.md#bundlerejected)) | `{"detail": {"missing": ["LiDAR depth"], "message": "The capture is missing: LiDAR depth."}}` |
| `{"detail": [{"loc": [...], "msg": "...", "type": "..."}]}` | `422`, the request does not match its schema; produced by FastAPI ([`HTTPValidationError`](../reference/endpoints.md#httpvalidationerror)) | A `status` filter that is not one of the four values, a non-integer `computer_id`, a missing field |

A client reads `detail`: a string is shown as it is; an object is shown by its `message`; an
array is a programming error of the client and is not shown to the user. The browser client does
this in `toApiError` (`nvc-walk/src/data/api.ts`), the phone in `readProblemDetail`
(`nvc-capture/src/data/api.ts`).

There is no machine-readable error code. Branch on the status; the text may change in a MINOR
release.

The statuses are listed per operation in [reference/endpoints.md](../reference/endpoints.md).
Domain errors become statuses in one table, `src/nvc/service/api/errors.py`.

## Taxonomy

Texts are the ones in `openapi.json`.

### 400 Bad request: `Invalid`

| When | Text | What the client does |
| ---- | ---- | -------------------- |
| A bundle lacks parts | `{"missing": ["LiDAR depth"], "message": "The capture is missing: LiDAR depth."}`. `missing` holds `video`, `camera poses`, `metadata`, `LiDAR depth` | Show `message`; the user records again. Retrying the same file cannot help |
| The upload is not a zip, its file names cannot be read, or it needs a zip version the service does not support | `{"missing": [], "message": "This file is not a zip archive."}` | Send the capture zip |
| The zip has a file outside it (an absolute path or `..`) | `{"missing": [], "message": "The capture has a file that points outside it."}` | Record again; the file was not made by the app |
| `inspect` or `approve` got both or neither of `qr` and `code` | `Send either the QR code or the typed code.` | Send exactly one |
| The QR text is not an NVC Maps pairing | `This is not an NVC Maps sign-in QR code.` | Scan the QR code of the sign-in page |
| The typed code is malformed | `The code has 8 letters and digits, like KQ7P-4XHM.` | Ask the user to type it again |

### 401 Unauthorized: `NotSignedIn`

| When | Text | What the client does |
| ---- | ---- | -------------------- |
| No device key and no live session | `You are not signed in. Open the sign-in page and scan its QR code with the NVC Maps app.` | Browser: go to the sign-in page. Phone: if the JSON `401` comes from the service, the key is unknown (database reset): forget it and register again |
| `POST /api/jobs` with neither a Bearer header nor a session cookie (from the guard) | `Sign in to add a capture.` | Send the credential |
| `POST /api/jobs` with a key or session the service does not know (from the guard, before the body is read) | `You are not signed in. Open the sign-in page and scan its QR code with the NVC Maps app.` | As for any `401` |

### 403 Forbidden: `NotAllowed` and the guard

| When | Text | What the client does |
| ---- | ---- | -------------------- |
| A browser session calls a phone-only operation (`inspect`, `approve`, `list_computers`, `disconnect_computer`, `delete_job`) | `Only the NVC Maps app on your phone can do this.` | Do it from the phone with its device key |
| A caller that cannot upload (a `reference` or `guest` session) calls `POST /api/jobs` (from the guard, before the body is read) | `Captures are added from the NVC Maps app on a phone.` | Upload from a phone |
| A caller that is not a reviewer calls `list_samples` or `build_sample` | `Sample captures are available with the reviewer link.` | Open the reviewer link |
| A write with an `Origin` header that is not the service's own (guard) | `A request from another site was rejected.` | Call from the service's own page or without `Origin` |

### 404 Not found: `NotFound`

A job, a file or a computer of another owner is "not found", the same as one that does not exist.

| When | Text | What the client does |
| ---- | ---- | -------------------- |
| No job with this id for this caller | `This map was not found.` | Remove it from the list; it may have been purged after 90 days or deleted from the phone |
| No such file name | `There is no such file in the package.` | Use a name from the list in `job_file` |
| No computer waits with this code | `This code is wrong or has expired. Refresh the page on the computer and try again.` | Start a new pairing on the computer |
| No such computer for this phone | `This computer is not connected.` | Refresh the list; it is already gone |
| No such sample | `This sample capture was not found.` | Reload `GET /api/samples` |

### 409 Conflict: `NotReady`

| When | Text | What the client does |
| ---- | ---- | -------------------- |
| A file of a job that is not a success (`queued`, `running` or `fail`) | `Only a ready map has a package to download.` | Poll the job until `success` |
| Deleting a map that is being built (`running`) | `This map is being built. Delete it when the build has finished.` | Poll the job until `success` or `fail`, then delete |

### 410 Gone: `Gone`

| When | Text | What the client does |
| ---- | ---- | -------------------- |
| A one-time link that was used or has expired | `This sign-in link has already been used or has expired.` | Ask the team for a new link or use the QR sign-in |

### 413 Content too large: `TooLarge` and the guard

| When | Text | What the client does |
| ---- | ---- | -------------------- |
| An upload over 400 MB (the declared `Content-Length` is checked before the body is read) | `The capture file is larger than 400 MB.` | Record a shorter capture |
| Any other body over 64 KB (guard) | `The request is too large.` | A bug of the client: these bodies are a few hundred bytes. This text is in `security.py` and not in `openapi.json` |

### 422 Validation Error: FastAPI

The request does not match its schema. The answer lists each problem with its location:

```json
{"detail": [{"type": "int_parsing", "loc": ["path", "computer_id"], "msg": "Input should be a valid integer, unable to parse string as an integer", "input": "abc"}]}
```

Fix the request; do not retry it unchanged. (Phone-only operations check the credential first,
so without a key they answer `401`, not `422`.)

Each operation that can answer `422` shows the real answers for its mistakes in the reference:
a body that is not JSON or has a field of the wrong type, a missing field, a number that is not
one, a file sent as text, an unknown `status` filter. Operations whose parameters are free text
(`start_pairing`, `open_test_link`, `get_job`, `delete_job`, `job_file`) never answer `422`.

### 429 Too many requests: `TooMany`

| When | Text | What the client does |
| ---- | ---- | -------------------- |
| A rate limit bucket is full | `Too many requests. Try again in a few minutes.` | Wait; see [rate-limits.md](rate-limits.md) |
| The owner already has three maps queued or running (`POST /api/jobs`, `POST /api/samples/{id}/build`), and the capture is a new one: the same capture sent again returns its job (`200`) even then | `Three maps are already being built. Wait until one finishes.` | Poll the jobs; retry when one is `success` or `fail` |

### 503 Service unavailable: the guard

| When | Text | What the client does |
| ---- | ---- | -------------------- |
| `POST /api/jobs` while 8 captures are already being received (each takes up to 400 MB of disk until the route has it) | `The service is busy receiving other captures. Try again in a minute.` | Wait a minute and send the same capture again. The answer does not use up one of the 20 uploads an hour |

The `401`, `403`, `413`, `429` and `503` of `POST /api/jobs` come from the request guard before the
body is read, in this order: `Origin` (`403`), credentials present (`401`), declared size (`413`),
8 uploads in progress (`503`), then the caller (`401`), the permission (`403`) and the uploads
rate limit (`429`). The `413` and the `503` are not counted in the rate limit.

### 500 Internal error

Anything unexpected becomes the same JSON shape, with no details:

```json
{"detail": "Something went wrong on our side. Try again in a moment."}
```

The details go to the service log only. Retry a safe call after a short wait. For an upload, see
[idempotency.md](idempotency.md): sending the same bundle again is safe.

## The request id

Every answer, errors from the guard and `500` included, carries the header `X-Request-ID`. If
the request came with an `X-Request-ID` of 8 to 128 characters (letters, digits, `.`, `_`, `-`),
the service uses it, else it makes one. nginx sets it in the deployed stack. The same id is in
the service's JSON log line for the request (`request_id`). When you report a problem, send the
id, the time and the path (not the credentials).

## Errors that are not about the request

A job that fails is not an HTTP error: the call that reads it answers `200` with
`"status": "fail"` and a `reason` for the user. Failures of the capture are final; failures of
the service can be retried by sending the same bundle again
([idempotency.md](idempotency.md)). The reasons are stored in the database, so the phone, the
browser and the reports show the same text.
