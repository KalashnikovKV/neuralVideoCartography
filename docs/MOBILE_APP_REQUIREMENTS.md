# Mobile capture requirements

Contract between the capture app and `neuralVideoCartography`, aligned with the diploma technical specification (TZ) and blueprint for **A System for Creating 3D Game Maps from Video**.

Schemas: [poses](../schemas/poses.schema.json) · [metadata](../schemas/metadata.schema.json)  
Reference app: [nvc-capture](https://github.com/KalashnikovKV/nvc-capture)

---

## 1. Goal

**Record a bounded surface patch on a LiDAR device → export a validated bundle → feed `nvc build` (locally now; via FastAPI / browser in the diploma).**

- Default zone: **80×80 cm** (`capture_mode: "map_zone"`)
- Acceptance platform: **iOS / iPadOS** with LiDAR
- Poses **required**; metric depth **required** for LiDAR acceptance
- Monocular without depth only if nvc config enables it (S3; not acceptance)
- Before diploma: **no** cloud upload and **no** in-app map viewer from this app

```text
capture app                         nvc (now CLI / later worker)
────────────                        ──────────────────────────
video.mp4          ──┐
poses.json         ──┤
metadata.json      ──┼──►  nvc build … → five-file map package
depth/ (LiDAR)     ──┘
```

---

## 2. Required outputs

### 2.1 `video.mp4` (or `.mov`)

| Parameter | Requirement (TZ §4.3) |
|-----------|------------------------|
| Format | H.264 in MP4 preferred; MOV OK |
| Duration | **10–30 s**, one continuous clip |
| Content | Floor / table / mock-up patch; **no close-up faces** in test set |
| Orbit | Path ≥ **0.28 m**, yaw ≥ **90°**, span ≤ **0.92 m** |

### 2.2 `poses.json` — required

Schema **1.0.0**, meters, Y-up, `camera_to_world`, timestamps from video start. Missing or broken poses → pipeline **`fail`** (case N2). No heuristic trajectory recovery on the acceptance path.

### 2.3 `metadata.json` — required for map zone

| Field | Notes |
|-------|--------|
| `capture_mode` | `"map_zone"` (legacy `"map_zone_1m"` is **not** map-zone in nvc) |
| `camera_intrinsics` | Real fx/fy/cx/cy + resolution |
| `zone_anchor` | Locked square: `size_m` (default **0.8**), `center`, optional `transform` |
| `floor_plane` | Recommended on LiDAR |
| `depth` | `{ "available": true/false, ... }` |

### 2.4 `depth/` — required for LiDAR acceptance (S1/S2)

Metric frames + confidence + `index.json`, time-aligned with video/poses. Without suitable depth in LiDAR mode → unsuitable input.

---

## 3. `poses.json` format

```json
{
  "schema_version": "1.0.0",
  "coordinate_system": {
    "up_axis": "Y",
    "units": "meters",
    "convention": "camera_to_world"
  },
  "source": "arkit",
  "frames": [
    {
      "timestamp_sec": 0.0,
      "transform": [[4, 4, "row-major"]]
    }
  ]
}
```

Capture owns ARKit/ARCore → this frame. Recommended rate **30–60 Hz**. Max pose↔keyframe gap in nvc defaults to **0.25 s**.

---

## 4. Zone, scale, preflight

| Rule | Value |
|------|--------|
| Default zone | **0.8 × 0.8 m** (configurable) |
| Soft span limit | **≤ 0.92 m** |
| Orbit path | **≥ 0.28 m** |
| Yaw coverage | **≥ 90°** |
| Duration | **10–30 s** |
| Shoot height (guidance) | ~0.5–0.8 m — not a hard fail |
| Gameplay scale | Chosen by map importer; pipeline does **not** rescale for a character |

Preflight fails closed (reshoot) on N1-style input: too short/long, static camera, zone too large, tracking gaps.

Screens to support (TZ practice / F24): record, bundle check, error + reshoot.

---

## 5. Bundle layout

```text
capture_YYYY-MM-DD_HHMMSS/
├── video.mp4
├── poses.json
├── metadata.json
└── depth/
    ├── index.json
    ├── 000000.depth
    └── 000000.conf
```

```bash
nvc build …/video.mp4 --poses …/poses.json --metadata …/metadata.json --out ./map_artifact
nvc validate ./map_artifact
```

---

## 6. Test cases the bundle must support

| ID | Bundle | Expected |
|----|--------|----------|
| S1 / S2 | Full LiDAR bundle, default zone | `success`, `metric_depth_fusion` |
| S3 | No depth, monocular enabled in nvc | Optional path; not acceptance |
| N1 | Bad duration / no orbit | `fail` |
| N2 | Broken / missing poses | `fail` with pose reason |

Reviewers can use **saved bundles** + the diploma web UI; a LiDAR phone is not required for system acceptance demos.

---

## 7. Out of MVP / out of diploma acceptance

| Item | Status |
|------|--------|
| Cloud upload from phone | After diploma (during diploma: browser upload) |
| In-app 3D map / game | Out — browser walk is separate |
| Android as acceptance | After diploma |
| Custom depth training, Unreal mandatory, full game | Won't |

---

## 8. Acceptance (capture side)

1. Record → complete LiDAR bundle with `capture_mode: "map_zone"`  
2. Preflight enforces TZ §4.3 / §4.4  
3. `nvc build` → `metric_depth_fusion`, package passes visual/collision budgets  
4. Same poses/metadata schemas on any secondary Android plumbing  

---

## 9. Related docs

| Doc | Content |
|-----|---------|
| [VISION_AND_ARCHITECTURE.md](VISION_AND_ARCHITECTURE.md) | System + package architecture |
| [IMPLEMENTATION_SUMMARY.md](IMPLEMENTATION_SUMMARY.md) | Pipeline status |
| [../README.md](../README.md) | How to run nvc |

---

*Last updated: September 2026 — aligned with diploma TZ / blueprint*
