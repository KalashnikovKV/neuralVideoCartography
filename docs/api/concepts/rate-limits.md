# Rate limits and size limits

The service limits how often a caller may do the calls that create something or that could be
used to guess a secret. Reading calls are not limited. When a limit is reached the answer is
`429` with `{"detail": "Too many requests. Try again in a few minutes."}`.

## Buckets

Defined in `LIMITS` in `src/nvc/service/api/context.py`. Each is a sliding window: a call counts
for the length of the window after it is made.

| Bucket | Requests | Window | Keyed by | Counts these calls |
| ------ | -------- | ------ | -------- | ------------------ |
| `devices` | 10 | 1 hour | client address | `POST /api/devices` |
| `redeem` | 30 | 10 minutes | client address | `POST /api/auth/redeem` and `GET /t/{token}` together |
| `pairings` | 40 | 1 hour | client address | `POST /api/pairings` (the login page asks for a new QR code every 2 minutes while it is open) |
| `pairing-checks` | 20 | 10 minutes | the phone's owner | `POST /api/pairings/inspect` and `POST /api/pairings/approve` together |
| `uploads` | 20 | 1 hour | the caller's owner | `POST /api/jobs` and `POST /api/samples/{sample_id}/build` together |
| `deletions` | 60 | 1 hour | the phone's owner | `DELETE /api/jobs/{job_id}` |

Notes:

- **Client address.** The address of the client as seen by the API. Behind nginx it is taken from
  `X-Forwarded-For` (`NVC_FORWARDED_ALLOW_IPS`). An IPv6 client owns a whole `/64`, so the `/64`
  is the key.
- **Owner.** For the phone it is its identity; a browser signed in through that phone shares the
  phone's bucket. A reviewer workspace has its own owner.
- **`uploads` counts every call that reaches the check**, also an upload that turns out to be a
  repeat (200) or is refused by the quota of maps in progress. The check for a caller that may
  not upload (`403`) comes first and is not counted. So do a `413` for a declared size over the limit and a `503` while 8 uploads are being received.
- **Not limited:** all `GET /api/...` calls, `GET /api/session`, `DELETE /api/session`,
  `GET /api/computers`, `DELETE /api/computers/{id}`.
- `POST /api/pairings/claim` is not rate limited and declares no `429`. The client polls it
  every 2 seconds.

## Shared or per process

`rate_limits()` builds the limiters. With Redis configured (`NVC_REDIS_URL`) the counters live in
Redis (keys `nvc:limit:<bucket>:<key>`), updated by one atomic script, so every API process counts
the same calls. Without Redis, or while Redis cannot be reached, each process counts its own calls
in memory: a limit is never lifted because the cache is down, but with several API processes
the effective limit is multiplied by their number. The compose stack uses Redis.

## Quota of maps in progress

An owner may have at most three jobs `queued` or `running` (`MAX_ACTIVE_JOBS = 3` in
`domain/jobs.py`). A fourth upload or sample build answers `429` with
`"Three maps are already being built. Wait until one finishes."` The two `429` cases have
different texts, so a client can tell them apart (the quota text is the `busy` example, the rate
limit text is `rate_limit`).

The quota is checked after the capture is known, and again under a lock on the owner row when
the job is added, so two uploads that arrive together cannot both pass. The same capture sent
again returns its job (`200`) even at the quota, as does a repeat of a sample that was built
before.

## Uploads received at once

The service receives at most 8 captures at the same time (`MAX_CONCURRENT_UPLOADS` in
`security.py`): each takes up to 400 MB of disk until the route has it. A ninth `POST /api/jobs`
answers `503` with `"The service is busy receiving other captures. Try again in a minute."` The
answer comes before the uploads rate limit, so it does not use up one of the 20 uploads an hour,
and neither does a `413`. Wait a minute and send the same capture again.

## Size limits

| Limit | Value | Where | Answer |
| ----- | ----- | ----- | ------ |
| Capture zip | 400 MB (`max_upload_bytes`) | The guard checks `Content-Length` and counts a streamed body (the multipart envelope gets 1 MB extra); the service stops reading at 400 MB. nginx allows 401 MB on `/api/jobs` | `413` `The capture file is larger than 400 MB.` |
| Every other body | 64 KB | The guard; nginx 64 KB | `413` `The request is too large.` |

## How to back off on 429

The answer has no `Retry-After` header. The windows slide, so a slot opens when the oldest call
leaves the window.

1. Stop sending calls of that kind. Do not retry in a tight loop: every refused call is a request
   to the service, though not counted again in the bucket.
2. Read the text. For `"Three maps are already being built..."` poll your jobs
   (`GET /api/jobs`) and retry when one has reached `success` or `fail`.
3. For `"Too many requests..."` wait, then retry with exponential backoff: for example 30 s, 1
   min, 2 min, 4 min, with a random jitter, up to the window of the bucket.
4. Show the text to the user. It is written for them.
5. Fix the cause: registering a device on every start (`devices`), asking for a new QR code in a
   loop (`pairings`), guessing codes (`pairing-checks`), or uploading the same capture again and
   again (`uploads`; one upload is enough, see [idempotency.md](idempotency.md)).

Metrics: the service counts refusals in `RATE_LIMITED` by bucket (`src/nvc/service/metrics.py`).
