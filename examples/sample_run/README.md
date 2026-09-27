# Sample run

Minimal wiring example for the pipeline core of **A System for Creating 3D Game Maps from Video**.

Poses (and for acceptance, metadata + LiDAR depth) are **required**. Stub files here only check CLI wiring — use an `nvc-capture` bundle for a real `metric_depth_fusion` run.

## CLI

```bash
# from repo root, after: pip install -e ".[full,dev]"
nvc build /path/to/capture/video.mp4 \
  --poses /path/to/capture/poses.json \
  --metadata /path/to/capture/metadata.json \
  --out examples/sample_run/output

nvc validate examples/sample_run/output
```

Example poses shape: [poses.example.json](poses.example.json)

`nvc validate` checks package budgets from the diploma TZ (visual ≤ 50k tris, collision ≤ 25% of visual, etc.).

## Python API

```python
from nvc import build_map

artifact = build_map(
    "video.mp4",
    "examples/sample_run/output",
    poses="poses.json",
    metadata="metadata.json",
)
print(artifact.report.status)
```

## Config

See `config.example.yaml` for pipeline parameters (YAML config is a Must in the TZ; CLI support continues to expand).

## Diploma note

Local `nvc build` is the before-diploma path and the worker entrypoint during the diploma. Browser upload, job queue, and collision walk live outside this sample.
