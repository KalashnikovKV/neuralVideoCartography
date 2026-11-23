# neuralVideoCartography

Core of **A System for Creating 3D Game Maps from Video**: a Python pipeline that turns a phone capture bundle into a game-engine map package.

**Canonical requirements** (Russian diploma docs): blueprint + technical specification for the full system (mobile capture → server build → browser walk). This repository is the **map-building core**; the capture app lives in [nvc-capture](https://github.com/KalashnikovKV/nvc-capture).

Docs: [VISION_AND_ARCHITECTURE.md](docs/VISION_AND_ARCHITECTURE.md)

## Role in the system

| Stage | What exists here |
|-------|------------------|
| **Before diploma (now)** | Local CLI / Python API: bundle → five-file package. Poses required. LiDAR primary; monocular only if enabled in config. Geometry stays in **sensor meters** (centered, not rescaled). No cloud upload, no browser viewer in this repo. |
| **During diploma (planned)** | Same pipeline runs inside a **worker container** behind FastAPI + job queue. PostgreSQL + object storage hold jobs and packages. React SPA: upload, job list/status filter, report, walk on `collision.glb` with a source frame beside the mesh. OpenAPI 3, secret-free image, CI (≥70% business-logic coverage), public URL, Terraform. |
| **After diploma** | Direct upload from phone; Android in acceptance; textures / LOD / custom depth model. Full game and mandatory Unreal demo stay **out of scope**. |

## Service (API + worker)

`nvc.service` wraps the pipeline in a job service for the phone and the browser client
([nvc-walk](../nvc-walk)): upload a capture bundle (zip), queue, build, report, walk, download.
No accounts: the phone registers a device key (`POST /api/devices`, kept in the iOS Keychain)
and uploads captures with it. A computer signs in with the phone: the login page shows a QR code
and an 8-character code (`POST /api/pairings`, valid 2 minutes); the phone scans or types it, sees
which browser asks and approves (`/api/pairings/inspect`, `/approve`); only the browser that holds
the pairing cookie then gets a session (`/api/pairings/claim`). The phone lists and disconnects
computers (`/api/computers`). Reviewers open the test link `/t/{token}`: each gets a private
workspace, picks one of the sample captures recorded with the phone app and builds it
(`/api/samples`); workspaces are removed after 7 days. OpenAPI: `/api/docs` when the API runs
with `NVC_API_DOCS=1` (off by default).

```bash
cp .env.example .env                              # once: four database passwords (git ignores .env)
docker compose up --build                         # Postgres → migrations → API + worker + web client (../nvc-walk) → http://localhost:8000
docker compose exec api nvc-service test-link     # issue / replace the reviewer link (ends open reviewer sessions)
docker compose exec api nvc-service add-reference /data/S1.zip --label "S1 · Pillow on a sofa" --note "What the reviewer should expect"
docker compose exec api nvc-service login-link    # one-time browser link for the service team
docker compose exec api nvc-service purge         # at once; the worker also runs it daily: captures not opened for 90 days, reviewer workspaces after 7, and expired sessions and spent links
```

The API hands each new job to the worker through RabbitMQ (queue `builds`); Redis caches
device keys and the job lists the apps poll, and keeps the rate limits shared by all API
processes. Monitoring runs in the same stack, on localhost only: Grafana http://localhost:3000
(user `admin`, password `GRAFANA_ADMIN_PASSWORD`), Prometheus :9090, Alertmanager :9093,
RabbitMQ console :15672. Alerts go to Telegram when `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID`
are set (`deploy/monitoring/README.md`).

API and worker share one image (`Dockerfile`) and run as separate containers; the browser client
has its own image in nvc-walk (nginx, forwards `/api` and `/t/` to the API) and is deployed apart.
Each finished job also has `frame.jpg` and `frame.json`: the capture photo and its camera in map
coordinates (`capture_to_map_offset_m` in the manifest), so the client can draw the map from the
same spot.

The service runs on PostgreSQL only (roles, triggers and views), so it runs in Docker.
For client work, `npm run dev` in `../nvc-walk` proxies `/api`, `/auth`, `/t/` to port 8000.

Storage is `LocalStore` on a volume; Supabase Storage replaces it later with a store of the
same methods, and a hosted PostgreSQL takes the same migrations via `NVC_DATABASE_URL`.

## Azure server

The public server is switched on only when something has to be shown or checked there; the
work itself is done and tested on the local stack. `deploy/azure/server.sh` drives it:

```bash
deploy/azure/server.sh deploy   # switch on, ship the committed code, rebuild, check https
deploy/azure/server.sh status   # running or not, and the address
deploy/azure/server.sh tunnel   # Grafana, Prometheus, Alertmanager, RabbitMQ on localhost
deploy/azure/server.sh stop     # switch off: compute is no longer billed
```

https://nvc-maps.polandcentral.cloudapp.azure.com — Ubuntu 24.04 on a Standard_B2als_v2
(2 vCPU, 4 GB, 2 GB swap) in Poland Central, Azure for Students credit. Caddy terminates HTTPS
(Let's Encrypt) in front of the web client (`deploy/azure/compose.azure.yaml`); only ports 80
and 443 are open, SSH only from the owner's address. The server's passwords are generated on
the server in `/opt/nvc-maps/.env` on the first deploy and never leave it. Grafana, here and
on the server, opens with `admin` and the `GRAFANA_ADMIN_PASSWORD` of the local `.env`.

## UX design

The UX specification of the capture app and the web client — research and personas, scenarios,
navigation, style and components, screens with errors and validation, clickable prototype,
accessibility checklist — is one PDF: **[docs/ux/NVC-Maps-UX-Specification.pdf](docs/ux/NVC-Maps-UX-Specification.pdf)**.

## Database

PostgreSQL 17: captures, build jobs and their results, browser links and sessions, erasure
requests. Full description — schema, data dictionary, 3NF, roles, indexes, views, triggers,
masking, versioning, test data: **[docs/database.md](docs/database.md)**.

| What | Where |
|------|-------|
| Migrations (Alembic, plain SQL) | `db/migrations/versions/` |
| DDL script | `db/schema.sql` (generated: `nvc-service schema-sql`) |
| Roles | `db/init/01-roles.sh`: `nvc_admin` owns the schema, the services connect as `nvc_app` (`app_write`), `nvc_support` reads views only (`app_read`); no superuser at run time |
| Reference data / demo data | `db/seed/reference.sql` / `db/seed/demo.sql` |
| Logical schema | `docs/database-schema.png` |

```bash
docker compose exec api nvc-service migrate       # also runs on every `up` (migrate container)
docker compose stop worker && docker compose exec api nvc-service seed-demo && docker compose start worker
docker compose exec api nvc-service erasure-list  # erasure requests, e-mails masked
docker compose exec db psql -U nvc_support -d nvc # read-only session (app_read)
alembic -c db/alembic.ini revision -m "change"    # new migration from the template
```

A database volume from before the roles existed is not migrated: `docker compose down -v` once.
Tests of the service and the schema need a disposable Postgres:

```bash
docker compose --profile test up -d db-test redis-test rabbitmq-test
NVC_TEST_DATABASE_URL=postgresql://postgres@127.0.0.1:55432/postgres \
NVC_TEST_REDIS_URL=redis://127.0.0.1:56379/0 \
NVC_TEST_RABBITMQ_URL=amqp://test:test@127.0.0.1:55672/%2F pytest
```

## Install

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[full,dev]"
```

> Full reconstruction needs `[full]` (OpenCV, Open3D, PyTorch, Transformers).  
> **Primary depth:** metric LiDAR from the bundle (`metric_depth_fusion`) — required for acceptance.  
> **Fallback:** Depth Anything V2 Small only when monocular mode is selected in config (case S3; not acceptance).

## Usage

### CLI

**Required:** `video` + `poses.json`. For LiDAR / map-zone captures also pass `--metadata` (and depth files it references).

```bash
nvc build ~/Downloads/capture/video.mp4 \
  --poses ~/Downloads/capture/poses.json \
  --metadata ~/Downloads/capture/metadata.json

nvc validate nvc-results/<date_time>
```

`nvc validate` checks the package against quality budgets (see below).

Useful flags:

- `--no-autotune` — skip capture-aware tuning from metadata / poses
- `--no-metric-depth` — force monocular even if LiDAR frames exist (config override)

Poses: [schemas/poses.schema.json](schemas/poses.schema.json)  
Metadata: [src/nvc/schemas/metadata.schema.json](src/nvc/schemas/metadata.schema.json)

### Python API

```python
from nvc import build_map

artifact = build_map(
    "video.mp4",
    "map_artifact",
    poses="poses.json",
    metadata="metadata.json",
)
print(artifact.report.status)
```

## Capture contract (map zone)

The map square is always **80×80 cm** (`DEFAULT_ZONE_SIZE_M = 0.8`). A larger square saved by the phone is not used.

| File | Role |
|------|------|
| `video.mp4` | Continuous H.264 clip, **10–30 s** |
| `poses.json` | Camera trajectory (**required**; invalid/missing → `fail`) |
| `metadata.json` | Intrinsics, floor plane, zone anchor, depth availability |
| `depth/` | Metric LiDAR frames (iPhone / iPad Pro) — required for LiDAR acceptance |

Suitable orbit (preflight / TZ §4.3): path **≥ 0.28 m**, yaw change **≥ 90°**, height often ~0.5–0.8 m (guidance, not a hard fail). No close-up faces in test material.

## Pipeline

```text
bundle (video, poses, metadata, LiDAR depth)
  → keyframes + pose binding
  → point cloud in meters, Y-up
  → zone / floor crop
  → mesh (fusion + marching cubes)
  → clean + simplify visual / collision
  → map.glb, collision.glb, manifest.json, bounds.json, report.json
```

Rules aligned with the diploma spec:

- No correct poses → build **fails** (no heuristic trajectory).
- Reconstruction failure → **`fail`**; never substitute a placeholder room.
- Export in **sensor meters**. The mesh is centered; the manifest records `centered` and `geometry_scale` 1.0. Gameplay character scale is chosen by the importer, not by this pipeline.

## Quality budgets (TZ §7, S1/S2 LiDAR)

| Check | Threshold |
|-------|-----------|
| Visual mesh | ≤ **50 000** triangles (`map.glb`) |
| Collision | ≤ **25%** of visual faces and ≥ **100** faces (`collision.glb`) |
| File size | `map.glb` ≤ 25 MB, `collision.glb` ≤ 8 MB |
| Method | `metric_depth_fusion` on success; never `placeholder` |
| Reproducibility | Same method; triangle count within **15%** across two runs |

Test cases (saved bundles for review without a LiDAR phone): **S1/S2** success, **N1/N2** fail, **S3** monocular optional.

## Layout

```text
src/nvc/
├── constants.py   # zone size, capture mode, autotune defaults
├── platform/      # optional-import and Open3D capability guards
├── ingest/        # video, frames, metadata, poses
├── reconstruct/   # depth, fusion (metric, monocular), TSDF, zone crop, meshing, hole capping
├── simplify/      # visual + collision budgets
├── export/        # five-file package writers, capture photo
├── schemas/
├── types/
├── pipeline.py
├── cli.py         # nvc build | validate
└── service/       # job service: API, worker, CLI — see docs/backend.md
    ├── api/           # presentation: create_app, routes/ per resource, errors → HTTP
    ├── domain/        # business rules: access, pairing, jobs, retention (no HTTP, no SQL)
    ├── repositories/  # data access: every query, on the ORM entities of models.py
    ├── models.py      # ORM entities mapped onto the tables described in db.py
    ├── worker.py      # build worker; build_job.py runs one build in a child process
    └── security.py, logs.py, bundle.py, storage.py, settings.py, migrate.py, cli.py
```

## Out of scope (this package / diploma)

Custom depth-model training, photoreal textures, full game, mandatory Unreal demo, Android as acceptance platform. Godot GLB import notes are Should; LOD is Could.

## Tests

```bash
pytest                      # pipeline tests; service tests need db-test (see above)
pytest --cov                # with coverage: fails under 70 % (pyproject.toml), as in CI
pip-audit --skip-editable   # known advisories in the installed dependencies, as in CI
```
