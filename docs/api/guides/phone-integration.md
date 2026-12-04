# Tutorial: a phone-like client

This tutorial follows what the NVC Maps phone app does, with `curl`. At the end you have
registered a device, uploaded a capture, followed its build, downloaded the package, approved a
browser sign-in and listed and disconnected computers.

Set up first ([getting-started.md](getting-started.md)):

```bash
BASE=http://localhost:8000
```

A runnable version of steps 1 to 4 is [examples/phone-flow.sh](../examples/phone-flow.sh); real
answers are in [examples/responses/](../examples/README.md).

## 1. Register and keep the key secret

```bash
curl -s -X POST $BASE/api/devices
```

```json
{
  "device_key": "q8VZ3n0bA1xW7cT5mR2kLp9sYd4fHj6uEgNo-_iQtKc"
}
```

[`POST /api/devices`](../reference/endpoints.md#post-apidevices) answers `201`. Then:

```bash
KEY=q8VZ3n0bA1xW7cT5mR2kLp9sYd4fHj6uEgNo-_iQtKc
```

- The key is the only credential of this phone and its maps. There is no password and no way to
  show it again.
- The phone app keeps it in the iOS Keychain (`WHEN_UNLOCKED_THIS_DEVICE_ONLY`), registers on the
  first call that needs a key, and registers only once even when two screens ask together.
- A release build talks to the service over HTTPS only; plain HTTP is for a local stack.
- If the service answers `401` with a JSON `detail`, it does not know the key (its database was
  reset). The app forgets that key and registers again. A `401` that is not the service's JSON
  (a proxy, a captive portal) keeps the key.
- Do not log the key, put it in a URL or send it over plain HTTP outside development.

Every later call carries `Authorization: Bearer $KEY`. Check it:

```bash
curl -s -H "Authorization: Bearer $KEY" $BASE/api/session
# {"kind":"device","can_upload":true}
```

## 2. Upload a capture

The capture is one zip with `video.mp4`, `poses.json`, `metadata.json` and `depth/index.json`
with its depth frames, at the root or in one folder; at most 400 MB. Send it as the multipart
field `bundle`, with the version of the capture terms the user accepted in the field `terms`:

```bash
curl -s -i -H "Authorization: Bearer $KEY" -F bundle=@capture.zip -F terms=2026-11-26 $BASE/api/jobs
```

The app shows the terms (own place or the owner's permission, no people, documents or screens in
the frame) on first launch and again when their text changes; the service keeps the version with
the capture as the record of that consent.

[`POST /api/jobs`](../reference/endpoints.md#post-apijobs). The answer is a
[`Job`](../reference/endpoints.md#job). A new job is queued:

```json
{
  "created_at": "2026-11-19T10:00:00.000000Z",
  "finished_at": null,
  "id": "job_4fb128116144",
  "label": null,
  "method": null,
  "metrics": null,
  "reason": null,
  "status": "queued"
}
```

(The shape is from the [`Job`](../reference/endpoints.md#job) schema; the example in the spec
shows a finished job.)

### 200 or 201

| Status | Meaning | What the client does |
| ------ | ------- | -------------------- |
| `201` | A new job, or the same job queued again after a service error | Poll it |
| `200` | The same bundle was sent before; this is its existing job | Poll it or show it. Do not treat it as a second map |

The service identifies a bundle by the SHA-256 of the file, per owner. See
[../concepts/idempotency.md](../concepts/idempotency.md).

### Errors on upload

| Status | `detail` | Client action |
| ------ | -------- | ------------- |
| `400` | `{"missing": ["LiDAR depth"], "message": "The capture is missing: LiDAR depth."}` | Show `message`; record again |
| `400` | `{"missing": [], "message": "This file is not a zip archive."}` | Send a zip |
| `401` | `"Sign in to add a capture."` | No key was sent |
| `401` | `"You are not signed in. Open the sign-in page and scan its QR code with the NVC Maps app."` | The key is unknown: register the phone again |
| `403` | `"Captures are added from the NVC Maps app on a phone."` | The caller is not a phone with a device key |
| `413` | `"The capture file is larger than 400 MB."` | Record a shorter capture |
| `429` | `"Three maps are already being built. Wait until one finishes."` | Wait for a job to finish, then retry |
| `429` | `"Too many requests. Try again in a few minutes."` | Back off: [rate limits](../concepts/rate-limits.md) |
| `503` | `"The service is busy receiving other captures. Try again in a minute."` | Wait a minute and send the same capture again; it does not use up an upload of the hour |

The full list is in [../concepts/errors.md](../concepts/errors.md).

## 3. Poll the job

```bash
JOB=job_4fb128116144
curl -s -H "Authorization: Bearer $KEY" $BASE/api/jobs/$JOB
```

[`GET /api/jobs/{job_id}`](../reference/endpoints.md#get-apijobsjob_id). Status goes
`queued` to `running` to `success` or `fail`. The phone app polls the list (`GET /api/jobs`) every 5 seconds while a job is in progress. Stop on
`success` or `fail`:

```bash
until curl -s -H "Authorization: Bearer $KEY" $BASE/api/jobs/$JOB | grep -Eq '"status":"(success|fail)"'; do
  sleep 5
done
```

A success has `metrics`; a fail has `reason`, a sentence for the user (for example "The camera
poses are damaged or do not match the video. Scan the place again."). A fail is final unless the
service itself failed and you send the same bundle again.

The whole list, newest first, is
[`GET /api/jobs`](../reference/endpoints.md#get-apijobs), optionally with `?status=`. See
[../concepts/lists-and-polling.md](../concepts/lists-and-polling.md).

## 4. Download the package

Only a successful job has files:

```bash
curl -s -H "Authorization: Bearer $KEY" -o package.zip $BASE/api/jobs/$JOB/files/package.zip
curl -s -H "Authorization: Bearer $KEY" -o map.glb      $BASE/api/jobs/$JOB/files/map.glb
```

[`GET /api/jobs/{job_id}/files/{name}`](../reference/endpoints.md#get-apijobsjob_idfilesname).
Names: `map.glb`, `collision.glb`, `manifest.json`, `bounds.json`, `report.json`, `package.zip`
(the five in one archive), `frame.jpg` and `frame.json`. For a job that is not a success the
answer is `409` with `"Only a ready map has a package to download."`; an unknown name is `404`
with `"There is no such file in the package."`.

## 5. Approve a browser sign-in

The user opens the sign-in page on a computer. It shows a QR code and a code (see
[browser-sign-in.md](browser-sign-in.md)). The phone scans the QR code, or the user types the
code. Send exactly one of `qr` or `code`.

Inspect first, so the user sees which computer asks:

```bash
curl -s -X POST -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" \
  -d '{"code":"KQ7P-4XHM"}' $BASE/api/pairings/inspect
```

```json
{
  "browser": "Chrome on macOS",
  "requested_at": "2026-11-19T10:00:00Z"
}
```

Then approve after the user agrees:

```bash
curl -s -i -X POST -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" \
  -d '{"code":"KQ7P-4XHM"}' $BASE/api/pairings/approve
# HTTP/1.1 204 No Content
```

[`inspect`](../reference/endpoints.md#post-apipairingsinspect),
[`approve`](../reference/endpoints.md#post-apipairingsapprove). With a scanned QR code send
`{"qr": "nvcmaps://pair?s=..."}` instead. Both calls share one limit of 20 calls in 10 minutes per
phone, so a code cannot be guessed. Typical errors:

| Status | `detail` | Meaning |
| ------ | -------- | ------- |
| `400` | `"Send either the QR code or the typed code."` | Both or neither were sent |
| `400` | `"This is not an NVC Maps sign-in QR code."` | A QR code of something else |
| `400` | `"The code has 8 letters and digits, like KQ7P-4XHM."` | Malformed code |
| `404` | `"This code is wrong or has expired. Refresh the page on the computer and try again."` | No computer waits with it (it lives 2 minutes) |
| `403` | `"Only the NVC Maps app on your phone can do this."` | A browser session called it, not a device key |

## 6. List and disconnect computers

```bash
curl -s -H "Authorization: Bearer $KEY" $BASE/api/computers
```

```json
[
  {
    "browser": "Chrome on macOS",
    "connected_at": "2026-11-19T10:00:30Z",
    "expires_at": "2026-11-26T10:00:30Z",
    "id": 12
  }
]
```

[`GET /api/computers`](../reference/endpoints.md#get-apicomputers) lists the live browser
sessions of this phone's maps. A session ends by itself after 7 days (`expires_at`). To sign one
out at once:

```bash
curl -s -i -X DELETE -H "Authorization: Bearer $KEY" $BASE/api/computers/12
# HTTP/1.1 204 No Content
```

[`DELETE /api/computers/{computer_id}`](../reference/endpoints.md#delete-apicomputerscomputer_id).
A second call answers `404` with `"This computer is not connected."`.

## 7. Delete a map from the service

```bash
curl -s -i -X DELETE -H "Authorization: Bearer $KEY" $BASE/api/jobs/job_78c2867cf325
# HTTP/1.1 204 No Content
```

[`DELETE /api/jobs/{job_id}`](../reference/endpoints.md#delete-apijobsjob_id) deletes the job,
its capture and every file of its package: the same as an erasure request by e-mail, at once and
without one. The map disappears from the phone's list and from every connected computer. Only the
phone that sent the capture can do it; a browser session answers `403`. While the map is being
built the answer is `409` with `"This map is being built. Delete it when the build has
finished."`. A second call answers `404`: treat it as done. The capture stays on the phone; sending
it again makes a new job.

## Checklist for a client

- Register once; keep the key in the platform's secret store.
- Send the key only over HTTPS.
- Treat `200` and `201` of an upload the same: you have a job.
- Poll with a fixed interval of a few seconds and stop on `success` or `fail`.
- Show `detail` or `detail.message` to the user as it is; it says what to do.
- On `429`, wait before the next try.
- Ask the user before `DELETE /api/jobs/{job_id}`: it cannot be undone.
