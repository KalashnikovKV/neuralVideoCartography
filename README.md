# neuralVideoCartography

Python-пакет: **video → игровая 3D-карта**.

Принимает видео, возвращает упрощённый mesh (GLB), collision, manifest и report. Capture UX, игровая логика и Unity-интеграция — вне scope этого репозитория.

Подробнее: [docs/VISION_AND_ARCHITECTURE.md](docs/VISION_AND_ARCHITECTURE.md) · [docs/IMPLEMENTATION_SUMMARY.md](docs/IMPLEMENTATION_SUMMARY.md) · [docs/MOBILE_APP_REQUIREMENTS.md](docs/MOBILE_APP_REQUIREMENTS.md)

## Установка

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[full,dev]"
```

> **Реальная реконструкция** требует `[full]` (OpenCV, Open3D, PyTorch, Transformers).  
> Depth: **Depth Anything V2 Small** (Hugging Face), с MPS на Mac.

## Использование

### CLI

**Обязательно:** `video` + `poses.json` (ARKit на iOS или ARCore на Android).

```bash
nvc build ~/Downloads/scan.mp4 --poses ~/Downloads/poses.json --out ./map_artifact
nvc validate ./map_artifact
```

Формат poses: [schemas/poses.schema.json](schemas/poses.schema.json), пример: [examples/sample_run/poses.example.json](examples/sample_run/poses.example.json).

### Python API

```python
from nvc import build_map

artifact = build_map("video.mp4", "map_artifact", poses="poses.json")
print(artifact.report.status)
```

## Структура

```text
src/nvc/
├── ingest/       # валидация и приём video (+ optional poses)
├── reconstruct/  # грубая геометрия из video
├── simplify/     # упрощение mesh
├── export/       # запись GLB, manifest, report
├── types/        # Config, MapArtifact, BuildReport
├── pipeline.py   # build_map()
└── cli.py        # nvc build | validate
```

## Статус

Pipeline: **video → keyframes → Depth Anything V2 → point cloud fusion → Poisson mesh → GLB**.

Без `[full]` или при ошибке реконструкции — fallback на placeholder-комнату.

## Тесты

```bash
pytest
```
