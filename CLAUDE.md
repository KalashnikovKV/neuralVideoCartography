# neuralVideoCartography

Python pipeline: phone capture bundle (video + poses + metadata + LiDAR depth) → five-file map package
(`map.glb`, `collision.glb`, `manifest.json`, `bounds.json`, `report.json`). Capture app: `../nvc-capture`.
Requirements source of truth: `../diplom-docs-2026-09-27/explain/` (TZ wins on conflicts).

## Commands

```bash
source .venv/bin/activate          # Python 3.12 venv (Homebrew python@3.12); install: pip install -e ".[full,service,worker,dev]"
pytest                             # tests/unit (pipeline), tests/integration (service on real PG/Redis/RabbitMQ), tests/contract (API document)
pytest tests/unit/test_fusion.py   # single file
ruff check src tests && ruff format src tests
nvc build <video.mp4> --poses poses.json --metadata metadata.json
nvc validate nvc-results/<run>
docker compose up --build          # Postgres + migrate + API + worker + web client from ../nvc-walk (needs .env)
docker compose --profile test up -d db-test redis-test rabbitmq-test   # then NVC_TEST_DATABASE_URL=postgresql://postgres@127.0.0.1:55432/postgres NVC_TEST_REDIS_URL=redis://127.0.0.1:56379/0 NVC_TEST_RABBITMQ_URL=amqp://test:test@127.0.0.1:55672/%2F pytest
nvc-service schema-sql > db/schema.sql        # after changing a migration
```

## Layout

- `src/nvc/pipeline.py`, `cli.py`, `quality.py` — entry points and quality budgets
- `src/nvc/ingest/` video, frames, metadata, depth bundle · `reconstruct/` poses, depth, fusion (shared helpers),
  metric fusion (LiDAR), monocular fallback, TSDF, zone crop, meshing, hole capping, vertex colours from the full-size frames
- `src/nvc/simplify/` visual + collision budgets · `export/` package writer, capture photo · `types/` pydantic config/report/artifact
- `src/nvc/service/` — job service in layers: `api/` (FastAPI routes) → `domain/` (rules, no HTTP/SQL) → `repositories/` (all queries, ORM entities in `models.py` mapped onto `db.py` tables); build worker, `nvc-service` CLI (migrate, links, references, purge, erasure); JSON logs in `logs.py`; build queue in RabbitMQ (`queue.py`), cache and shared rate limits in Redis (`cache.py`), Prometheus metrics (`metrics.py`), monitoring config in `deploy/monitoring/`
- `db/` — Alembic migrations (plain SQL in `UPGRADE`/`DOWNGRADE`), roles init, reference and demo seeds; `docs/database.md` describes the schema
- `schemas/*.json` — poses / metadata / manifest / report contracts
- `docs/` — architecture and implementation notes

## Rules

- Target Python 3.12 (same as the Docker image and CI), line length 100.
- Missing/invalid poses or failed reconstruction → `fail`. Never fabricate a trajectory or placeholder geometry.
  The documented exceptions are the safety square under a built map and the invisible walls on the edges of the zone in
  `collision.glb` (`safety_square`, `invisible_walls`, both on by default, off per capture); README and docs/backend.md
  describe them — keep them in step when they change.
- Geometry stays in sensor meters, Y-up, centered; `geometry_scale` 1.0. Map zone is fixed 0.8 m.
- Budgets: `map.glb` ≤ 50k triangles / 25 MB; collision ≤ 25% of visual faces, ≥ 100 faces, ≤ 8 MB.
- Heavy deps (open3d, torch) are optional — guard imports via `nvc.platform`.
- Dependencies: run `pip-audit` before raising or adding pins; floors in `pyproject.toml` close published advisories.
  `constraints.txt` fixes the exact versions the image installs (CI and the Dockerfile use `-c constraints.txt`):
  to move a package, change its line there, run the tests and `pip-audit`.
- Service DB is PostgreSQL only. Schema changes go through a new migration, then regenerate `db/schema.sql`
  and the dictionary in `docs/database.md` (`nvc-service data-dictionary`), add grants and the
  `PRIVILEGES` entry in `tests/integration/test_database.py`. Rejection texts live in `db/seed/reference.sql`.
- Don't read `nvc-results/`, `.venv/` or `*.glb` unless asked.
