# neuralVideoCartography — vision and architecture

Architecture for the map-building core of **A System for Creating 3D Game Maps from Video**, aligned with the diploma blueprint and technical specification (TZ).

*Last updated: September 2026*

---

## 1. Idea

A short phone capture of a real surface patch (default **~80×80 cm**) becomes a simplified **game map package**: visual mesh, collision, metrics. Processing is local CLI today and **server-side** in the diploma; the result is opened in a **browser** (walk on collision + source frame), not as a full game.

Recognisability of layout beats photoreal detail. Character size for demos is chosen by the presenter/importer — the pipeline keeps **sensor meters**.

---

## 2. System composition (TZ / blueprint)

| Part | Responsibility |
|------|----------------|
| **Capture** (`nvc-capture`) | Expo / RN / ARKit + LiDAR; zone; preflight; bundle |
| **Build core** (this repo) | Keyframes → LiDAR depth → cloud → mesh → clean → simplify → package |
| **Service (diploma)** | FastAPI + worker queue; PostgreSQL; object storage |
| **Browser (diploma)** | Upload, job list + status filter, report, walk on `collision.glb` |
| **Delivery (diploma)** | OpenAPI 3, secret-free image, CI ≥70%, public URL, Terraform |

CLI `nvc build` / `nvc validate` remains how the worker runs the core.

### Timeline

| Phase | Scope |
|-------|--------|
| **Before diploma** | Capture app + local pipeline. No cloud, no browser viewer. Mesh is centered in sensor meters; extent is not rescaled. |
| **During diploma** | Server + DB + storage + React walk; sensor-scale only; OpenAPI / CI / Terraform. Practice = business analysis. |
| **After diploma** | Phone upload; Android in acceptance; textures / LOD / own depth model. Game + mandatory Unreal stay out. |

---

## 3. Package scope

### In

| Module | Role |
|--------|------|
| Ingest | Video, poses, metadata, depth index |
| Reconstruct | Metric LiDAR (primary), monocular if configured, fusion, zone/floor crop, mesh |
| Simplify | Visual ≤ 50k tris; collision ≤ 25% and ≥ 100 faces |
| Export | Five-file package + report |
| Validate | `nvc validate` vs quality budgets |

### Out

Full game, mandatory Unreal, custom depth training, photoreal textures, Android as acceptance, admin panel. Godot import notes = Should; LOD = Could.

**Hard rules:** no placeholder geometry on failure; no gameplay rescale of the mesh; poses required on the acceptance path.

---

## 4. Contracts

### Input (LiDAR acceptance)

```text
video.mp4          # 10–30 s, H.264
poses.json         # schema 1.0.0, Y-up, meters — required
metadata.json      # capture_mode=map_zone, intrinsics, zone_anchor, depth
depth/             # metric LiDAR frames
```

Zone default **0.8 m**; soft span **≤ 0.92 m**; path **≥ 0.28 m**; yaw **≥ 90°**.

OpenAPI (diploma) documents the same bundle including depth in LiDAR mode.

### Output

```text
map_artifact/
├── map.glb
├── collision.glb
├── manifest.json    # units, Y-up, centering note, method
├── bounds.json
└── report.json      # success | fail + metrics
```

Format: glTF 2.0 / GLB, meters, Y-up.

---

## 5. Pipeline

```text
bundle
  → keyframes + pose binding
  → point cloud (meters, Y-up)
  → zone / floor crop
  → mesh
  → clean + simplify
  → package
```

Primary method: `metric_depth_fusion`. Depth Anything V2 only if selected (S3). Missing poses → `fail` (N2).

---

## 6. Test set (TZ §4)

| ID | Intent |
|----|--------|
| S1 / S2 | Default-zone LiDAR scenes → `success` |
| S3 | No depth + monocular config → optional |
| N1 | Bad duration / no orbit → `fail` |
| N2 | Bad poses → `fail` |

Reviewers use saved bundles + web UI; a LiDAR device is not required for system demo.

---

## 7. Quality (TZ §7)

S1/S2 must meet Q1–Q9 for diploma acceptance (Q6/Q8/Q9 need the service + SPA). Pipeline-side focus now: Q1–Q5, Q7 shape, fail on N1/N2, never `placeholder`.

---

## 8. Stack

| Layer | Choice |
|-------|--------|
| Capture | Expo, React Native, ARKit, LiDAR device |
| Core | Python, OpenCV, NumPy, PyTorch, Open3D, trimesh, scikit-image |
| Depth | LiDAR metric; Depth Anything V2 reserve |
| Service (diploma) | FastAPI, worker, PostgreSQL/SQLAlchemy, object storage |
| Client (diploma) | React SPA |
| Delivery | GitHub Actions, multi-stage image, Compose, Terraform |

---

## 9. Risks (from TZ)

| Risk | Mitigation |
|------|------------|
| Unrecognisable mesh | Small zone, required poses, fail instead of junk geometry |
| Reviewer without LiDAR phone | Saved test bundles + browser path |
| Compute cost | Configurable zone; keyframe / point caps |
| Bad capture | Preflight + report reason; reshoot |

---

## 10. Decisions checklist

- [x] Core package = transform only  
- [x] Map zone default 0.8 m / `capture_mode: map_zone`  
- [x] LiDAR acceptance; monocular config-only  
- [x] Poses required  
- [x] Five-file package, Y-up meters  
- [x] Sensor meters only: center the mesh, do not rescale it  
- [ ] Service + SPA + OpenAPI + Terraform (diploma)  

---

*Aligned with diploma blueprint / TZ — September 2026*
