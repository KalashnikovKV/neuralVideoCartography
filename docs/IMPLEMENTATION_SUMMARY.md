# Implementation summary

Status of `neuralVideoCartography` relative to the diploma blueprint / TZ for **A System for Creating 3D Game Maps from Video**.

*Last updated: September 2026*

---

## 1. Goal

**Capture bundle → five-file map package** usable by game engines and (in the diploma) by a browser walk tester.

| In scope (pipeline) | Out of scope |
|---------------------|--------------|
| Ingest, LiDAR/monocular depth, fusion, zone crop, mesh, simplify, export, `nvc validate` | Capture UI, full game, engine-specific scenes as primary output, custom depth training |

Full system (API, PostgreSQL, React SPA, OpenAPI, Terraform) is **diploma work**; this repo remains the reconstruction **core** the worker will invoke (CLI preserved).

---

## 2. Layout

```text
neuralVideoCartography/
├── src/nvc/
│   ├── constants.py         # DEFAULT_ZONE_SIZE_M=0.8, map_zone, autotune
│   ├── platform/            # Open3D guards
│   ├── ingest/
│   ├── reconstruct/         # depth, fusion, zone_crop, meshing, clean-up
│   ├── simplify/            # ≤50k visual; collision ≤25%
│   ├── export/              # map/collision GLB + manifest/bounds/report
│   ├── schemas/
│   ├── types/
│   ├── pipeline.py
│   └── cli.py               # nvc build | validate
├── schemas/
├── tests/
├── docs/
├── mobile/README.md         # pointer to nvc-capture
└── README.md
```

---

## 3. Implemented (before-diploma baseline)

### 3.1 Package

- [x] Editable install, CLI, Python API  
- [x] Output: `map.glb`, `collision.glb`, `manifest.json`, `bounds.json`, `report.json`  
- [x] Required poses; fail without them  
- [x] LiDAR metric depth path (`metric_depth_fusion`)  
- [x] Monocular Depth Anything V2 only when configured  
- [x] Map-zone crop (`map_zone`, default **0.8 m**, `zone_anchor`)  
- [x] Autotune + `--no-autotune`  
- [x] `nvc validate` against package thresholds  
- [x] Unit tests (metadata / unification / CLI / export / simplify)  

### 3.2 Reconstruction stages (TZ §2.1)

| Stage | Status |
|-------|--------|
| Keyframes + pose binding | done |
| LiDAR depth / optional monocular | done |
| Point-cloud fusion + marching cubes | done |
| Zone + floor crop, fragment clean-up | done |
| Visual / collision simplify | done (budgets toward Q2/Q3) |
| Sensor-scale export + centering | centering yes; **legacy 8 m→6 m shrink still present — remove in diploma** |
| No placeholder on failure | target; must stay fail-only for acceptance |

### 3.3 Map-zone unification (current uncommitted track)

| Before | After |
|--------|--------|
| `map_zone_1m`, default 1.0 m | `map_zone`, default **0.8 m** |
| Inline darwin checks | `nvc.platform.open3d` |
| Hard-coded autotune literals | `nvc.constants` |

---

## 4. Diploma backlog (not in this repo yet)

Aligned with blueprint “during diploma” / TZ F10–F15, F21–F23, Q8–Q9:

1. Remove `_center_and_scale` shrink (extent > 8 m → 6 m); keep sensor meters only  
2. FastAPI + worker process + job queue  
3. PostgreSQL (captures, jobs, metrics, file URLs) + object storage for packages  
4. React SPA: upload, job list with status filter, report, collision walk + source frame  
5. OpenAPI 3 (bundle with LiDAR depth, status, five-file package, API key, idempotency key)  
6. Secret-free multi-stage image, Compose (API + worker + DB), GitHub Actions, coverage ≥ **70%**, public URL, Terraform  

Practice deliverable is **business analysis**, not the finished service.

---

## 5. Quality gates (TZ §7)

Verified on LiDAR cases **S1/S2**; **N1/N2** must fail; **S3** optional.

| ID | Threshold |
|----|-----------|
| Q1 | `success` / `fail`; method ≠ `placeholder` |
| Q2 | Visual ≤ **50 000** triangles |
| Q3 | Collision ≤ **25%** of visual and ≥ **100** faces |
| Q4 | `map.glb` ≤ 25 MB, `collision.glb` ≤ 8 MB |
| Q5 | Both GLBs load in glTF validator / browser |
| Q6 | Browser character stands ≥ 5 s and walks edge-to-edge (diploma SPA) |
| Q7 | Two runs: same method, triangles within **15%** |
| Q8 | Public URL end-to-end (diploma) |
| Q9 | ≥ **70%** business-logic coverage (diploma CI) |

---

## 6. How to run (local)

```bash
pip install -e ".[full,dev]"

nvc build path/to/video.mp4 \
  --poses path/to/poses.json \
  --metadata path/to/metadata.json \
  --out ./map_artifact

nvc validate ./map_artifact
pytest
```

---

## 7. Decisions

| Decision | Status |
|----------|--------|
| Package = transform core | yes |
| Poses required | yes |
| LiDAR primary; monocular config-only | yes |
| Zone UX in nvc-capture | yes |
| Sensor meters; no gameplay rescale | diploma target (remove 8→6) |
| Full game / Unreal mandatory / custom depth train | won't |
| Android acceptance | after diploma |

---

## 8. Related docs

| File | Content |
|------|---------|
| [VISION_AND_ARCHITECTURE.md](VISION_AND_ARCHITECTURE.md) | System architecture |
| [MOBILE_APP_REQUIREMENTS.md](MOBILE_APP_REQUIREMENTS.md) | Capture contract |
| [../README.md](../README.md) | Quick start |
