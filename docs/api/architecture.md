# Architecture of the API

How the NVC Maps API fits into the service around it. The per-endpoint reference is in
[reference/endpoints.md](reference/endpoints.md); the design of the service itself is in
[../backend.md](../backend.md) and the pipeline sections of the [README](../../README.md#pipeline).

## System context

Two clients call the API. The API never builds a map itself: it stores the capture, queues a
job, and a worker builds it.

```mermaid
flowchart TB
  phone["Phone app<br/>device key, Bearer token"] -->|HTTPS| nginx["nginx (web client image)"]
  browser["Browser client<br/>session cookie"] -->|HTTPS| nginx
  reviewer["Reviewer<br/>link /t/token"] -->|HTTPS| nginx
  nginx -->|"/api/, /t/ with X-Request-ID"| api["API (FastAPI)"]
  api --> pg[("PostgreSQL")]
  api --> store[("Object storage volume")]
  api <-->|"device keys, job lists, rate limits"| redis[("Redis")]
  api -->|"publish job id"| mq[["RabbitMQ queue builds"]]
  mq -->|"job id"| worker["Worker"]
  worker --> pg
  worker --> store
  worker -->|"job lists changed"| redis
  prom["Prometheus"] -.->|"/metrics"| api
  prom -.-> worker
```

| Part | Role for the API |
| ---- | ---------------- |
| Phone app | Registers, uploads captures, approves browser sign-ins, lists its computers |
| Browser client | Signs in by QR code, one-time link or reviewer link; lists jobs, downloads package files |
| nginx | The only public port of the local stack (behind Caddy with HTTPS on the Azure server); forwards `/api/` and `/t/` to the API; allows 401 MB bodies for `POST /api/jobs` and 64 KB elsewhere |
| API | Checks who calls, applies rules, writes rows, hands job ids to the queue |
| Worker | Takes a job id, builds the package in a child process, writes the result and the status |
| PostgreSQL | Source of truth: owners, links, sessions, pairings, captures, jobs, files |
| RabbitMQ | Queue `builds`: messages carry only a job id |
| Redis | Cache of device keys and job lists; rate limit counters shared by API processes. Optional |
| Object storage volume | Capture zips and package files, under `captures/` and `packages/` |
| Prometheus | Scrapes `/metrics` of the API and the worker (not routed by nginx) |

## Components

The API is three layers; each calls only the one below.

```mermaid
flowchart LR
  mw["Middleware<br/>RequestContext, Guard, SecurityHeaders"] --> routes["api/routes<br/>devices, pairings, auth, jobs, samples"]
  routes --> ctx["api/context<br/>caller, phone, throttle, cookies"]
  routes --> domain["domain<br/>access, pairing, jobs, retention"]
  ctx --> domain
  domain --> repos["repositories<br/>owners, links, pairings, jobs"]
  repos --> pg[("PostgreSQL")]
  domain --> store["storage"]
  domain --> queue["queue (RabbitMQ)"]
  domain --> cache["cache (Redis)"]
  ctx --> limits["security: rate limiters"]
  limits --> cache
  errors["api/errors<br/>DomainError to status"] -.-> routes
```

## Request lifecycle

Every request passes the middleware in this order. The first one is the outermost.

```mermaid
flowchart TB
  req["Request"] --> rc["RequestContext<br/>request id, log line, JSON 500"]
  rc --> sec
  guard["GuardMiddleware<br/>POST, PUT, PATCH, DELETE only"]
  sec["SecurityHeaders<br/>adds headers to every answer"] --> guard
  guard -->|"Origin differs: 403<br/>upload without credentials: 401<br/>declared size too large: 413<br/>8 uploads in progress: 503<br/>caller 401, not a phone 403, rate limit 429"| out["Answer"]
  guard --> route["Route"]
  route --> dep["Dependency caller or phone<br/>device key or session, else 401 or 403"]
  dep --> thr["throttle: rate limit bucket, else 429"]
  thr --> dom["Domain service<br/>rules, raises DomainError"]
  dom --> repo["Repositories and models<br/>one transaction per unit"]
  dom -->|"DomainError"| eh["Exception handler<br/>status table, detail JSON"]
  repo --> ans["Answer model"]
  eh --> out
  ans --> out
```

| Step | What happens | Where |
| ---- | ------------ | ----- |
| `RequestContext` | Takes `X-Request-ID` from the request if it looks like an id (8 to 128 characters of letters, digits, `.`, `_`, `-`), else makes one; returns it in every answer; writes one JSON log line; turns an unhandled exception into a `500` with `{"detail": ...}` | `src/nvc/service/logs.py` |
| `GuardMiddleware` | Only for unsafe methods. Refuses, in this order: an `Origin` that is not the service's own (`403`); an upload with neither a Bearer header nor a session cookie (`401`); a declared length over the limit (`413`); an upload when 8 are already being received (`503`). For `POST /api/jobs` it then runs the admission before the body is read: the caller lookup (`401`), the phone-only permission (`403`) and the uploads rate limit of 20 an hour (`429`). Any other body is counted as it arrives against 64 KB (`413`) | `src/nvc/service/security.py` |
| `SecurityHeadersMiddleware` | Adds `X-Content-Type-Options`, `Referrer-Policy`, `X-Frame-Options`, `Cross-Origin-Opener-Policy`, `Permissions-Policy`, a CSP (not under `/api/docs`) and HSTS on HTTPS | `src/nvc/service/security.py` |
| Route | Reads the request, calls the dependency and the domain, shapes the answer | `src/nvc/service/api/routes/` |
| `caller` or `phone` | `caller` accepts a device key or a session cookie (`__Host-nvc_session` over HTTPS, `nvc_session` over plain HTTP; a plain `nvc_session` is still believed over HTTPS for a session opened before 2026-12-05); `phone` accepts only a device key and answers 403 to a session. Device keys are looked up through Redis for an hour; sessions are always read from the database | `src/nvc/service/api/context.py`, `domain/access.py` |
| `throttle` | Counts the call in a rate limit bucket; refuses with 429 | `api/context.py`, `security.py` |
| Domain | Rules (quota of three maps in progress, deduplication, ownership); raises a `DomainError` | `src/nvc/service/domain/` |
| Repositories | Every query; one transaction per unit of work | `src/nvc/service/repositories/` |
| Exception handler | One table from `DomainError` class to status; body `{"detail": ...}` | `src/nvc/service/api/errors.py` |

The guard sits inside `SecurityHeaders` and `RequestContext`, so an answer that the guard itself
refuses carries the security headers and `X-Request-ID` like every other answer.

For an upload the guard has already done the caller lookup, the permission check and the rate
limit when the route starts; the route looks the caller up again to know the owner and checks the permission again. The cap of
three active builds is checked after the capture is known (below).

## Sequence 1: upload and build of a capture

```mermaid
sequenceDiagram
  participant P as Phone
  participant G as Guard
  participant A as API route
  participant D as JobService
  participant DB as PostgreSQL
  participant S as Object storage
  participant Q as RabbitMQ
  participant W as Worker
  P->>G: POST /api/jobs, Bearer key, multipart bundle
  G->>G: Origin, credentials, declared size, 8 uploads at once
  G->>G: admission: caller, phone only, rate limit
  G->>A: the body is read from here
  A->>A: caller: device key to owner
  A->>D: upload(owner, stream)
  D->>D: write to a temp file, SHA-256, check the zip parts
  D->>DB: latest job with this hash?
  alt not seen before
    D->>DB: count queued or running jobs (max 3)
    D->>S: store the zip
    D->>DB: insert capture and job queued, commit
    D->>Q: publish job id
    A-->>P: 201 Job (queued)
  else seen, failed by the service itself
    D->>S: store the zip again
    D->>DB: queue the same job again, commit
    D->>Q: publish job id
    A-->>P: 201 Job (queued again)
  else seen before
    A-->>P: 200 Job (existing)
  end
  Q->>W: job id
  W->>DB: claim: queued to running
  W->>S: fetch zip
  W->>W: build in a child process
  W->>S: store package files
  W->>DB: metrics, files, status success or fail
  W->>Q: ack
  loop every 5 s while a job is in progress
    P->>A: GET /api/jobs
    A-->>P: 200 Job list (statuses)
  end
  Note over P,A: A signed-in browser of the same owner polls GET /api/jobs/job_id every 3 s<br/>and downloads GET /api/jobs/job_id/files/package.zip
```

## Sequence 2: QR sign-in of a browser

Told step by step with `curl` in [guides/browser-sign-in.md](guides/browser-sign-in.md).

```mermaid
sequenceDiagram
  participant B as Browser
  participant A as API
  participant DB as PostgreSQL
  participant P as Phone app
  B->>A: POST /api/pairings
  A->>DB: store three hashes: browser, scan, code
  A-->>B: 201 qr and code, Set-Cookie nvc_pairing
  B->>B: show the QR code and the code
  loop every 2 s
    B->>A: POST /api/pairings/claim (cookie)
    A-->>B: pending
  end
  P->>A: POST /api/pairings/inspect (Bearer, qr or code)
  A-->>P: 200 browser name, requested_at
  P->>A: POST /api/pairings/approve
  A->>DB: pairing now belongs to the phone's owner
  A-->>P: 204
  B->>A: POST /api/pairings/claim (cookie)
  A->>DB: delete pairing, add link and session
  A-->>B: connected, Set-Cookie nvc_session
  B->>A: GET /api/session
  A-->>B: 200 kind device
```

## Sequence 3: reviewer link

```mermaid
sequenceDiagram
  participant T as Service team
  participant C as nvc-service CLI
  participant R as Reviewer browser
  participant A as API
  participant DB as PostgreSQL
  T->>C: nvc-service test-link
  C->>DB: new test link, the old one and reviewer sessions end
  C-->>T: prints PUBLIC_URL/t/token
  T-->>R: sends the link
  R->>A: GET /t/token
  alt browser already has a live session
    A-->>R: 303 to /maps, session kept
  else the link is live
    A->>DB: new guest workspace, link and session
    A-->>R: 303 to /maps, Set-Cookie nvc_session
  else revoked
    A-->>R: 303 to /login?link=expired
  end
  R->>A: GET /api/samples
  A-->>R: 200 sample captures
  R->>A: POST /api/samples/id/build
  A-->>R: 201 Job (200 if built before)
```

## Job states

```mermaid
stateDiagram-v2
  [*] --> queued: upload accepted
  queued --> running: worker claims the job
  running --> success: package built and passes the checks
  running --> fail: capture rejected, over budget, timeout or service error
  running --> queued: stale job of a dead worker, first attempt
  running --> running: broker redelivers after a worker died, built once more
  running --> fail: used up 2 attempts
  fail --> queued: same bundle sent again after a service error
  success --> [*]
  fail --> [*]: capture fault is final, a new capture is needed
```

| Transition | Cause |
| ---------- | ----- |
| `queued` to `running` | The worker takes the id from the queue and claims the job with a conditional update; a duplicate or late message finds nothing to claim and is skipped |
| `running` to `success` or `fail` | Outcome recorded in one transaction; the message is acknowledged after that |
| Redelivery | A worker that dies before the acknowledgement leaves its message to the broker, which gives it to the next worker. A job built twice without success fails ("worker stopped during the build twice") |
| Stale job | Every 60 seconds a worker looks for jobs left `running` for more than 30 minutes (`stale_job_sec`) and queues them again, or fails them after 2 attempts |
| Lost message | When the queue is empty, the worker publishes the ids of jobs that are still `queued` in the database again (the broker was down when the API published) |
| `fail` to `queued` | Only when the failure was the service's (fault `service`) and the owner sends the same bundle again: [concepts/idempotency.md](concepts/idempotency.md) |

A `fail` whose fault is the capture (for example broken camera poses) keeps its `reason` text;
the user has to record the place again.

## Cross-service contract

The API and the worker are separate processes that never call each other. They agree on two
things:

| Contract | Content |
| -------- | ------- |
| Queue `builds` | A durable queue. A message is the job id as text (`job_` and 12 hex digits). Persistent, published with confirms after the job row is committed. The worker takes one at a time and acknowledges after the outcome is stored |
| `jobs` table | The status (`queued`, `running`, `success`, `fail`), the failure code and the files. The status is the truth; a message only says "this job may be waiting", so a duplicate message is harmless |
| Object storage keys | The API writes `captures/<job_id>.zip`; the worker writes `packages/<job_id>/<file>` |
| Redis version keys | The worker bumps the owner's job list version when a job changes, so the API's cached `GET /api/jobs` is read again |

## Dependency map

Which module calls which service.

| Module | Calls | For |
| ------ | ----- | --- |
| `api/routes/devices.py` | `domain/access`, `api/context` (throttle) | Register a phone |
| `api/routes/pairings.py` | `domain/pairing`, `api/context` (throttle, `phone`) | QR sign-in, computers |
| `api/routes/auth.py` | `domain/access`, `domain/pairing` (`describe_browser`), `repositories` (`ping`) | One-time links, reviewer link, session, health |
| `api/routes/jobs.py` | `domain/jobs` (`JobService`), `cache` (`JobLists`), `storage` | Upload, lists, one job, files |
| `api/routes/samples.py` | `domain/jobs` | List and build samples |
| `api/context.py` | `domain/access`, `security` (rate limiters), `cache` (`DeviceKeys`) | Who is calling, limits, cookies |
| `domain/access.py` | `repositories` (owners, links, sessions), `cache` (`DeviceKeys`) | Device keys, links, sessions |
| `domain/pairing.py` | `repositories` (pairings, links, sessions) | Pairing secrets and codes |
| `domain/jobs.py` | `repositories` (jobs, owners), `storage`, `queue`, `cache` (`JobLists`), `bundle` | Upload rules, quota, samples, files |
| `domain/retention.py` | `repositories` (retention, sessions, links, pairings), `storage` | Daily purge |
| `security.py` | `cache` (`warn_down`), Redis | Guard, headers, rate limiters |
| `logs.py` | `metrics` | Request id, log, metrics |
| `worker.py` | `queue` (consumer), `repositories`, `storage`, `cache`, `bundle`, `build_job` (child process), `domain/retention` | Build, recover, purge |
| `cli.py` | `domain/access`, `repositories`, `queue`, `apidoc` | `nvc-service` commands (links, references, `api-docs`) |
