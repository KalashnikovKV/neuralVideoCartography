# neuralVideoCartography

Core of **A System for Creating 3D Game Maps from Video**: a Python pipeline that turns a phone capture bundle into a game-engine map package.

**Canonical requirements** (Russian diploma docs): blueprint + technical specification for the full system (mobile capture → server build → browser walk). This repository is the **map-building core**; the capture app lives in [nvc-capture](https://github.com/KalashnikovKV/nvc-capture).

Docs: [VISION_AND_ARCHITECTURE.md](docs/VISION_AND_ARCHITECTURE.md) · [IMPLEMENTATION_SUMMARY.md](docs/IMPLEMENTATION_SUMMARY.md) · [MOBILE_APP_REQUIREMENTS.md](docs/MOBILE_APP_REQUIREMENTS.md)

## Role in the system

| Stage | What exists here |
|-------|------------------|
| **Before diploma (now)** | Local CLI / Python API: bundle → five-file package. Poses required. LiDAR primary; monocular only if enabled in config. No cloud upload, no browser viewer in this repo. |
| **During diploma (planned)** | Same pipeline runs inside a **worker container** behind FastAPI + job queue. Geometry stays in **sensor meters** (legacy large-mesh shrink removed). PostgreSQL + object storage hold jobs and packages. React SPA: upload, job list/status filter, report, walk on `collision.glb` with a source frame beside the mesh. OpenAPI 3, secret-free image, CI (≥70% business-logic coverage), public URL, Terraform. |
| **After diploma** | Direct upload from phone; Android in acceptance; textures / LOD / custom depth model. Full game and mandatory Unreal demo stay **out of scope**. |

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
  --metadata ~/Downloads/capture/metadata.json \
  --out ./map_artifact

nvc validate ./map_artifact
```

`nvc validate` checks the package against quality budgets (see below).

Useful flags:

- `--no-autotune` — skip capture-aware tuning from metadata / poses
- `--no-metric-depth` — force monocular even if LiDAR frames exist (config override)

Poses: [schemas/poses.schema.json](schemas/poses.schema.json)  
Metadata: [schemas/metadata.schema.json](schemas/metadata.schema.json)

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

Default zone: **80×80 cm** (`capture_mode: "map_zone"`, `DEFAULT_ZONE_SIZE_M = 0.8`). Zone size is configurable; larger zones cost more compute. Soft horizontal span limit for acceptance: **≤ 0.92 m**.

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
- Export in **sensor meters**; mesh may be **centered** (recorded in manifest). Gameplay character scale is chosen by the importer, not by this pipeline.
- **Legacy:** if max extent > 8 m, mesh is still scaled to 6 m — **remove this for diploma acceptance**.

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
├── platform/      # Open3D capability guards
├── ingest/        # video, frames, metadata, poses
├── reconstruct/   # depth, fusion, zone crop, meshing
├── simplify/      # visual + collision budgets
├── export/        # five-file package writers
├── schemas/
├── types/
├── pipeline.py
└── cli.py         # nvc build | validate
```

## Out of scope (this package / diploma)

Custom depth-model training, photoreal textures, full game, mandatory Unreal demo, Android as acceptance platform. Godot GLB import notes are Should; LOD is Could.

## Tests

```bash
pytest
```
