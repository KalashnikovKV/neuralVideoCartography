<div align="center">

<img src=".github/assets/banner.svg" width="100%" alt="NVC Maps · core service — neuralVideoCartography: from a phone walk around a spot to a game-engine map">

[![CI](https://github.com/KalashnikovKV/neuralVideoCartography/actions/workflows/ci.yml/badge.svg)](https://github.com/KalashnikovKV/neuralVideoCartography/actions/workflows/ci.yml)
![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/-FastAPI-009688?logo=fastapi&logoColor=white)
![SQLAlchemy 2.0](https://img.shields.io/badge/SQLAlchemy-2.0-D71F00?logo=sqlalchemy&logoColor=white)
![PostgreSQL 17](https://img.shields.io/badge/PostgreSQL-17-4169E1?logo=postgresql&logoColor=white)
![RabbitMQ](https://img.shields.io/badge/-RabbitMQ-FF6600?logo=rabbitmq&logoColor=white)
![Redis](https://img.shields.io/badge/-Redis-DC382D?logo=redis&logoColor=white)
![Docker Compose](https://img.shields.io/badge/Docker-Compose-2496ED?logo=docker&logoColor=white)
<br>
![OpenAPI 3.1](https://img.shields.io/badge/OpenAPI-3.1-6BA539?logo=openapiinitiative&logoColor=white)
![Prometheus](https://img.shields.io/badge/-Prometheus-E6522C?logo=prometheus&logoColor=white)
![Grafana](https://img.shields.io/badge/-Grafana-F46800?logo=grafana&logoColor=white)
![Azure](https://img.shields.io/badge/Azure-Bicep-0078D4)
![Tests](https://img.shields.io/badge/tests-304-2EA44F?logo=pytest&logoColor=white)
![Coverage](https://img.shields.io/badge/coverage-88%25-2EA44F)

**[🧭 For reviewers](#for-reviewers)** · **[🚀 Run](#run-the-project)** · **[⚙️ Service](#service)** · **[☁️ Azure](#azure-server)** · **[🗄️ Database](#database)** · **[🧬 Pipeline](#pipeline)** · **[📏 Budgets](#quality-budgets)**

</div>

Core of **NVC Maps — a system for creating 3D game maps from video**. A phone records a place
([nvc-capture](https://github.com/KalashnikovKV/nvc-capture), iPhone with LiDAR); this repository
holds the Python pipeline that turns the capture into a game-engine map package (`map.glb`,
`collision.glb`, `manifest.json`, `bounds.json`, `report.json`) and the job service around it
(FastAPI API, build worker, PostgreSQL, RabbitMQ, Redis, monitoring); the browser client is
[nvc-walk](https://github.com/KalashnikovKV/nvc-walk).

> [!NOTE]
> Live: https://nvc-maps.polandcentral.cloudapp.azure.com (switched on for review periods).

<p align="center">
  <a href=".github/assets/s1-map.stl"><img src=".github/assets/godot.gif" width="680" alt="The map package of the sample S1 opened in Godot: the visual mesh and a character on the collision mesh"></a>
  <br>
  <sub>The sample <b>S1 · Pillow on a sofa</b>, built by this pipeline and opened in Godot (a shot from the demo video).
  <a href=".github/assets/s1-map.stl"><b>🧊 Rotate this map in 3D</b></a>: GitHub's 3D viewer with the geometry of its <code>map.glb</code> (11,038 triangles, without colours).</sub>
</p>

### 🧩 One product, three repositories

| | Repository | What it does |
| --- | --- | --- |
| 📱 | [nvc-capture](https://github.com/KalashnikovKV/nvc-capture) | iPhone app: records a spot of about 80×80 cm with ARKit and LiDAR, checks it, sends it |
| ⚙️ | **neuralVideoCartography** (this one) | The pipeline and the job service: queue, build, report, package |
| 🌐 | [nvc-walk](https://github.com/KalashnikovKV/nvc-walk) | Browser client: sign in with the phone, report, walk check, download |

```mermaid
flowchart TB
    phone["📱 nvc-capture<br/>iPhone · ARKit + LiDAR"] -- "device key · capture zip" --> web
    browser["🌐 nvc-walk<br/>in the browser"] -- "session cookie" --> web
    subgraph stack["NVC Maps service · Docker Compose"]
        web["nginx + web client<br/>Caddy HTTPS in front on Azure"] -- "/api, /t/" --> api["⚙️ FastAPI API"]
        api --> db[("🗄️ PostgreSQL 17")]
        api --> redis[("⚡ Redis<br/>cache · rate limits")]
        api -- "job id" --> mq[["🐇 RabbitMQ<br/>queue builds"]]
        mq --> worker["🏗️ Build worker<br/>LiDAR pipeline"]
        worker --> db
        api --> store[("📦 Storage<br/>captures · packages")]
        worker -- "map.glb · collision.glb<br/>manifest · bounds · report" --> store
        mon["📈 Prometheus · Grafana · Alertmanager"] -. "scrapes" .-> api
        mon -. "scrapes" .-> worker
    end
```

<a id="for-reviewers"></a>

## 🧭 For reviewers

| Criterion | Document | Quick check |
| --- | --- | --- |
| 📘 API documentation | [docs/api/README.md](docs/api/README.md) — strategy, structure, checklist; [reference/openapi.json](docs/api/reference/openapi.json) (OpenAPI 3.1, linted by Redocly in CI) and [reference/endpoints.md](docs/api/reference/endpoints.md) (every endpoint with requests, responses, status codes, errors, data models); [Getting started](docs/api/guides/getting-started.md), tutorials in [guides/](docs/api/guides/), concepts in [concepts/](docs/api/concepts/), runnable [examples/](docs/api/examples/) with real answers | Swagger UI at `/api/docs` of the running service (local: http://localhost:8000/api/docs) |
| 🧪 Automated tests | [docs/testing.md](docs/testing.md) — strategy, kinds of tests in all three repositories, how to run, coverage | see *Tests and coverage* below |
| ⚙️ Back-end | [docs/backend.md](docs/backend.md) | |
| 🗄️ Database | [docs/database.md](docs/database.md), [schema diagram](docs/database-schema.png) | |
| 🔁 CI/CD | [docs/ci-cd.md](docs/ci-cd.md) | Actions tab: CI on every push |
| ☁️ Cloud | [docs/cloud.md](docs/cloud.md), [deploy/azure/main.bicep](deploy/azure/main.bicep) | |
| 🎨 Refined UX | [docs/ux/NVC-Maps-UX-Specification.pdf](docs/ux/NVC-Maps-UX-Specification.pdf) | |
| 🖥️ Front-end | in [nvc-walk](https://github.com/KalashnikovKV/nvc-walk): `docs/frontend.md` | |

The reviewer link sent with the submission opens a workspace of your own on the server, with three
sample captures made from one recording of the phone app. Pick one and the service builds it as it builds a
phone's upload; no LiDAR phone is needed.

| Sample | What it is | What the service does |
| --- | --- | --- |
| ✅ S1 · Pillow on a sofa | 30 s around a pillow, with LiDAR depth | Builds a map: report, walk, download |
| ⛔ N1 · Broken camera poses | S1 with poses for the first 2 s only | Refuses it: `bad_poses`, with the reason |
| ⛔ N2 · Damaged LiDAR depth | S1 with every depth frame cut to half its size | Refuses it: `bad_depth`, with the reason |

<a id="run-the-project"></a>

### 🚀 Run the project

```bash
git clone https://github.com/KalashnikovKV/neuralVideoCartography.git
git clone https://github.com/KalashnikovKV/nvc-walk.git   # side by side: compose.yaml builds the web client from ../nvc-walk
cd neuralVideoCartography
cp .env.example .env              # fill in the passwords (any values for a local run)
docker compose up --build         # PostgreSQL, migrations, API, worker, RabbitMQ, Redis, web client
open http://localhost:8000        # the web client; Swagger UI at http://localhost:8000/api/docs
docs/api/examples/phone-flow.sh <capture.zip>   # what the phone does: register, upload, wait, download
```

> [!TIP]
> A fresh local stack has no maps and no sample captures. To try the API end to end, run
> `docs/api/examples/phone-flow.sh <capture.zip>` with a capture recorded by the NVC Capture app,
> or use the live server (the link is sent with the submission). Links for the team and for
> reviewers are made inside the container: `docker compose exec api nvc-service test-link`.

<a id="tests-and-coverage"></a>

### 🧪 Tests and coverage

```bash
python3.12 -m venv .venv && source .venv/bin/activate        # once
pip install -e ".[service,worker,dev]"                       # once
docker compose --profile test up -d db-test redis-test rabbitmq-test
NVC_TEST_DATABASE_URL=postgresql://postgres@127.0.0.1:55432/postgres \
NVC_TEST_REDIS_URL=redis://127.0.0.1:56379/0 \
NVC_TEST_RABBITMQ_URL=amqp://test:test@127.0.0.1:55672/%2F \
pytest --cov --cov-report=term --cov-report=html           # HTML report: htmlcov/index.html
```

Without the three test containers the service tests are skipped locally (in CI they fail on
purpose, so a missing container cannot pass unnoticed).

```mermaid
pie showData title 304 tests of the service and the pipeline
    "tests/unit — pipeline and pure logic" : 145
    "tests/integration — real PostgreSQL, Redis, RabbitMQ" : 140
    "tests/contract — OpenAPI equals the code" : 19
```

304 tests: `tests/unit/` (pipeline and pure logic, with a whole LiDAR build of a synthetic
capture, 145), `tests/integration/` (the service against real PostgreSQL, Redis and RabbitMQ, the
API through FastAPI, 140) and `tests/contract/` (the OpenAPI document equals the code, 19); about 88 % of
`src/nvc` covered, the build fails below 70 %.
Every CI run keeps `reports/junit.xml`, `reports/coverage.xml` and the HTML report
`reports/htmlcov/` in the `service-<commit>` artifact and writes the counts to the run summary.
The web client (212 tests, 100 %, plus 3 end-to-end tests in a real browser) and the phone app (278 tests, 98 %) run theirs in their own CI.

<a id="service"></a>

## ⚙️ Service (API + worker)

`nvc.service` wraps the pipeline in a job service for the phone and the browser client
([nvc-walk](https://github.com/KalashnikovKV/nvc-walk)): upload a capture bundle (zip), queue, build, report, walk, download.
No accounts: the phone registers a device key (`POST /api/devices`, kept in the iOS Keychain)
and uploads captures with it. A computer signs in with the phone: the login page shows a QR code
and an 8-character code (`POST /api/pairings`, valid 2 minutes); the phone scans or types it, sees
which browser asks and approves (`/api/pairings/inspect`, `/approve`); only the browser that holds
the pairing cookie then gets a session (`/api/pairings/claim`). The phone lists and disconnects
computers (`/api/computers`). Reviewers open the test link `/t/{token}`: each gets a private
workspace, picks one of the sample captures recorded with the phone app and builds it
(`/api/samples`); workspaces are removed after 7 days. OpenAPI: `/api/docs` when the API runs
with `NVC_API_DOCS=1` (off by default).

#### 🔐 Signing a computer in with the phone

```mermaid
sequenceDiagram
    autonumber
    participant B as 🌐 Browser
    participant A as ⚙️ API
    participant P as 📱 Phone
    B->>A: POST /api/pairings
    A-->>B: QR code and 8-character code, valid 2 minutes, pairing cookie
    P->>A: scans or types the code, /api/pairings/inspect
    A-->>P: which browser asks
    P->>A: /approve
    B->>A: /api/pairings/claim with the pairing cookie
    A-->>B: session, the phone's maps
```

#### 🏗️ A build job, as the apps show it

```mermaid
stateDiagram-v2
    direction LR
    state "Queued" as queued
    state "Building" as running
    state "Ready" as success
    state "Failed" as fail
    [*] --> queued: capture uploaded
    queued --> running: worker takes it
    running --> success: package written
    running --> fail: reason shown
    success --> [*]
    fail --> [*]
```

<details>
<summary><b>🧰 Commands of the service</b> — start the stack, links, samples, purge, delete a map</summary>

```bash
cp .env.example .env                              # once: seven passwords, Telegram optional (git ignores .env)
docker compose up --build                         # Postgres → migrations → API + worker + web client (nvc-walk, cloned next to this repository) → http://localhost:8000
docker compose exec api nvc-service test-link     # issue / replace the reviewer link (ends open reviewer sessions)
docker compose exec api nvc-service add-reference /data/S1.zip --label "S1 · Pillow on a sofa" --note "What the reviewer should expect"
docker compose exec api nvc-service login-link    # one-time browser link for the service team
docker compose exec api nvc-service purge         # at once; the worker also runs it daily: captures not opened for 90 days, reviewer workspaces after 7, expired sessions and spent links, pairings expired over 10 minutes, and stray uploads older than 24 hours
docker compose exec api nvc-service delete-map job_1a2b3c4d5e6f   # a map with its capture and files, whoever sent it (not one being built; --reference for a sample map)
```

</details>

The API hands each new job to the worker through RabbitMQ (queue `builds`); Redis caches
device keys and the job lists the apps poll, and keeps the rate limits shared by all API
processes. Monitoring runs in the same stack, on localhost only: Grafana http://localhost:3000
(user `admin`, password `GRAFANA_ADMIN_PASSWORD`), Prometheus :9090, Alertmanager :9093,
RabbitMQ console :15672. Alerts go to Telegram when `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID`
are set (`deploy/monitoring/README.md`). The worker's own metrics port, 9101 (`NVC_METRICS_PORT`),
is internal to the compose network and is not published.

API and worker share one image (`Dockerfile`) and run as separate containers; the browser client
has its own image in nvc-walk (nginx, forwards `/api` and `/t/` to the API) and is deployed apart.
Each finished job also has `frame.jpg` and `frame.json`: the capture photo and its camera in map
coordinates (`capture_to_map_offset_m` in the manifest), so the client can draw the map from the
same spot.

The service runs on PostgreSQL only (roles, triggers and views), so it runs in Docker.
For client work, `npm run dev` in the nvc-walk repository proxies `/api` and `/t/` to port 8000.

Storage is `LocalStore` on a volume; Supabase Storage replaces it later with a store of the
same methods, and a hosted PostgreSQL takes the same migrations via `NVC_DATABASE_URL`.

<a id="azure-server"></a>

## ☁️ Azure server

The public server is switched on only when something has to be shown or checked there; the
work itself is done and tested on the local stack. `deploy/azure/server.sh` drives it:

```bash
deploy/azure/server.sh deploy   # switch on, ship the committed code, rebuild, check https
deploy/azure/server.sh status   # running or not, and the address
deploy/azure/server.sh tunnel   # Grafana, Prometheus, Alertmanager, RabbitMQ on localhost
deploy/azure/server.sh stop     # switch off: compute is no longer billed
```

| Part | How it is set up |
| --- | --- |
| 🌍&nbsp;Address | https://nvc-maps.polandcentral.cloudapp.azure.com |
| 🖥️&nbsp;Machine | Ubuntu 24.04 on a Standard_B2als_v2 (2 vCPU, 4 GB, 2 GB swap) in Poland Central, Azure for Students credit |
| 🔒&nbsp;Edge | Caddy terminates HTTPS (Let's Encrypt) in front of the web client (`deploy/azure/compose.azure.yaml`); only ports 80 and 443 are open, SSH only from the owner's address |
| 🔑&nbsp;Secrets | The seven compose secrets live in Azure Key Vault; at each deploy the server reads them with its managed identity and writes `/opt/nvc-maps/.env` (mode 600). No secret is in git, CI or an image ([docs/cloud.md](docs/cloud.md)) |
| 📈&nbsp;Grafana | Here and on the server, opens with `admin` and the `GRAFANA_ADMIN_PASSWORD` of the local `.env` |

## 🎨 UX design

The UX specification of the capture app and the web client — research and personas, scenarios,
navigation, style and components, screens with errors and validation, clickable prototype,
accessibility checklist — is one PDF: **[docs/ux/NVC-Maps-UX-Specification.pdf](docs/ux/NVC-Maps-UX-Specification.pdf)**.

<a id="database"></a>

## 🗄️ Database

PostgreSQL 17: captures, build jobs and their results, browser links and sessions, erasure
requests. Full description — schema, data dictionary, 3NF, roles, indexes, views, triggers,
masking, versioning, test data: **[docs/database.md](docs/database.md)**.

| What | Where |
| --- | --- |
| 🧱 Migrations (Alembic, plain SQL) | `db/migrations/versions/` |
| 📜 DDL script | `db/schema.sql` (generated: `nvc-service schema-sql`) |
| 👥 Roles | `db/init/01-roles.sh`: `nvc_admin` owns the schema, the services connect as `nvc_app` (`app_write`), `nvc_support` reads views only (`app_read`); no superuser at run time |
| 🌱 Reference data / demo data | `db/seed/reference.sql` / `db/seed/demo.sql` |
| 🗺️ Logical schema | `docs/database-schema.png` |

<details>
<summary><b>🧰 Database commands</b> — migrate, demo data, erasure list, read-only session, new migration</summary>

```bash
docker compose exec api nvc-service migrate       # also runs on every `up` (migrate container)
docker compose stop worker && docker compose exec api nvc-service seed-demo && docker compose start worker
docker compose exec api nvc-service erasure-list  # erasure requests, e-mails masked
docker compose exec db psql -U nvc_support -d nvc # read-only session (app_read)
alembic -c db/alembic.ini revision -m "change"    # new migration from the template
```

</details>

A database volume from before the roles existed is not migrated: `docker compose down -v` once.
Tests of the service and the schema need disposable containers: see *Tests and coverage* above.

## 📦 Install

```bash
python3.12 -m venv .venv && source .venv/bin/activate
pip install -e ".[service,worker,dev]"   # the service, the pipeline and their tests
pip install -e ".[full]"                 # only for the optional monocular depth model
```

> [!IMPORTANT]
> The optional monocular depth model needs `[full]` (OpenCV, Open3D, PyTorch, Transformers).  
> **Primary depth:** metric LiDAR from the bundle (`metric_depth_fusion`) — required for acceptance.  
> **Fallback:** Depth Anything V2 Small only when monocular mode is selected in config (case S3; not acceptance).

## 🛠️ Usage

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
- `--no-frame-colours` — keep the colours of the depth fusion instead of colouring the map from the frames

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

## 📐 Capture contract (map zone)

The map square is always **80×80 cm** (`DEFAULT_ZONE_SIZE_M = 0.8`). A larger square saved by the phone is not used.

| File | Role |
| --- | --- |
| 🎬 `video.mp4` | Continuous H.264 clip, **10–30 s** |
| 📍 `poses.json` | Camera trajectory (**required**; invalid/missing → `fail`) |
| 🧾 `metadata.json` | Intrinsics, floor plane, zone anchor, depth availability |
| 📏 `depth/` | Metric LiDAR frames (iPhone / iPad Pro) — required for LiDAR acceptance |

Suitable orbit (preflight / TZ §4.3): path **≥ 0.28 m**, yaw change **≥ 90°**, height often ~0.5–0.8 m (guidance, not a hard fail). No close-up faces in test material.

<a id="pipeline"></a>

## 🧬 Pipeline

```mermaid
flowchart LR
    subgraph ingest["1 · From the capture"]
        direction TB
        a["📦 bundle<br/>video, poses, metadata, LiDAR depth"] --> b["🎞️ keyframes + pose binding"]
        b --> c["☁️ point cloud in meters, Y-up"]
    end
    subgraph geometry["2 · Geometry"]
        direction TB
        d["✂️ zone / floor crop"] --> e["🧊 mesh<br/>fusion + marching cubes"]
        e --> f["🧹 clean + simplify<br/>visual / collision"]
    end
    subgraph game["3 · For the game engine"]
        direction TB
        g["⬜ safety square<br/>on by default"] --> h["🧱 invisible walls<br/>collision.glb only, on by default"]
        h --> i["🎨 vertex colours again<br/>from the full-size frames"]
        i --> j["🗺️ map.glb · collision.glb<br/>manifest.json · bounds.json · report.json"]
    end
    ingest --> geometry --> game
```

<details>
<summary>The same pipeline as text</summary>

```text
bundle (video, poses, metadata, LiDAR depth)
  → keyframes + pose binding
  → point cloud in meters, Y-up
  → zone / floor crop
  → mesh (fusion + marching cubes)
  → clean + simplify visual / collision
  → safety square (on by default)
  → invisible walls on the edges of the zone, collision.glb only (on by default)
  → vertex colours again from the full-size frames
  → map.glb, collision.glb, manifest.json, bounds.json, report.json
```

</details>

Rules aligned with the diploma spec:

- No correct poses → build **fails** (no heuristic trajectory).
- Reconstruction failure → **`fail`**; never substitute a placeholder room.
- Export in **sensor meters**. The mesh is centered; the manifest records `centered` and `geometry_scale` 1.0. Gameplay character scale is chosen by the importer, not by this pipeline.
- `map.glb` carries the colours of the video per vertex (linear, as glTF requires), smooth normals and one matte material (metallic 0, roughness 0.9). Without a material, engines and browsers use the glTF default, which is fully metallic and renders the map dark.
- **Colours from the full-size frames.** Depth fusion colours the surface from frames shrunk to the depth size (256 × 192), every frame counting the same, so a fine pattern is lost. After simplification every vertex takes its colour again from the full-size video: of the frames that see it (in the frame, facing the camera, not blocked by the map itself), the four best, close, frontal and sharp, averaged with those weights. A frame whose colour of the vertex is far from the median of the others is left out first (a shoe at the edge of the frame, a strap the fusion lost). A vertex no frame sees keeps the fusion colour; the geometry does not change. Off with `colour_from_frames` in `PipelineConfig` or `--no-frame-colours`.
- **Safety square.** By default the build adds a 0.80 m white square at floor level under the zone and drops the outer rim of the map straight down onto it, so a character does not fall into the void. This geometry was not measured by the sensor. It is on by default (`safety_square` in `PipelineConfig`) and can be turned off per capture: `metadata.json` may carry `safety_square: false`, and the phone app has the setting Settings → Map → "Safety square".

- **Invisible walls.** By default `collision.glb` also has four upright walls on the edges of the same zone square the map is cut to (the zone size is one value, `DEFAULT_ZONE_SIZE_M`), from the bottom of the map to 1 m above its floor (`INVISIBLE_WALL_HEIGHT_M`). They are not in `map.glb`, so nothing draws them, but a character walking to the edge stops instead of falling off. Each wall faces both ways (16 triangles), so engines that collide with front faces only, like Godot by default, stop it from either side; the walls count in the collision budget. Like the square, this geometry was not measured: it is on by default (`invisible_walls` in `PipelineConfig`) and off per capture with `invisible_walls: false` in `metadata.json` or the app setting Settings → Map → "Invisible walls".

<a id="quality-budgets"></a>

## 📏 Quality budgets (TZ §7, S1 LiDAR)

| Check | Threshold |
| --- | --- |
| 🔺 Visual mesh | ≤ **50 000** triangles (`map.glb`) |
| 🧱 Collision | ≤ **25%** of visual faces and ≥ **100** faces (`collision.glb`) |
| 💾 File size | `map.glb` ≤ 25 MB, `collision.glb` ≤ 8 MB |
| 🧪 Method | `metric_depth_fusion` on success; never `placeholder` |
| 🔁 Reproducibility | Same method; triangle count within **15%** across two runs |

Test cases (saved bundles for review without a LiDAR phone): **S1** success, **N1/N2** fail, **S3** monocular optional. The three are the sample captures on the server (see *For reviewers*). A sample S2 was removed on 4 December 2026: it held the same recording as S1 in another zip.

## 📁 Layout

<details open>
<summary>Source tree of <code>src/nvc/</code></summary>

```text
src/nvc/
├── constants.py   # zone size, capture mode, autotune defaults
├── platform/      # optional-import and Open3D capability guards
├── ingest/        # video, frames, metadata, poses
├── reconstruct/   # depth, fusion (metric, monocular), TSDF, zone crop, meshing, hole capping, frame colours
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

</details>

## 🚫 Out of scope (this package / diploma)

Custom depth-model training, photoreal textures, full game, mandatory Unreal demo, Android as acceptance platform. Godot GLB import notes are Should; LOD is Could.

## ✅ Tests

The full block is in *Tests and coverage* above. Extra check, as in CI:
`pip-audit --skip-editable` (known advisories in the installed dependencies).

---

<div align="center">
<sub><b>NVC Maps</b> · <a href="https://github.com/KalashnikovKV/nvc-capture">📱 nvc-capture</a> · <b>⚙️ neuralVideoCartography</b> · <a href="https://github.com/KalashnikovKV/nvc-walk">🌐 nvc-walk</a></sub>
</div>
