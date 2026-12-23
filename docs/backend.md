# Criterion: Back-end

The job service of NVC Maps. A phone sends a capture of a place (video, camera poses, LiDAR
depth); the service queues it, a worker builds a game map package from it, and the phone and a
signed-in computer read the result. The pipeline that turns a capture into a map is the rest of
this repository (`src/nvc/`); this document is about the service around it (`src/nvc/service/`).

## Architecture Decision Record

### Status

**Status:** Accepted

**Date:** 2026-11-18

### Context

A build takes seconds to minutes of CPU and up to 6 GB of memory, and it decodes a video that a
stranger uploaded. Users have no accounts: a phone is the only identity, and a computer signs in
by being approved on that phone. So the service has to:

- accept uploads of up to 400 MB and answer at once, while the build runs elsewhere;
- keep a build from taking the API down, and a malicious video from reaching the database;
- know who is calling without passwords, and never show one owner's maps to another;
- keep personal data only as long as it promised (90 days, reviewer workspaces 7 days).

### Decision

A FastAPI service in three layers with PostgreSQL behind SQLAlchemy 2.0 ORM, and a separate
worker process that takes jobs from RabbitMQ and runs each build in a child process with a time
and memory limit. Redis caches what is polled every few seconds and holds the rate limits that
all API processes share. Prometheus collects the metrics of the API, the worker and the broker,
Grafana shows them, Alertmanager groups the alerts (and can send them to Telegram when a bot is
set up). Every part is its own container
(`compose.yaml`).

### Alternatives Considered

| Alternative                          | Pros                                       | Cons                                                                        | Why Not Chosen                                                            |
| ------------------------------------ | ------------------------------------------ | --------------------------------------------------------------------------- | ------------------------------------------------------------------------- |
| Django + Django REST framework       | Admin panel, ORM and auth out of the box   | Accounts and admin are not needed; heavier; no typed OpenAPI by default      | No users and no admin panel by design; FastAPI types the API from code   |
| Builds inside the API process        | One process, simplest                      | A crash or a 6 GB build takes the API down; a slow build blocks requests     | Builds are isolated in a worker and a child process                        |
| Queue table in PostgreSQL            | No extra service; one transaction          | The worker polls; a dead worker's job waits for a timeout to be found        | RabbitMQ pushes jobs and gives a dead worker's job back at once          |
| Celery on top of RabbitMQ            | Retries, scheduling, task routing          | A framework for one queue with one kind of task; its own worker model        | Plain `pika` with prefetch 1 and manual ack covers the one queue         |
| Kafka for the queue                  | Replayable log, very high throughput       | A log, not a work queue: no per-message ack, heavy to run                    | A few builds an hour need a work queue, not a log                         |
| SQLAlchemy Core only                 | Close to SQL, no identity map              | Queries spread over routes; no entities to name the domain                   | ORM entities plus repositories keep every query in one layer             |
| Passwords and e-mail accounts        | Familiar                                   | Personal data, password storage, e-mail delivery, account recovery          | The phone is the key: device key, QR pairing, no password anywhere        |

### Consequences

**Positive:**

- The API stays responsive during builds; a build that crashes or runs out of memory fails its
  job, not the service. The child process gets no database settings, and runs with two malloc
  arenas: one arena per thread would reserve 64 MB of address space each and, on a machine with
  many cores, fill the memory limit before the build used it.
- Routes contain no SQL, no rules and no transactions: a rule changes in `domain/`, a query in
  `repositories/`; the domain services open the units of work.
- The OpenAPI document is generated from the code; the browser client generates its types from it.
- Tests run against a real PostgreSQL with the real roles, triggers and views (304 tests,
  about 88 % coverage).

**Negative:**

- One worker builds one job at a time; more throughput needs more worker containers (they
  share the queue as competing consumers).
- Three more services to run (RabbitMQ, Redis, the monitoring trio); the service still works
  when Redis is down, only slower.

**Neutral:**

- The schema is owned by SQL migrations, not by the ORM: the entities are mapped onto table
  definitions that a test compares with the migrated database.

## Implementation Details

### Project Structure

```text
src/nvc/service/
├── api/                    presentation: HTTP in, HTTP out
│   ├── __init__.py         create_app: the composition root, middleware, routers
│   ├── context.py          AppContext (services), caller (who is calling), rate limits, cookies
│   ├── errors.py           domain errors → status codes, in one table
│   └── routes/             devices, pairings, auth, jobs, samples, health, web — one module per resource
├── domain/                 business rules: no HTTP, no SQL; the services own the units of work
│   ├── access.py           AccessService: device keys, links, sessions, reviewer workspaces, Caller
│   ├── pairing.py          PairingService: connecting a computer by QR code or typed code
│   ├── jobs.py             JobService: uploads, the cap of active builds, samples, package files
│   ├── builds.py           how a build ends: reason codes, quality refusals, attempts, metrics
│   ├── retention.py        what the retention purge, erasure requests and the phone delete
│   └── errors.py           Invalid, NotSignedIn, NotAllowed, NotFound, NotReady, Gone, TooLarge, TooMany
├── repositories/           data access: every query of the service
│   ├── owners.py, links.py, pairings.py, jobs.py, erasure.py, retention.py
│   └── __init__.py         units_of_work(engine): ORM sessions, one transaction per unit
├── models.py               ORM entities mapped onto the tables of db.py
├── db.py                   table definitions, engine, ids and token hashing
├── worker.py               the build worker: the build process, the consumer loop, the schedule
├── build_job.py            the child process of one build: memory limit, pipeline, outcome.json
├── queue.py                the build queue in RabbitMQ: publisher and the worker's consumer
├── cache.py                Redis cache: device keys, job lists (versioned), fallback to the database
├── metrics.py              Prometheus metrics of the API and the worker
├── security.py             body limits, Origin check, security headers, rate limiters (memory, Redis)
├── logs.py                 JSON logs, request ids, request metrics, the JSON 500 for unexpected errors
├── storage.py              LocalStore: objects written beside their keys and renamed in, links
├── bundle.py, settings.py, migrate.py, schemas.py
└── cli.py                  nvc-service: api, worker, migrate, links, references, purge, erasure
src/nvc/errors.py           CaptureError: the pipeline's rejections, each with its reason code
src/nvc/checksum.py         SHA-256 of files and streams in 1 MB chunks (service and pipeline)
src/nvc/export/capture_frame.py  the capture photo (frame.jpg) and its camera in map coordinates
db/                         migrations (plain SQL), roles, seed data — see docs/database.md
deploy/monitoring/          Prometheus scrape config and alert rules (with unit tests),
                            Alertmanager (optional Telegram), Grafana datasource, dashboard
```

### Architecture

Layers depend only downwards:

```mermaid
flowchart LR
  routes["api/routes"] --> domain["domain"] --> repositories["repositories"] --> models["models + db"]
  routes -. "errors.py maps" .-> errors["domain/errors"]
  worker["worker / cli"] --> domain
  worker --> repositories
```

The system at run time:

```mermaid
flowchart TB
  phone["Phone app"] -->|"HTTPS, device key"| nginx["nginx (nvc-walk image)"]
  browser["Browser client"] -->|"HTTPS, session cookie"| nginx
  nginx -->|"/api, /t/ + X-Request-ID"| api["API (FastAPI, uvicorn)"]
  api --> pg[("PostgreSQL 17")]
  api --> store[("Object store volume")]
  api -->|"device keys, job lists, rate limits"| redis[("Redis")]
  api -->|"publish job id after commit"| mq[["RabbitMQ: builds"]]
  mq -->|"prefetch 1, ack after the outcome"| worker["Worker"]
  worker -->|"claim: conditional UPDATE"| pg
  worker -->|"job lists changed"| redis
  worker --> store
  worker -->|"time and memory limit, no NVC_* settings"| child["Build process (pipeline)"]
  prom["Prometheus"] -.->|"/metrics"| api
  prom -.-> worker
  prom -.-> mq
  prom --> am["Alertmanager"] -.->|"Telegram, if set up"| oncall(["On call"])
  grafana["Grafana"] --> prom
```

A job's way through the queue:

```mermaid
sequenceDiagram
  participant P as Phone
  participant A as API
  participant DB as PostgreSQL
  participant Q as RabbitMQ
  participant W as Worker
  P->>A: POST /api/jobs (zip)
  A->>DB: insert capture + job (queued), commit
  A->>Q: publish job id (persistent, confirmed)
  A-->>P: 201 job (queued)
  Q->>W: job id
  W->>DB: claim: queued → running
  W->>W: build in a child process
  W->>DB: metrics, files, status success / fail
  W->>Q: ack
  Note over Q,W: worker dies before the ack → the broker gives the job id to the next worker
```

### SOLID in this code

| Principle             | Where                                                                                                                               |
| --------------------- | ----------------------------------------------------------------------------------------------------------------------------------- |
| Single responsibility | A route module per resource; a domain module per concern; a repository per aggregate; `logs.py` only logs, `security.py` only guards; `worker.py` runs builds, `domain/builds.py` judges them |
| Open/closed           | A new failure kind is one class in `domain/errors.py` and one line in `api/errors.py`; a new resource is one router module          |
| Liskov substitution   | Any object with the methods of `LocalStore` (incoming, adopt, put, copy, path, delete_prefix) can replace it; the worker takes any `Builder` |
| Interface segregation | `Owners`, `Links`, `BrowserSessions`, `Pairings`, `Jobs` instead of one data-access class with every query                          |
| Dependency inversion  | `create_app` builds the unit-of-work factory, the store and the services (`AccessService`, `PairingService`, `JobService`) and hands them in; the worker receives its builder |

### Patterns

| Pattern                 | Where and why                                                                                        |
| ----------------------- | ---------------------------------------------------------------------------------------------------- |
| Layered architecture    | `api` → `domain` → `repositories` → `models`                                                          |
| Repository              | `repositories/`: the only code with queries                                                           |
| Unit of work            | `units_of_work(engine).begin()`: one ORM session, one transaction, committed or rolled back as a whole; opened by the domain services, never by a route |
| Composition root        | `create_app` wires every dependency in one place                                                      |
| Middleware chain        | Request context → guard (Origin, size, upload admitted before its body) → security headers → routes   |
| Competing consumers     | Workers share the `builds` queue; prefetch 1, ack after the outcome is recorded                      |
| Idempotent consumer     | A job is claimed with a conditional update: a duplicate or late message is skipped; a job still running is taken again only once it is stale |
| Reconciliation          | Queued jobs without a message (broker was down) are published again when the queue is empty           |
| Cache-aside, versioned  | Job lists cached per owner; any change bumps the owner's version instead of hunting keys to delete     |
| Graceful degradation    | Redis down: reads go to the database, rate limits are counted per process; broker down: jobs wait     |
| Process isolation       | Each build in a child process with `RLIMIT_AS` (set by the child before the pipeline loads), a timeout and a clean environment (`MALLOC_ARENA_MAX=2`) |

### API

The contract is OpenAPI 3.1, generated from the routes and `schemas.py`. It is served at
`/api/docs` when the API runs with `NVC_API_DOCS=1`, and exported with `nvc-service openapi`
(the browser client keeps a copy in `nvc-walk/openapi/nvc-service.json`).

| Method and path                         | Who                     | What                                                |
| --------------------------------------- | ----------------------- | --------------------------------------------------- |
| `POST /api/devices`                     | phone app, first start  | Register, get the device key once                   |
| `POST /api/pairings`                    | sign-in page            | A QR code and an 8-character code for 2 minutes     |
| `POST /api/pairings/claim`              | sign-in page            | Has the phone approved? Then a session cookie       |
| `POST /api/pairings/inspect`, `approve` | phone app               | Which computer asks; approve it                     |
| `GET /api/computers`, `DELETE …/{id}`   | phone app               | Connected computers; sign one out                   |
| `POST /api/auth/redeem`                 | service team's link     | Trade a one-time link for a session                 |
| `GET /t/{token}`                        | reviewer link           | A fresh reviewer workspace                          |
| `GET`, `DELETE /api/session`            | browser                 | Who is signed in; sign out                          |
| `POST /api/jobs`                        | phone app               | Upload a capture (multipart field `bundle`)         |
| `GET /api/jobs`, `GET /api/jobs/{id}`   | phone, browser          | Jobs of the caller, newest first; one job           |
| `GET /api/jobs/{id}/files/{name}`       | phone, browser          | A file of the package of a successful job           |
| `DELETE /api/jobs/{id}`                 | phone app               | Delete a map with its capture and files             |
| `GET /api/samples`, `POST …/{id}/build` | reviewer                | Sample captures; build one in the workspace         |

Every error answers `{"detail": "words for the user"}` with its status; a rejected bundle
answers `{"detail": {"missing": [...], "message": "..."}}`:

| Status | When                                                                  |
| ------ | --------------------------------------------------------------------- |
| 400    | A bundle without its parts, a malformed code or QR text               |
| 401    | No device key and no live session, or an upload without either (from the guard, before the body) |
| 403    | A cross-site write; a caller of the wrong kind (only a phone uploads; from the guard for an upload) |
| 404    | No such job, file, pairing or sample — or it belongs to someone else  |
| 409    | A file of a job that has not succeeded                                |
| 410    | A one-time link that was used or has expired                          |
| 413    | An upload over 400 MB (the declared size is checked first), any other body over 64 KB |
| 422    | A request that does not match its schema                              |
| 429    | A rate limit, or three builds already queued or running               |
| 500    | Anything unexpected: the same JSON shape, details only in the log     |
| 503    | `POST /api/jobs` while 8 captures are already being received          |

### What happens to an upload

`POST /api/jobs` is admitted by the request guard (`security.py`, `GuardMiddleware`, with
`admit_upload` in `api/__init__.py`) before the body is read. The checks run in this order and the
first that fails answers:

1. Origin of a cross-site write: `403`.
2. A device key or a session cookie is present: otherwise `401` "Sign in to add a capture."
3. The declared `Content-Length` is over the limit: `413`.
4. 8 uploads are already being received: `503` "The service is busy receiving other captures.
   Try again in a minute."
5. Admission: the caller is looked up (`401` when not signed in), must be a phone (`403`), and
   must be under the uploads rate limit of 20 an hour (`429`).

The `413` and the `503` come before the rate limit, so they do not use up one of the 20 uploads.
The guard sits inside `SecurityHeadersMiddleware`, so its refusals carry the security headers.
The cap of three active (queued or running) builds is checked later, once the capture is known:
the same capture sent again returns its job (`200`) even at the cap. A sample whose build the
service failed is built again by `POST /api/samples/{id}/build`, as a capture is by `POST /api/jobs`.

The zip is then read without unpacking it (`bundle.py`): at most 5 000 entries (20 000 raw
entries and a central directory up to 8 MiB are tolerated before the check), 2 GiB unpacked, and
`metadata.json` up to 1 MiB. A file outside the capture (an absolute path or `..`) answers `400`
"The capture has a file that points outside it."; names Python cannot read or an unsupported zip
version answer `400` "This file is not a zip archive.". A `metadata.json` that cannot be read
leaves the duration, size and depth values unknown; it is not an error. The form field `terms`
takes only `YYYY-MM-DD` with the digits 0-9 (`^[0-9]{4}-[0-9]{2}-[0-9]{2}$`).

Cookies: over HTTPS the names are `__Host-nvc_session` and `__Host-nvc_pairing` (Secure,
`Path=/`, no `Domain`); over plain HTTP they are `nvc_session` and `nvc_pairing` (the pairing
cookie has `Path=/api/pairings`). A plain `nvc_session` is still accepted over HTTPS for a session
opened before 2026-12-05 (`PLAIN_SESSIONS_BEFORE` in `api/context.py`); signing out clears both.

### Error handling and logging

- Domain code raises `DomainError` subclasses; `api/errors.py` maps them to status codes.
- `logs.RequestContext`, the outermost middleware, gives each request an id (nginx's
  `$request_id` when present), returns it as `X-Request-ID`, writes one JSON line per request
  (method, path without link tokens, status, duration) and turns any exception no route handled
  into a JSON 500, logging the stack trace with the request id.
- Every log line is one JSON object on stdout; the worker's lines carry the job id, those
  logged inside the build thread included. When a build fails, the last 20 lines its process
  printed are logged with it (`output`); a successful build's output is dropped.

```json
{"time": "2026-11-18T09:57:51.625Z", "level": "info", "logger": "nvc.worker", "message": "job_b1d067db422e success in 8 s", "job_id": "job_b1d067db422e", "status": "success", "duration_ms": 8012}
```

### What the build does to colours: the full-size frames

Depth fusion colours the surface from frames shrunk to the depth size (256 × 192), every frame
counting the same, so a fine pattern smears. After the simplification every vertex of the visual
mesh takes its colour again from the full-size video (`reconstruct/frame_colours.py`;
`colour_from_frames` in `PipelineConfig`, on by default): of the frames that see it, inside the
frame, facing the camera and not blocked by the map itself (Open3D ray casting), the four best,
close, frontal and sharp, are averaged. A frame whose colour of the vertex is far from the median
of the others is left out first: a shoe at the edge of the frame, a strap the fusion lost. A vertex
no frame sees keeps the fusion colour, and the geometry does not change. On a 20 s capture the
step adds about 100 MB of peak memory and a few seconds; it is why the build runs with two malloc
arenas (see the Consequences above).

### What the build adds: the safety square

By default the build adds geometry the sensor did not measure (`safety_square` in
`PipelineConfig`, on by default; `_lay_zone_floor` in `reconstruct/pipeline.py`). It is a 0.80 m
square at floor level under the zone, and the outer rim of the map is dropped straight down onto
it (`fill_gap_above_square` in `reconstruct/hole_capping.py`). The square closes the map from
below, so a character does not fall into the void. Its two triangles keep four white corners of
their own (`whiten_zone_square` in `reconstruct/meshing.py`, after the colours from the frames):
otherwise the frames paint the corners a camera sees. It can be turned off per capture:
`metadata.json` may carry `safety_square: false`, and the phone app has the setting Settings →
Map → "Safety square". With it off the map is only what the sensor saw.

Checked on 4 December 2026 on the sample S1, built twice in the production image: with the
square off the build also succeeds, the collision mesh covers 99.6 % of the 80 × 80 cm zone
(100 % with it), and the walk physics test of the web client (`physics.test.ts`, the real Rapier
engine) passes 26 of its 27 checks: the character falls through at none of the 25 grid points
and crosses the zone edge to edge, but near one corner it finds no flat place to stand for
5 seconds. With the square all 27 pass. The visual mesh has 9,284 faces without the square and
10,298 with it; the collision mesh 2,320 and 2,557 (2,573 since the invisible walls below).

### What the build adds: invisible walls

The collision mesh also gets four upright walls the sensor did not measure (`invisible_walls` in
`PipelineConfig`, on by default; `_zone_walls` in `reconstruct/pipeline.py`, `zone_walls` in
`reconstruct/meshing.py`). They stand on the edges of the same square the map is cut to and the
safety square covers: the size is one value, `DEFAULT_ZONE_SIZE_M`, and the centre is the zone
centre. They reach from the bottom of the map to `INVISIBLE_WALL_HEIGHT_M` (1 m) above its floor.
The walls are only in `collision.glb`, so neither the browser nor a game engine draws them, but a
character walking to the edge stops there instead of falling off. Every wall faces both ways, 16
triangles in all, because Godot collides with front faces only by default. The collision budget
of 25 % of the visual faces includes them: the surface is simplified to leave room for the
walls. They can be turned off per capture: `metadata.json` may carry `invisible_walls: false`,
and the phone app has the setting Settings → Map → "Invisible walls".

### Why a build fails

A failed job keeps a reason code (`jobs.failure_code`); `failure_reasons` in
`db/seed/reference.sql` holds the sentence the phone and the browser show. The pipeline raises a
`CaptureError` (`src/nvc/errors.py`) whose `code` names the reason; the build process writes
`{"error": "<class>", "code": "<code>", "message": "..."}` to `outcome.json`, and
`domain/builds.py` maps the code, never the class name:

| Code                                                         | When                                                                   | Fault   |
| ------------------------------------------------------------ | ---------------------------------------------------------------------- | ------- |
| `no_poses`, `bad_poses`, `bad_metadata`, `bad_depth`, `no_zone`, `no_surface` | The pipeline refused the capture (`CaptureError` and its code), including a `poses.json` or `metadata.json` that is not valid | capture |
| `timeout`                                                    | The build process ran out of time (`job_timeout_sec`, 15 minutes)     | capture |
| `not_walkable`                                               | The package's `report.json` says `fail`                                | capture |
| `over_budget`                                                | The package misses a quality budget (`nvc.quality`); check results are kept | capture |
| `service_error`                                              | Anything else: an unknown exception, a crash (the exit code is in the detail), a job that stopped a worker twice | service |

A capture at fault needs a new capture; after a `service_error` the same capture sent again is
queued again (only from `fail`, under the owner lock and the cap of three active builds). The
capture photo (`frame.jpg`) is a convenience: when it cannot be made, the map is still a success.

### Key Implementation Decisions

| Decision                                                  | Rationale                                                                                              |
| --------------------------------------------------------- | ------------------------------------------------------------------------------------------------------ |
| ORM entities mapped onto the `db.py` tables               | The migrations own the schema; one description of the columns, checked against the migrated database |
| Short transactions in `JobService`                        | No transaction stays open while 400 MB are received or copied                                          |
| Owner row locked when a job is added                      | Two uploads of one phone that arrive together cannot both pass the cap of three active builds          |
| Secrets stored as SHA-256 of 256-bit random tokens        | Tokens are random, not passwords: a fast hash is safe and lets a token be looked up by its hash        |
| `__Host-` cookies over HTTPS                              | `cloudapp.azure.com` is not a public suffix: without the prefix another site under it could plant its session cookie for this one |
| Size, caller and rate limit checked before the body is read | 400 MB of JSON, or a 400 MB upload with a fake key or over the limit, never reaches the parser or the disk; at most 8 uploads are received at once |
| The build gets a clean environment                        | A decoder bug in an uploaded video cannot read the database password                                   |
| An upload is written once, on the store's volume          | It is received beside the keys and renamed under its key: no second copy, never a truncated object     |
| Stored objects never change                               | A sample in a reviewer's workspace is a hard link; the worker unpacks a capture in place                |
| A running job is taken again only once it is stale        | A broker that redelivers while the build still runs cannot start a second build of the same job        |
| Failures mapped by reason code, not by exception class    | Renaming a pipeline class cannot turn a capture's fault into a service error                           |

### Code example

The upload rule (`domain/jobs.py`), with the cap held under a lock of the owner row:

```python
with self.units.begin() as db:
    Owners(db).lock(owner_id)
    jobs = Jobs(db)
    if jobs.active_count(owner_id) >= MAX_ACTIVE_JOBS:
        raise _Busy
    jobs.add(job_id, moment, owner_id=owner_id, sha256=sha, storage_key=key,
             uploaded_at=moment, **capture)
    return Added(jobs.view(job_id), created=True)
```

## Requirements Checklist

### Minimum

In _How to check_, `$SITE` is https://nvc-maps.polandcentral.cloudapp.azure.com and the
commands run in the repository root.

| #   | Requirement                                   | Status | Evidence/Notes                                                                                           | How to check                                                                                                                                                                                                                                   |
| --- | --------------------------------------------- | ------ | -------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 1   | Modern framework                              | ✅     | FastAPI 0.162, uvicorn                                                                                   | Open `$SITE/api/docs`: the Swagger UI of FastAPI; `pyproject.toml`, extra `service`                                                                                                                                                            |
| 2   | Database for state                            | ✅     | PostgreSQL 17: 3NF schema, roles, views, triggers (`docs/database.md`)                                   | `tests/integration/test_database.py` migrates an empty PostgreSQL and compares it with `docs/database.md`; migrations in `db/migrations/`                                                                                                      |
| 3   | ORM                                           | ✅     | SQLAlchemy 2.0 ORM: `models.py`, queries in `repositories/`                                              | `src/nvc/service/models.py`; every query is in `src/nvc/service/repositories/`                                                                                                                                                                 |
| 4   | Layered architecture                          | ✅     | `api` → `domain` → `repositories`; no SQL and no transaction in routes, no HTTP in rules                 | `grep -rl sqlalchemy src/nvc/service/api/routes` and `grep -rl fastapi src/nvc/service/domain` print nothing                                                                                                                                   |
| 5   | SOLID                                         | ✅     | _SOLID in this code_ above                                                                               | Each line of _SOLID in this code_ names the file to open                                                                                                                                                                                       |
| 6   | API description                               | ✅     | OpenAPI 3.1 from the code; the tables above                                                              | `$SITE/api/docs`, `$SITE/api/openapi.json`, `docs/api/`; `tests/contract/test_api_docs.py` fails when the committed document differs from the code                                                                                             |
| 7   | Global error handling                         | ✅     | `api/errors.py` for domain errors, `logs.RequestContext` for the rest                                    | `curl -i $SITE/api/jobs`: 401 with JSON `{"detail": …}`; test `test_an_unexpected_error_is_a_json_500_with_the_request_id`                                                                                                                     |
| 8   | Structured logging                            | ✅     | JSON lines with request id or job id (`logs.py`)                                                         | `curl -sI $SITE/api/health` shows `x-request-id`; locally `docker compose logs api` prints one JSON line per request; tests `test_every_answer_carries_a_request_id_and_one_log_line`, `test_log_lines_are_json_with_the_job_and_extra_fields` |
| 9   | Production deployment, reachable from outside | ✅     | Azure VM, https://nvc-maps.polandcentral.cloudapp.azure.com, Let's Encrypt; `deploy/azure/server.sh`     | `curl $SITE/api/health` returns `{"status":"ok"}`; the reviewer link from the submission e-mail opens the whole flow                                                                                                                           |
| 10  | Unit tests, coverage ≥ 70 %                   | ✅     | 304 tests on real PostgreSQL, Redis and RabbitMQ; `pytest --cov` about 88 %, fails under 70 % (CI)             | GitHub Actions → the latest CI run → job Test: the run summary shows the passed count, and the log says "Required test coverage of 70.0% reached"; locally README, _Tests and coverage_                                                                                                                    |
| 11  | No paid libraries                             | ✅     | All dependencies are open source                                                                         | Dependencies in `pyproject.toml`                                                                                                                                                                                                               |
| 12  | No vulnerable packages                        | ✅     | `pip-audit` clean in CI on the exact versions of `constraints.txt`, the ones the image installs; one advisory with no fixed release yet (Pillow GHSA-rr9w-vmjp-9cg9, in ImageMath, which the code does not use) is ignored until Pillow ships the fix                          | CI step _Audit dependencies_; locally `pip-audit`                                                                                                                                                                                              |
| 13  | Version control                               | ✅     | Git history on GitHub                                                                                    | `git log` or the commit list on GitHub                                                                                                                                                                                                         |
| 14  | JSON                                          | ✅     | Every request and answer except the upload (multipart) and package files                                 | `curl -i $SITE/api/jobs` shows `content-type: application/json`                                                                                                                                                                                |
| 15  | Secrets outside the repository                | ✅     | `.env` (ignored) and environment variables; `compose.yaml` refuses to start without them                 | `git ls-files .env` prints nothing; `.env.example` has names only; `docker compose --env-file /dev/null config` stops with `set … in .env`                                                                                                     |
| 16  | Runs from the repository without manual steps | ✅     | `docker compose up --build`: migrations, API, worker and web client                                      | `cp .env.example .env`, set the passwords, `docker compose up --build`; README, _Run the project_                                                                                                                                              |
| 17  | No own cryptography                           | ✅     | `secrets` for tokens, SHA-256 from `hashlib`; TLS belongs to the host in front of nginx                  | `grep -rnw -e secrets -e hashlib src/nvc/service`: only the standard library                                                                                                                                                                   |
| 18  | No stubs instead of a real API                | ✅     | Every answer comes from the database or the object store                                                 | Open the reviewer link, build a sample map, walk it and download its package                                                                                                                                                                   |
| 19  | Modularity                                    | ✅     | _Project Structure_ above                                                                                | `ls src/nvc/service` against _Project Structure_                                                                                                                                                                                               |

### Common mistakes

| Mistake                         | Status | Evidence/Notes                                                                                              |
| ------------------------------- | ------ | ----------------------------------------------------------------------------------------------------------- |
| Insecure hashing                | ✅     | No passwords exist; random 256-bit tokens are kept as SHA-256                                               |
| Sensitive data in plain text    | ✅     | Device keys, sessions, links and pairing codes only as hashes; the e-mail of an erasure request is kept to answer it and listed only masked (`erasure_requests_masked`) |
| Missing input validation        | ✅     | Pydantic schemas with lengths; zip size, entry count, paths and parts checked; codes and QR texts parsed    |
| Missing error handling          | ✅     | See _Error handling and logging_                                                                            |
| Wrong HTTP status codes         | ✅     | See the status table; tests assert them                                                                     |
| Database inconsistent with docs | ✅     | `tests/integration/test_database.py` compares the tables and the privilege matrix with the migrated database      |
| Missing API documentation       | ✅     | OpenAPI and this document                                                                                   |
| Poor code quality               | ✅     | ruff (lint and format) in CI, pyright with no errors                                                        |
| Inefficient queries             | ✅     | Indexes for every lookup (`docs/database.md` §6); a job list is one query on `v_job_status`                |
| Hardcoded configuration         | ✅     | `settings.py` reads `NVC_*` variables                                                                       |
| No modularity                   | ✅     | Layers and modules above                                                                                    |
| Magic strings                   | ✅     | Named constants: `OWNER_DEVICE`, `LINK_ONCE`, `MAX_ACTIVE_JOBS`, `BUSY`, …                                  |
| Code duplication                | ✅     | One `active_count`, one `_add` for uploads and samples, one `Jobs.add` for the API and the CLI, one SHA-256 helper (`nvc/checksum.py`) |
| Not REST                        | ✅     | Resources with GET, POST and DELETE; actions as sub-resources (`/approve`, `/build`)                       |

### Maximum

| Requirement                 | Status | Evidence/Notes                                                                                        |
| --------------------------- | ------ | ----------------------------------------------------------------------------------------------------- |
| CI/CD with image and deploy | ⚠️     | CI: lint, audit, tests with the coverage gate, image build; deploy is one command (`server.sh deploy`) of a commit, not triggered by CI: the server runs only when needed |
| Microservices               | ⚠️     | API, worker and web client run and deploy as separate containers; they share one database            |
| Asynchronous communication  | ✅     | RabbitMQ queue `builds`: durable, persistent messages with confirms, prefetch 1, ack after outcome   |
| Caching                     | ✅     | Redis: device keys (1 h), job lists (60 s, versioned invalidation), shared rate-limit windows        |
| Monitoring                  | ✅     | Prometheus scrapes the API, the worker and RabbitMQ; Grafana dashboard `NVC Maps service` (25 panels in 5 rows) |
| Log management              | ⚠️     | Structured JSON logs ready for a collector; no ELK or Loki deployed                                   |
| Request tracing             | ⚠️     | nginx's `X-Request-ID` reaches the API logs; the worker logs the job id, not the request id          |
| Alerting                    | ✅     | 9 rules (API, worker or broker down, 5xx share, slow API, failing builds, backlog, no consumer of the build queue, memory) with unit tests; Alertmanager, Telegram receiver optional |
| Quality gates               | ⚠️     | Lint, audit, 70 % coverage gate, alert-rule tests in CI; no SonarQube, no deploy step to gate         |

**Legend:** ✅ implemented · ⚠️ partial · ❌ not implemented

## Known Limitations

| Limitation                                     | Impact                                                    | Potential Solution                                                  |
| ---------------------------------------------- | --------------------------------------------------------- | ------------------------------------------------------------------- |
| The server runs only when needed               | Between checks the address does not answer                | `deploy/azure/server.sh start` brings it up in about a minute       |
| One build at a time per worker, oldest first   | One owner with many jobs delays others                    | More workers; take jobs fairly per owner                            |
| A job of a worker that died waits until stale  | It is built again 30 minutes after it started, not at once | A worker heartbeat in the database instead of the start time        |
| A device key cannot be revoked                 | A lost phone keeps access to its maps                     | A revoke endpoint that deletes the owner's data                     |
| Logs are not collected centrally               | Each container's logs are read with `docker compose logs` | Loki or ELK reading the JSON lines                                  |
| Alerts reach Telegram only when configured     | Without a bot token they are seen in the consoles only    | `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` in `.env`               |

## References

- `docs/database.md` — schema, roles, indexes, retention and erasure
- `README.md` (sections Pipeline, Quality budgets, Capture contract) — the pipeline and its contracts
- `README.md` — commands, the local stack, tests
- `deploy/monitoring/README.md` — Prometheus, Alertmanager, Grafana, Telegram alerts
- `../nvc-walk/docs/frontend.md` — the browser client
