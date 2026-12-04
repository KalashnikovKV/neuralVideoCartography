# NVC Maps API 1.4.1 — endpoint reference

Generated from the code by `nvc-service api-docs`; do not edit by hand. The same content as [`openapi.json`](openapi.json) (OpenAPI 3.1.0), which Swagger UI shows at `/api/docs` when the service runs with `NVC_API_DOCS=1`.

Servers: `https://nvc-maps.polandcentral.cloudapp.azure.com` (Azure, switched on for reviews), `http://localhost:8000` (The local stack: docker compose up).

## Contents

- Devices
  - [`POST /api/devices`](#post-apidevices) — Register Device
- Sign-in
  - [`POST /api/pairings`](#post-apipairings) — Start Pairing
  - [`POST /api/pairings/claim`](#post-apipairingsclaim) — Claim Pairing
  - [`POST /api/pairings/inspect`](#post-apipairingsinspect) — Inspect Pairing
  - [`POST /api/pairings/approve`](#post-apipairingsapprove) — Approve Pairing
  - [`POST /api/auth/redeem`](#post-apiauthredeem) — Redeem Login Link
  - [`GET /t/{token}`](#get-ttoken) — Open Test Link
  - [`GET /api/session`](#get-apisession) — Session Info
  - [`DELETE /api/session`](#delete-apisession) — Sign Out
- Computers
  - [`GET /api/computers`](#get-apicomputers) — List Computers
  - [`DELETE /api/computers/{computer_id}`](#delete-apicomputerscomputer_id) — Disconnect Computer
- Jobs
  - [`GET /api/jobs`](#get-apijobs) — List Jobs
  - [`POST /api/jobs`](#post-apijobs) — Create Job
  - [`GET /api/jobs/{job_id}`](#get-apijobsjob_id) — Get Job
  - [`DELETE /api/jobs/{job_id}`](#delete-apijobsjob_id) — Delete Job
  - [`GET /api/jobs/{job_id}/files/{name}`](#get-apijobsjob_idfilesname) — Job File
- Samples
  - [`GET /api/samples`](#get-apisamples) — List Samples
  - [`POST /api/samples/{sample_id}/build`](#post-apisamplessample_idbuild) — Build Sample
- Service
  - [`GET /api/health`](#get-apihealth) — Health
- [Data models](#data-models)

## Devices

The phone app registers once and gets its device key.

### `POST /api/devices`

**Register Device** · `register_device`

Phone registration: the device key is returned once and kept on the phone.

The key is the phone's only credential: the service keeps its hash, so a lost key cannot
be shown again. 10 registrations an hour per address.

Access: open: no credentials.

| Status | Meaning | Body |
| --- | --- | --- |
| 201 | Successful Response | [`DeviceKey`](#devicekey) (`application/json`) |
| 429 | Rate limit reached | [`Problem`](#problem) (`application/json`) |

<details><summary>201</summary>

```json
{
  "device_key": "q8VZ3n0bA1xW7cT5mR2kLp9sYd4fHj6uEgNo-_iQtKc"
}
```

</details>

<details><summary>429 rate limit</summary>

```json
{
  "detail": "Too many requests. Try again in a few minutes."
}
```

</details>

## Sign-in

A browser signs in by a QR code approved on the phone, a one-time team link or the reviewer link; the session lives in an httpOnly cookie.

### `POST /api/pairings`

**Start Pairing** · `start_pairing`

The login page asks to connect this computer: a QR code and a code, for 2 minutes.

The secret that will take the session goes into an httpOnly cookie of this browser;
the QR code and the code only point the phone at this pairing.

Access: open: no credentials.

| Parameter | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `user-agent` | header | string \| null | no |  |

| Status | Meaning | Body |
| --- | --- | --- |
| 201 | Successful Response | [`Pairing`](#pairing) (`application/json`) |
| 429 | Rate limit reached | [`Problem`](#problem) (`application/json`) |

<details><summary>201</summary>

```json
{
  "code": "KQ7P-4XHM",
  "expires_at": "2026-11-19T10:02:00Z",
  "qr": "nvcmaps://pair?s=Xk3vL9pQ2mN7rT1wY5zA8bC4dE6fG0hJ-u2Wq7Rs1Ke"
}
```

</details>

<details><summary>429 rate limit</summary>

```json
{
  "detail": "Too many requests. Try again in a few minutes."
}
```

</details>

### `POST /api/pairings/claim`

**Claim Pairing** · `claim_pairing`

The login page asks whether the phone approved; the answer signs this browser in.

`pending` — ask again in 2 seconds; `connected` — the session cookie is set; `expired` —
start a new pairing. Without the pairing cookie the answer is `expired`.

Access: pairingCookie (cookie `nvc_pairing`).

| Status | Meaning | Body |
| --- | --- | --- |
| 200 | Successful Response | [`PairingStatus`](#pairingstatus) (`application/json`) |

<details><summary>200</summary>

```json
{
  "status": "connected"
}
```

</details>

### `POST /api/pairings/inspect`

**Inspect Pairing** · `inspect_pairing`

The phone app shows which computer asks before the user approves.

Access: deviceKey (`Authorization: Bearer <device key>`).

Request body (`application/json`): [`PairingKey`](#pairingkey).

```json
{
  "code": "KQ7P-4XHM"
}
```

| Status | Meaning | Body |
| --- | --- | --- |
| 200 | Successful Response | [`PairingRequest`](#pairingrequest) (`application/json`) |
| 400 | Neither or both of qr and code, or not an NVC Maps code | [`Problem`](#problem) (`application/json`) |
| 404 | No computer waits with this code | [`Problem`](#problem) (`application/json`) |
| 422 | The request does not match the schema | [`HTTPValidationError`](#httpvalidationerror) (`application/json`) |
| 401 | No session and no device key | [`Problem`](#problem) (`application/json`) |
| 403 | A browser session called an operation of the phone app | [`Problem`](#problem) (`application/json`) |
| 429 | Rate limit reached | [`Problem`](#problem) (`application/json`) |

<details><summary>200</summary>

```json
{
  "browser": "Chrome on macOS",
  "requested_at": "2026-11-19T10:00:00Z"
}
```

</details>

<details><summary>400 neither</summary>

```json
{
  "detail": "Send either the QR code or the typed code."
}
```

</details>

<details><summary>400 foreign qr</summary>

```json
{
  "detail": "This is not an NVC Maps sign-in QR code."
}
```

</details>

<details><summary>400 bad code</summary>

```json
{
  "detail": "The code has 8 letters and digits, like KQ7P-4XHM."
}
```

</details>

<details><summary>404 wrong code</summary>

```json
{
  "detail": "This code is wrong or has expired. Refresh the page on the computer and try again."
}
```

</details>

<details><summary>422 not a string</summary>

```json
{
  "detail": [
    {
      "type": "string_type",
      "loc": [
        "body",
        "qr"
      ],
      "msg": "Input should be a valid string",
      "input": 5
    }
  ]
}
```

</details>

<details><summary>422 not json</summary>

```json
{
  "detail": [
    {
      "type": "json_invalid",
      "loc": [
        "body",
        0
      ],
      "msg": "JSON decode error",
      "input": {},
      "ctx": {
        "error": "Expecting value"
      }
    }
  ]
}
```

</details>

<details><summary>401 not signed in</summary>

```json
{
  "detail": "You are not signed in. Open the sign-in page and scan its QR code with the NVC Maps app."
}
```

</details>

<details><summary>403 phone only</summary>

```json
{
  "detail": "Only the NVC Maps app on your phone can do this."
}
```

</details>

<details><summary>429 rate limit</summary>

```json
{
  "detail": "Too many requests. Try again in a few minutes."
}
```

</details>

### `POST /api/pairings/approve`

**Approve Pairing** · `approve_pairing`

The user agreed on the phone: the computer behind this code gets this phone's maps.

Access: deviceKey (`Authorization: Bearer <device key>`).

Request body (`application/json`): [`PairingKey`](#pairingkey).

```json
{
  "code": "KQ7P-4XHM"
}
```

| Status | Meaning | Body |
| --- | --- | --- |
| 204 | Successful Response | — |
| 400 | Neither or both of qr and code, or not an NVC Maps code | [`Problem`](#problem) (`application/json`) |
| 404 | No computer waits with this code | [`Problem`](#problem) (`application/json`) |
| 422 | The request does not match the schema | [`HTTPValidationError`](#httpvalidationerror) (`application/json`) |
| 401 | No session and no device key | [`Problem`](#problem) (`application/json`) |
| 403 | A browser session called an operation of the phone app | [`Problem`](#problem) (`application/json`) |
| 429 | Rate limit reached | [`Problem`](#problem) (`application/json`) |

<details><summary>400 neither</summary>

```json
{
  "detail": "Send either the QR code or the typed code."
}
```

</details>

<details><summary>400 foreign qr</summary>

```json
{
  "detail": "This is not an NVC Maps sign-in QR code."
}
```

</details>

<details><summary>400 bad code</summary>

```json
{
  "detail": "The code has 8 letters and digits, like KQ7P-4XHM."
}
```

</details>

<details><summary>404 wrong code</summary>

```json
{
  "detail": "This code is wrong or has expired. Refresh the page on the computer and try again."
}
```

</details>

<details><summary>422 not a string</summary>

```json
{
  "detail": [
    {
      "type": "string_type",
      "loc": [
        "body",
        "qr"
      ],
      "msg": "Input should be a valid string",
      "input": 5
    }
  ]
}
```

</details>

<details><summary>422 not json</summary>

```json
{
  "detail": [
    {
      "type": "json_invalid",
      "loc": [
        "body",
        0
      ],
      "msg": "JSON decode error",
      "input": {},
      "ctx": {
        "error": "Expecting value"
      }
    }
  ]
}
```

</details>

<details><summary>401 not signed in</summary>

```json
{
  "detail": "You are not signed in. Open the sign-in page and scan its QR code with the NVC Maps app."
}
```

</details>

<details><summary>403 phone only</summary>

```json
{
  "detail": "Only the NVC Maps app on your phone can do this."
}
```

</details>

<details><summary>429 rate limit</summary>

```json
{
  "detail": "Too many requests. Try again in a few minutes."
}
```

</details>

### `POST /api/auth/redeem`

**Redeem Login Link** · `redeem_login_link`

Trade a one-time link for a browser session cookie.

The service team gets such links from `nvc-service login-link`; each works once, for
10 minutes. The answer sets the `nvc_session` cookie.

Access: open: no credentials.

Request body (`application/json`): [`RedeemLink`](#redeemlink).

```json
{
  "token": "Zr4m8QxN1vB6tY3kP0wL7cS9dF2gH5jA-_eUoIiRnTs"
}
```

| Status | Meaning | Body |
| --- | --- | --- |
| 204 | Successful Response | — |
| 410 | Link spent or expired | [`Problem`](#problem) (`application/json`) |
| 429 | Rate limit reached | [`Problem`](#problem) (`application/json`) |
| 422 | The request does not match the schema | [`HTTPValidationError`](#httpvalidationerror) (`application/json`) |

<details><summary>410 spent</summary>

```json
{
  "detail": "This sign-in link has already been used or has expired."
}
```

</details>

<details><summary>429 rate limit</summary>

```json
{
  "detail": "Too many requests. Try again in a few minutes."
}
```

</details>

<details><summary>422 no token</summary>

```json
{
  "detail": [
    {
      "type": "missing",
      "loc": [
        "body",
        "token"
      ],
      "msg": "Field required",
      "input": {}
    }
  ]
}
```

</details>

### `GET /t/{token}`

**Open Test Link** · `open_test_link`

The reviewer link: a fresh workspace with the sample maps, removed after 7 days.

A GET only creates an empty workspace for whoever opens it, so it is safe to follow. A
browser that is already signed in keeps its session: a link on another site cannot sign
it out of the phone's maps, and opening the link again keeps the reviewer's own builds.

Access: open: no credentials.

| Parameter | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `token` | path | string | yes | The token of the reviewer link, from `nvc-service test-link` |
| `user-agent` | header | string \| null | no |  |

| Status | Meaning | Body |
| --- | --- | --- |
| 303 | A browser redirect. `Location: /maps` with `Set-Cookie: nvc_session=…` for a new reviewer workspace (or without a cookie when the browser is signed in already, which keeps its session); `Location: /login?link=expired` when the link was replaced or revoked. | — |
| 429 | Rate limit reached | [`Problem`](#problem) (`application/json`) |

<details><summary>429 rate limit</summary>

```json
{
  "detail": "Too many requests. Try again in a few minutes."
}
```

</details>

### `GET /api/session`

**Session Info** · `session_info`

Who is signed in: the phone's maps, the team's reference workspace or a reviewer's.

Access: deviceKey (`Authorization: Bearer <device key>`) or browserSession (cookie `nvc_session`).

| Status | Meaning | Body |
| --- | --- | --- |
| 200 | Successful Response | [`Session`](#session) (`application/json`) |
| 401 | No session and no device key | [`Problem`](#problem) (`application/json`) |

<details><summary>200</summary>

```json
{
  "can_upload": true,
  "kind": "device"
}
```

</details>

<details><summary>401 not signed in</summary>

```json
{
  "detail": "You are not signed in. Open the sign-in page and scan its QR code with the NVC Maps app."
}
```

</details>

### `DELETE /api/session`

**Sign Out** · `sign_out`

End this browser's session; signing out twice is not an error.

Access: browserSession (cookie `nvc_session`).

| Status | Meaning | Body |
| --- | --- | --- |
| 204 | Successful Response | — |

## Computers

Browsers signed in to the phone's maps, seen from it.

### `GET /api/computers`

**List Computers** · `list_computers`

Computers signed in to this phone's maps, for Settings → Connected computers.

Access: deviceKey (`Authorization: Bearer <device key>`).

| Status | Meaning | Body |
| --- | --- | --- |
| 200 | Successful Response | array of [`Computer`](#computer) (`application/json`) |
| 401 | No session and no device key | [`Problem`](#problem) (`application/json`) |
| 403 | A browser session called an operation of the phone app | [`Problem`](#problem) (`application/json`) |

<details><summary>200</summary>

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

</details>

<details><summary>401 not signed in</summary>

```json
{
  "detail": "You are not signed in. Open the sign-in page and scan its QR code with the NVC Maps app."
}
```

</details>

<details><summary>403 phone only</summary>

```json
{
  "detail": "Only the NVC Maps app on your phone can do this."
}
```

</details>

### `DELETE /api/computers/{computer_id}`

**Disconnect Computer** · `disconnect_computer`

Sign a computer out from the phone: its session ends at once.

Access: deviceKey (`Authorization: Bearer <device key>`).

| Parameter | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `computer_id` | path | integer | yes |  |

| Status | Meaning | Body |
| --- | --- | --- |
| 204 | Successful Response | — |
| 401 | No session and no device key | [`Problem`](#problem) (`application/json`) |
| 403 | A browser session called an operation of the phone app | [`Problem`](#problem) (`application/json`) |
| 404 | No such computer for this phone | [`Problem`](#problem) (`application/json`) |
| 422 | The request does not match the schema | [`HTTPValidationError`](#httpvalidationerror) (`application/json`) |

<details><summary>401 not signed in</summary>

```json
{
  "detail": "You are not signed in. Open the sign-in page and scan its QR code with the NVC Maps app."
}
```

</details>

<details><summary>403 phone only</summary>

```json
{
  "detail": "Only the NVC Maps app on your phone can do this."
}
```

</details>

<details><summary>404 not connected</summary>

```json
{
  "detail": "This computer is not connected."
}
```

</details>

<details><summary>422 not a number</summary>

```json
{
  "detail": [
    {
      "type": "int_parsing",
      "loc": [
        "path",
        "computer_id"
      ],
      "msg": "Input should be a valid integer, unable to parse string as an integer",
      "input": "abc"
    }
  ]
}
```

</details>

## Jobs

A capture sent for building and its result: status, metrics, package files; the phone deletes its maps.

### `GET /api/jobs`

**List Jobs** · `list_jobs`

Jobs of the caller, newest first.

The whole list in one answer: jobs are kept 90 days and a phone has a few dozen at most.
While a map is being built the phone app asks every 5 seconds, the browser every 3.

Access: deviceKey (`Authorization: Bearer <device key>`) or browserSession (cookie `nvc_session`).

| Parameter | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `status` | query | `"queued"` \| `"running"` \| `"success"` \| `"fail"` \| null | no | Only the jobs with this status |

| Status | Meaning | Body |
| --- | --- | --- |
| 200 | Successful Response | array of [`Job`](#job) (`application/json`) |
| 401 | No session and no device key | [`Problem`](#problem) (`application/json`) |
| 422 | The request does not match the schema | [`HTTPValidationError`](#httpvalidationerror) (`application/json`) |

<details><summary>200</summary>

```json
[
  {
    "created_at": "2026-11-15T11:14:27.964910Z",
    "finished_at": "2026-11-15T11:14:38.995675Z",
    "id": "job_4fb128116144",
    "label": "S1 · Pillow on a sofa",
    "method": "metric_depth_fusion",
    "metrics": {
      "collision_bytes": 47404,
      "collision_triangles": 2557,
      "coverage": 0.95,
      "frame_count": 48,
      "height_m": 0.228,
      "map_bytes": 211184,
      "visual_triangles": 10298,
      "warnings": [],
      "zone_m": [
        0.8,
        0.8
      ]
    },
    "status": "success"
  }
]
```

</details>

<details><summary>401 not signed in</summary>

```json
{
  "detail": "You are not signed in. Open the sign-in page and scan its QR code with the NVC Maps app."
}
```

</details>

<details><summary>422 unknown status</summary>

```json
{
  "detail": [
    {
      "type": "literal_error",
      "loc": [
        "query",
        "status"
      ],
      "msg": "Input should be 'queued', 'running', 'success' or 'fail'",
      "input": "done",
      "ctx": {
        "expected": "'queued', 'running', 'success' or 'fail'"
      }
    }
  ]
}
```

</details>

### `POST /api/jobs`

**Create Job** · `create_job`

Queue a capture bundle (zip).

The same bundle again returns the existing job; after a service error it queues that job
again. A capture that failed on its own merits keeps its reason: it needs a new capture.

Access: deviceKey (`Authorization: Bearer <device key>`) or browserSession (cookie `nvc_session`).

Request body (`multipart/form-data`): [`Body_create_job`](#body_create_job).
- `bundle`: The capture as one zip: `video.mp4`, `poses.json`, `metadata.json` and `depth/index.json` with its depth frames, at the root or in one folder; up to 400 MB.
- `terms`: The version (date) of the capture terms the user accepted: own place or the owner's permission, no people, documents or screens in the frame. Kept with the capture as the record of that consent.

| Status | Meaning | Body |
| --- | --- | --- |
| 201 | Successful Response | [`Job`](#job) (`application/json`) |
| 200 | The same bundle was sent before | [`Job`](#job) (`application/json`) |
| 400 | Not a capture bundle, or it lacks parts | [`BundleRejected`](#bundlerejected) (`application/json`) |
| 401 | No device key or session | [`Problem`](#problem) (`application/json`) |
| 403 | A reviewer or reference workspace cannot add captures | [`Problem`](#problem) (`application/json`) |
| 413 | Bundle is too large | [`Problem`](#problem) (`application/json`) |
| 429 | Rate limit or the quota of maps in progress | [`Problem`](#problem) (`application/json`) |
| 503 | The service is receiving the most captures it takes at once | [`Problem`](#problem) (`application/json`) |
| 422 | The request does not match the schema | [`HTTPValidationError`](#httpvalidationerror) (`application/json`) |

<details><summary>201</summary>

```json
{
  "created_at": "2026-11-15T11:14:27.964910Z",
  "finished_at": "2026-11-15T11:14:38.995675Z",
  "id": "job_4fb128116144",
  "label": "S1 · Pillow on a sofa",
  "method": "metric_depth_fusion",
  "metrics": {
    "collision_bytes": 47404,
    "collision_triangles": 2557,
    "coverage": 0.95,
    "frame_count": 48,
    "height_m": 0.228,
    "map_bytes": 211184,
    "visual_triangles": 10298,
    "warnings": [],
    "zone_m": [
      0.8,
      0.8
    ]
  },
  "status": "success"
}
```

</details>

<details><summary>200</summary>

```json
{
  "created_at": "2026-11-15T11:14:27.964910Z",
  "finished_at": "2026-11-15T11:14:38.995675Z",
  "id": "job_4fb128116144",
  "label": "S1 · Pillow on a sofa",
  "method": "metric_depth_fusion",
  "metrics": {
    "collision_bytes": 47404,
    "collision_triangles": 2557,
    "coverage": 0.95,
    "frame_count": 48,
    "height_m": 0.228,
    "map_bytes": 211184,
    "visual_triangles": 10298,
    "warnings": [],
    "zone_m": [
      0.8,
      0.8
    ]
  },
  "status": "success"
}
```

</details>

<details><summary>400 missing parts</summary>

```json
{
  "detail": {
    "missing": [
      "LiDAR depth"
    ],
    "message": "The capture is missing: LiDAR depth."
  }
}
```

</details>

<details><summary>400 not a zip</summary>

```json
{
  "detail": {
    "missing": [],
    "message": "This file is not a zip archive."
  }
}
```

</details>

<details><summary>401 no credentials</summary>

```json
{
  "detail": "Sign in to add a capture."
}
```

</details>

<details><summary>401 not signed in</summary>

```json
{
  "detail": "You are not signed in. Open the sign-in page and scan its QR code with the NVC Maps app."
}
```

</details>

<details><summary>403 not a phone</summary>

```json
{
  "detail": "Captures are added from the NVC Maps app on a phone."
}
```

</details>

<details><summary>413 too large</summary>

```json
{
  "detail": "The capture file is larger than 400 MB."
}
```

</details>

<details><summary>429 rate limit</summary>

```json
{
  "detail": "Too many requests. Try again in a few minutes."
}
```

</details>

<details><summary>429 busy</summary>

```json
{
  "detail": "Three maps are already being built. Wait until one finishes."
}
```

</details>

<details><summary>503 busy</summary>

```json
{
  "detail": "The service is busy receiving other captures. Try again in a minute."
}
```

</details>

<details><summary>422 not a file</summary>

```json
{
  "detail": [
    {
      "type": "value_error",
      "loc": [
        "body",
        "bundle"
      ],
      "msg": "Value error, Expected UploadFile, received: <class 'str'>",
      "input": "a text field",
      "ctx": {
        "error": {}
      }
    }
  ]
}
```

</details>

<details><summary>422 bad terms</summary>

```json
{
  "detail": [
    {
      "type": "string_pattern_mismatch",
      "loc": [
        "body",
        "terms"
      ],
      "msg": "String should match pattern '^[0-9]{4}-[0-9]{2}-[0-9]{2}$'",
      "input": "yesterday",
      "ctx": {
        "pattern": "^[0-9]{4}-[0-9]{2}-[0-9]{2}$"
      }
    }
  ]
}
```

</details>

### `GET /api/jobs/{job_id}`

**Get Job** · `get_job`

One job of the caller; a job of another owner answers 404, like one that does not exist.

Access: deviceKey (`Authorization: Bearer <device key>`) or browserSession (cookie `nvc_session`).

| Parameter | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `job_id` | path | string | yes | The id of the job, `job_` and 12 hex digits |

| Status | Meaning | Body |
| --- | --- | --- |
| 200 | Successful Response | [`Job`](#job) (`application/json`) |
| 401 | No session and no device key | [`Problem`](#problem) (`application/json`) |
| 404 | No such job for this caller | [`Problem`](#problem) (`application/json`) |

<details><summary>200</summary>

```json
{
  "created_at": "2026-11-15T11:14:27.964910Z",
  "finished_at": "2026-11-15T11:14:38.995675Z",
  "id": "job_4fb128116144",
  "label": "S1 · Pillow on a sofa",
  "method": "metric_depth_fusion",
  "metrics": {
    "collision_bytes": 47404,
    "collision_triangles": 2557,
    "coverage": 0.95,
    "frame_count": 48,
    "height_m": 0.228,
    "map_bytes": 211184,
    "visual_triangles": 10298,
    "warnings": [],
    "zone_m": [
      0.8,
      0.8
    ]
  },
  "status": "success"
}
```

</details>

<details><summary>401 not signed in</summary>

```json
{
  "detail": "You are not signed in. Open the sign-in page and scan its QR code with the NVC Maps app."
}
```

</details>

<details><summary>404 not found</summary>

```json
{
  "detail": "This map was not found."
}
```

</details>

### `DELETE /api/jobs/{job_id}`

**Delete Job** · `delete_job`

Delete a map from the service: the job, its capture and every file of the package.

Only the phone app that sent the capture can do it; a connected computer cannot. The map
disappears from the phone and from every connected computer; the capture stays on the phone
and can be sent again. A map being built answers 409 until its build ends. Deleting it
again answers 404. 60 deletions an hour per phone.

Access: deviceKey (`Authorization: Bearer <device key>`).

| Parameter | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `job_id` | path | string | yes | The id of the job, `job_` and 12 hex digits |

| Status | Meaning | Body |
| --- | --- | --- |
| 204 | Successful Response | — |
| 401 | No session and no device key | [`Problem`](#problem) (`application/json`) |
| 403 | A browser session called an operation of the phone app | [`Problem`](#problem) (`application/json`) |
| 404 | No such job for this caller | [`Problem`](#problem) (`application/json`) |
| 409 | The map is being built | [`Problem`](#problem) (`application/json`) |
| 429 | Rate limit reached | [`Problem`](#problem) (`application/json`) |

<details><summary>401 not signed in</summary>

```json
{
  "detail": "You are not signed in. Open the sign-in page and scan its QR code with the NVC Maps app."
}
```

</details>

<details><summary>403 phone only</summary>

```json
{
  "detail": "Only the NVC Maps app on your phone can do this."
}
```

</details>

<details><summary>404 not found</summary>

```json
{
  "detail": "This map was not found."
}
```

</details>

<details><summary>409 being built</summary>

```json
{
  "detail": "This map is being built. Delete it when the build has finished."
}
```

</details>

<details><summary>429 rate limit</summary>

```json
{
  "detail": "Too many requests. Try again in a few minutes."
}
```

</details>

### `GET /api/jobs/{job_id}/files/{name}`

**Job File** · `job_file`

Package files of a successful job; a failed job has nothing to download.

`package.zip` comes as an attachment named after the job. The files are the same for the
life of the job: they never change once it succeeded.

Access: deviceKey (`Authorization: Bearer <device key>`) or browserSession (cookie `nvc_session`).

| Parameter | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `job_id` | path | string | yes | The id of the job, `job_` and 12 hex digits |
| `name` | path | string | yes | `map.glb`, `collision.glb`, `manifest.json`, `bounds.json`, `report.json` (the package), `package.zip` (the five in one archive), `frame.jpg` and `frame.json` (a photo of the place and its camera) |

| Status | Meaning | Body |
| --- | --- | --- |
| 200 | The file, with its media type | string (binary) (`model/gltf-binary`), object (`application/json`), string (binary) (`image/jpeg`), string (binary) (`application/zip`) |
| 409 | The job is not a success | [`Problem`](#problem) (`application/json`) |
| 401 | No session and no device key | [`Problem`](#problem) (`application/json`) |
| 404 | No such job for this caller, or no such file | [`Problem`](#problem) (`application/json`) |

<details><summary>409 not ready</summary>

```json
{
  "detail": "Only a ready map has a package to download."
}
```

</details>

<details><summary>401 not signed in</summary>

```json
{
  "detail": "You are not signed in. Open the sign-in page and scan its QR code with the NVC Maps app."
}
```

</details>

<details><summary>404 not found</summary>

```json
{
  "detail": "This map was not found."
}
```

</details>

<details><summary>404 no file</summary>

```json
{
  "detail": "There is no such file in the package."
}
```

</details>

## Samples

Captures recorded with the phone app that a reviewer builds without one.

### `GET /api/samples`

**List Samples** · `list_samples`

Captures recorded with the phone app that a reviewer can build without a phone.

Access: deviceKey (`Authorization: Bearer <device key>`) or browserSession (cookie `nvc_session`).

| Status | Meaning | Body |
| --- | --- | --- |
| 200 | Successful Response | array of [`SampleCapture`](#samplecapture) (`application/json`) |
| 401 | No session and no device key | [`Problem`](#problem) (`application/json`) |
| 403 | Not a reviewer workspace | [`Problem`](#problem) (`application/json`) |

<details><summary>200</summary>

```json
[
  {
    "depth_frames": 302,
    "duration_sec": 30.0,
    "id": 7,
    "label": "S1 · Pillow on a sofa",
    "note": "Recorded with the app: 30 s around an 80 × 80 cm zone with LiDAR depth. The service builds a walkable map.",
    "size_bytes": 95082614
  }
]
```

</details>

<details><summary>401 not signed in</summary>

```json
{
  "detail": "You are not signed in. Open the sign-in page and scan its QR code with the NVC Maps app."
}
```

</details>

<details><summary>403 not a reviewer</summary>

```json
{
  "detail": "Sample captures are available with the reviewer link."
}
```

</details>

### `POST /api/samples/{sample_id}/build`

**Build Sample** · `build_sample`

Copy a sample capture into the reviewer's workspace and queue its build.

A sample already built in this workspace answers 200 with that job instead of a new one.

Access: deviceKey (`Authorization: Bearer <device key>`) or browserSession (cookie `nvc_session`).

| Parameter | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `sample_id` | path | integer | yes |  |

| Status | Meaning | Body |
| --- | --- | --- |
| 201 | Successful Response | [`Job`](#job) (`application/json`) |
| 200 | This sample was built here before | [`Job`](#job) (`application/json`) |
| 401 | No session and no device key | [`Problem`](#problem) (`application/json`) |
| 403 | Not a reviewer workspace | [`Problem`](#problem) (`application/json`) |
| 404 | No such sample | [`Problem`](#problem) (`application/json`) |
| 429 | Rate limit or the quota of maps in progress | [`Problem`](#problem) (`application/json`) |
| 422 | The request does not match the schema | [`HTTPValidationError`](#httpvalidationerror) (`application/json`) |

<details><summary>201</summary>

```json
{
  "created_at": "2026-11-15T11:14:27.964910Z",
  "finished_at": "2026-11-15T11:14:38.995675Z",
  "id": "job_4fb128116144",
  "label": "S1 · Pillow on a sofa",
  "method": "metric_depth_fusion",
  "metrics": {
    "collision_bytes": 47404,
    "collision_triangles": 2557,
    "coverage": 0.95,
    "frame_count": 48,
    "height_m": 0.228,
    "map_bytes": 211184,
    "visual_triangles": 10298,
    "warnings": [],
    "zone_m": [
      0.8,
      0.8
    ]
  },
  "status": "success"
}
```

</details>

<details><summary>200</summary>

```json
{
  "created_at": "2026-11-15T11:14:27.964910Z",
  "finished_at": "2026-11-15T11:14:38.995675Z",
  "id": "job_4fb128116144",
  "label": "S1 · Pillow on a sofa",
  "method": "metric_depth_fusion",
  "metrics": {
    "collision_bytes": 47404,
    "collision_triangles": 2557,
    "coverage": 0.95,
    "frame_count": 48,
    "height_m": 0.228,
    "map_bytes": 211184,
    "visual_triangles": 10298,
    "warnings": [],
    "zone_m": [
      0.8,
      0.8
    ]
  },
  "status": "success"
}
```

</details>

<details><summary>401 not signed in</summary>

```json
{
  "detail": "You are not signed in. Open the sign-in page and scan its QR code with the NVC Maps app."
}
```

</details>

<details><summary>403 not a reviewer</summary>

```json
{
  "detail": "Sample captures are available with the reviewer link."
}
```

</details>

<details><summary>404 not found</summary>

```json
{
  "detail": "This sample capture was not found."
}
```

</details>

<details><summary>429 rate limit</summary>

```json
{
  "detail": "Too many requests. Try again in a few minutes."
}
```

</details>

<details><summary>429 busy</summary>

```json
{
  "detail": "Three maps are already being built. Wait until one finishes."
}
```

</details>

<details><summary>422 not a number</summary>

```json
{
  "detail": [
    {
      "type": "int_parsing",
      "loc": [
        "path",
        "sample_id"
      ],
      "msg": "Input should be a valid integer, unable to parse string as an integer",
      "input": "abc"
    }
  ]
}
```

</details>

## Service

Liveness for the container health check and the monitoring.

### `GET /api/health`

**Health** · `health`

Liveness for the container health check: the API answers and the database is reachable.

Not logged and not counted in the request metrics; a failure answers 500.

Access: open: no credentials.

| Status | Meaning | Body |
| --- | --- | --- |
| 200 | Successful Response | [`Health`](#health) (`application/json`) |

<details><summary>200</summary>

```json
{
  "status": "ok"
}
```

</details>

## Data models

### Body_create_job

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `bundle` | string | yes | The capture as one zip: `video.mp4`, `poses.json`, `metadata.json` and `depth/index.json` with its depth frames, at the root or in one folder; up to 400 MB. |
| `terms` | string \| null | no | The version (date) of the capture terms the user accepted: own place or the owner's permission, no people, documents or screens in the frame. Kept with the capture as the record of that consent. |

### BundleProblem

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `message` | string | yes | What is wrong, for the user |
| `missing` | array of string | yes | Missing parts: `video`, `camera poses`, `metadata`, `LiDAR depth` |

### BundleRejected

A capture bundle that is not a zip or lacks parts.

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `detail` | [`BundleProblem`](#bundleproblem) | yes |  |

### Computer

A browser signed in to the phone's maps.

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `id` | integer | yes | Id for `DELETE /api/computers/{computer_id}` |
| `browser` | string \| null | no | Browser and system |
| `connected_at` | string (date-time) | yes | When the phone approved it (UTC) |
| `expires_at` | string (date-time) | yes | When its session ends by itself: after 7 days |

Example:

```json
{
  "browser": "Chrome on macOS",
  "connected_at": "2026-11-19T10:00:30Z",
  "expires_at": "2026-11-26T10:00:30Z",
  "id": 12
}
```

### DeviceKey

The phone's credential, shown once.

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `device_key` | string | yes | 43 URL-safe characters; send as `Authorization: Bearer <device key>` |

Example:

```json
{
  "device_key": "q8VZ3n0bA1xW7cT5mR2kLp9sYd4fHj6uEgNo-_iQtKc"
}
```

### HTTPValidationError

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `detail` | array of [`ValidationError`](#validationerror) | no |  |

### Health

The service answers and its database is reachable.

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `status` | `"ok"` | yes | Always `ok`; any failure answers 500 instead |

Example:

```json
{
  "status": "ok"
}
```

### Job

A capture sent for building and its result.

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `id` | string | yes | `job_` and 12 hex digits |
| `label` | string \| null | no | Name of a sample capture; else null |
| `status` | `"queued"` \| `"running"` \| `"success"` \| `"fail"` | yes | `queued` → `running` → `success` or `fail`. A fail is final unless the service itself failed: then sending the same capture again queues this job again |
| `method` | string \| null | no | How the geometry was reconstructed |
| `reason` | string \| null | no | Why it failed and what to do, for the user; null otherwise |
| `metrics` | [`Metrics`](#metrics) \| null | no | Present for a success |
| `created_at` | string (date-time) | yes | When the capture was received (UTC) |
| `finished_at` | string (date-time) \| null | no | When the build ended; null while queued or running |

Example:

```json
{
  "created_at": "2026-11-15T11:14:27.964910Z",
  "finished_at": "2026-11-15T11:14:38.995675Z",
  "id": "job_4fb128116144",
  "label": "S1 · Pillow on a sofa",
  "method": "metric_depth_fusion",
  "metrics": {
    "collision_bytes": 47404,
    "collision_triangles": 2557,
    "coverage": 0.95,
    "frame_count": 48,
    "height_m": 0.228,
    "map_bytes": 211184,
    "visual_triangles": 10298,
    "warnings": [],
    "zone_m": [
      0.8,
      0.8
    ]
  },
  "status": "success"
}
```

### Metrics

What the build produced; only a successful job has them.

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `visual_triangles` | integer | yes | Triangles of `map.glb`, at most 50 000 |
| `collision_triangles` | integer | yes | Triangles of `collision.glb` |
| `map_bytes` | integer | yes | Size of `map.glb` in bytes, at most 25 MB |
| `collision_bytes` | integer | yes | Size of `collision.glb` in bytes, at most 8 MB |
| `zone_m` | [number, number] | yes | Width and depth of the map zone, meters |
| `height_m` | number | yes | Height of the geometry in the zone, meters |
| `coverage` | number \| null | no | Share of the recording the used frames cover, 0 to 1 |
| `frame_count` | integer \| null | no | Video frames used for the map |
| `warnings` | array of string | no | Quality notes that did not fail it |

Example:

```json
{
  "collision_bytes": 47404,
  "collision_triangles": 2557,
  "coverage": 0.95,
  "frame_count": 48,
  "height_m": 0.228,
  "map_bytes": 211184,
  "visual_triangles": 10298,
  "warnings": [],
  "zone_m": [
    0.8,
    0.8
  ]
}
```

### Pairing

What the login page shows: the QR code text and the code to type instead.

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `qr` | string | yes | Text of the QR code; the phone app scans it |
| `code` | string | yes | The same pairing as 8 letters and digits, to type |
| `expires_at` | string (date-time) | yes | 2 minutes after the start (UTC) |

Example:

```json
{
  "code": "KQ7P-4XHM",
  "expires_at": "2026-11-19T10:02:00Z",
  "qr": "nvcmaps://pair?s=Xk3vL9pQ2mN7rT1wY5zA8bC4dE6fG0hJ-u2Wq7Rs1Ke"
}
```

### PairingKey

What the phone app read: the QR code text or the typed code (exactly one).

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `qr` | string \| null | no | Text of the scanned QR code |
| `code` | string \| null | no | The typed code, with or without the dash |

Example:

```json
{
  "code": "KQ7P-4XHM"
}
```

### PairingRequest

The computer that waits for approval, as the phone shows it before the user agrees.

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `browser` | string | yes | Browser and system, from its User-Agent |
| `requested_at` | string (date-time) | yes | When the login page asked (UTC) |

Example:

```json
{
  "browser": "Chrome on macOS",
  "requested_at": "2026-11-19T10:00:00Z"
}
```

### PairingStatus

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `status` | `"pending"` \| `"expired"` \| `"connected"` | yes | `pending` — not approved yet; `connected` — signed in; `expired` — start again |

Example:

```json
{
  "status": "connected"
}
```

### Problem

Every error answer: what happened and what to do, for the user.

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `detail` | string | yes | The message, in English |

Example:

```json
{
  "detail": "This map was not found."
}
```

### RedeemLink

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `token` | string | yes | The token from the link `/auth/<token>` |

Example:

```json
{
  "token": "Zr4m8QxN1vB6tY3kP0wL7cS9dF2gH5jA-_eUoIiRnTs"
}
```

### SampleCapture

A capture recorded with the phone app that a reviewer can build in their workspace.

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `id` | integer | yes | Id for `POST /api/samples/{sample_id}/build` |
| `label` | string | yes | Short name |
| `note` | string \| null | no | What it shows and what to expect |
| `duration_sec` | number \| null | no | Length of the video, seconds |
| `depth_frames` | integer | yes | LiDAR depth frames in the capture |
| `size_bytes` | integer | yes | Size of the capture zip |
| `job_id` | string \| null | no | The reviewer's job built from it, if they started one |

Example:

```json
{
  "depth_frames": 302,
  "duration_sec": 30.0,
  "id": 7,
  "label": "S1 · Pillow on a sofa",
  "note": "Recorded with the app: 30 s around an 80 × 80 cm zone with LiDAR depth. The service builds a walkable map.",
  "size_bytes": 95082614
}
```

### Session

Who the caller is.

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `kind` | `"device"` \| `"reference"` \| `"guest"` | yes | `device` — a phone's maps; `reference` — the team's reference workspace; `guest` — a reviewer workspace |
| `can_upload` | boolean | yes | Whether this caller may send captures |

Example:

```json
{
  "can_upload": true,
  "kind": "device"
}
```

### ValidationError

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `loc` | array of string \| integer | yes |  |
| `msg` | string | yes |  |
| `type` | string | yes |  |
| `input` | any | no |  |
| `ctx` | object | no |  |
