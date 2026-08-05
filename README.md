# neuralVideoCartography

Python-пакет: **video → игровая 3D-карта**.

Принимает видео, возвращает упрощённый mesh (GLB), collision, manifest и report. Capture UX, игровая логика и Unity-интеграция — вне scope этого репозитория.

Подробнее: [docs/VISION_AND_ARCHITECTURE.md](docs/VISION_AND_ARCHITECTURE.md)

## Установка

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

> На macOS команда `python` часто отсутствует — используйте `python3`.

## Использование

### CLI

Подставьте **реальный путь** к видеофайлу вместо примера:

```bash
# пример: видео с телефона
nvc build ~/Movies/room_scan.mp4 --out ./map_artifact

# или положите файл в проект
nvc build ./my_video.mp4 --out ./map_artifact

nvc validate ./map_artifact
```

### Python API

```python
from nvc import build_map

artifact = build_map("video.mp4", "map_artifact")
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

Текущая версия — **каркас pipeline** с placeholder-геометрией. Реальная реконструкция из video (depth fusion) — следующий этап.

## Тесты

```bash
pytest
```
