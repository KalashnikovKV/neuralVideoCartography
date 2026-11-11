# neuralVideoCartography

Python pipeline: phone capture bundle (video + poses + metadata + LiDAR depth) → five-file map package
(`map.glb`, `collision.glb`, `manifest.json`, `bounds.json`, `report.json`). Capture app: `../nvc-capture`.
Requirements source of truth: `../diplom-docs-2026-09-27/explain/` (TZ wins on conflicts).

## Commands

```bash
source .venv/bin/activate          # Python 3.9 venv; install: pip install -e ".[full,dev]"
pytest                             # tests/unit, pythonpath=src
pytest tests/unit/test_fusion.py   # single file
ruff check src tests && ruff format src tests
nvc build <video.mp4> --poses poses.json --metadata metadata.json
nvc validate nvc-results/<run>
nvc-service api | worker          # job service, SQLite + var/ without env
docker compose up --build          # Postgres + API + worker + web client from ../nvc-walk (own image)
```

## Layout

- `src/nvc/pipeline.py`, `cli.py`, `quality.py` — entry points and quality budgets
- `src/nvc/ingest/` video, frames, metadata, depth bundle · `reconstruct/` poses, depth, fusion, TSDF, zone crop, meshing
- `src/nvc/simplify/` visual + collision budgets · `export/` package writer · `types/` pydantic config/report/artifact
- `src/nvc/service/` — FastAPI job service, build worker, `nvc-service` CLI (links, references, purge)
- `schemas/*.json` — poses / metadata / manifest / report contracts
- `docs/` — architecture and implementation notes

## Rules

- Target Python 3.9 (no `match`, no `X | Y` types at runtime), line length 100.
- Missing/invalid poses or failed reconstruction → `fail`. Never fabricate a trajectory or placeholder geometry.
- Geometry stays in sensor meters, Y-up, centered; `geometry_scale` 1.0. Map zone is fixed 0.8 m.
- Budgets: `map.glb` ≤ 50k triangles / 25 MB; collision ≤ 25% of visual faces, ≥ 100 faces, ≤ 8 MB.
- Heavy deps (open3d, torch) are optional — guard imports via `nvc.platform`.
- Service routes keep `Optional[...]` in signatures: FastAPI evaluates them at runtime on 3.9.
- Don't read `nvc-results/`, `.venv/` or `*.glb` unless asked.
