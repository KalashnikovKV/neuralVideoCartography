# Сводка реализации

Документ фиксирует, что сделано в репозитории `neuralVideoCartography` на текущий момент.

*Обновлено: август 2026*

---

## 1. Цель проекта

Python-пакет **video → игровая 3D-карта** для использования в iOS, Android и Unity.

- **В scope:** ingest → depth → fusion → mesh → export (GLB + JSON)
- **Вне scope:** capture UI, игровая логика, Unity runtime, placement объектов

Подробное видение: [VISION_AND_ARCHITECTURE.md](VISION_AND_ARCHITECTURE.md)

---

## 2. Структура репозитория

```text
neuralVideoCartography/
├── src/nvc/                 # Python-пакет
│   ├── ingest/              # валидация video, извлечение keyframes (OpenCV)
│   ├── reconstruct/         # depth, poses, fusion, meshing
│   ├── simplify/            # decimation visual + collision mesh
│   ├── export/              # GLB, manifest, bounds, report
│   ├── types/               # PipelineConfig, MapArtifact, BuildReport
│   ├── pipeline.py          # build_map()
│   └── cli.py               # nvc build | validate
├── schemas/                 # JSON Schema: manifest, report, poses
├── tests/unit/              # pytest
├── examples/sample_run/     # примеры poses.json, config (не runtime)
├── docs/                    # документация
├── map_artifact/            # output последних прогонов (gitignored)
├── pyproject.toml
└── README.md
```

---

## 3. Что реализовано

### 3.1 Каркас пакета

- [x] `pyproject.toml`, editable install (`pip install -e ".[full,dev]"`)
- [x] CLI: `nvc build`, `nvc validate`
- [x] Python API: `build_map(video, output_dir, poses=...)`
- [x] Контракт выхода: `map.glb`, `collision.glb`, `manifest.json`, `bounds.json`, `report.json`
- [x] JSON Schema для manifest и report
- [x] Unit-тесты (10 passed)

### 3.2 Pipeline реконструкции

| Этап | Реализация |
|------|------------|
| Ingest | OpenCV: keyframes, fps, duration, downscale до 960px |
| Depth | **Depth Anything V2 Small** (Hugging Face Transformers), MPS/CUDA/CPU |
| Poses | **Обязательный** `poses.json`, интерполяция по `timestamp_sec` (SLERP) |
| Fusion | Back-projection depth → colored point cloud |
| Mesh | Voxel occupancy + **marching cubes** (scikit-image) |
| Simplify | Quadric decimation (trimesh), отдельный collision mesh |
| Export | GLB + manifest с `reconstruction_method` |

### 3.3 Эволюция (что пробовали и заменили)

| Было | Стало | Причина |
|------|-------|---------|
| Placeholder-комната (box) | Depth fusion | MVP → реальная геометрия |
| MiDaS (torch.hub) | Depth Anything V2 | Современнее, без timm warning |
| Open3D Poisson | Marching cubes | Segfault на Mac при 150k+ points |
| Heuristic orbit poses | **Обязательные poses.json** | Каша без точной траектории камеры |

### 3.4 Poses — обязательное требование

- Heuristic / угадывание траектории **удалено**
- Без `--poses` → `PosesRequiredError`
- Универсальный формат для **ARKit (iOS)** и **ARCore (Android)**
- Схема: [../schemas/poses.schema.json](../schemas/poses.schema.json)
- Пример: [../examples/sample_run/poses.example.json](../examples/sample_run/poses.example.json)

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
    { "timestamp_sec": 0.0, "transform": [[4x4]] }
  ]
}
```

---

## 4. Зависимости

### Базовые (`pip install -e .`)

- numpy, pydantic, trimesh

### Полный pipeline (`pip install -e ".[full,dev]"`)

- opencv-python-headless
- open3d
- torch, torchvision
- transformers, accelerate
- scikit-image
- pytest, ruff

---

## 5. Как запускать

```bash
cd ~/Projects/neuralVideoCartography
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[full,dev]"

nvc build path/to/video.mp4 --poses path/to/poses.json --out ./map_artifact
nvc validate ./map_artifact
```

Прогресс в терминале: `[1/4] depth …` → `[4/4] mesh …`

---

## 6. Результаты тестовых прогонов

### Успешный прогон (без poses, старая версия)

- Video: `~/Downloads/IMG_5861.MOV`
- `method: depth_fusion`, mesh ~129k verts / 293k faces
- **Качество:** неузнаваемая «каша» (кольцо) — poses были угаданы

### Текущее состояние

- Тот же MOV **без poses.json больше не соберётся** — by design
- Для нормальной карты нужен capture app с ARKit/ARCore

---

## 7. Архитектурные решения (зафиксированы)

| Решение | Статус |
|---------|--------|
| Пакет = только video → map | ✅ |
| Unity/Android/iOS через универсальный контракт | ✅ |
| Poses точные, с телефона | ✅ обязательны |
| Зона съёмки — в mobile app | ✅ вне пакета |
| VO / heuristic poses | ❌ не делаем |
| Placement / игры | ❌ вне репо |

---

## 8. Что дальше (не сделано)

1. **Capture app iOS** — ARKit video + export `poses.json`
2. **Capture app Android** — ARCore, тот же JSON
3. **Привязка pose timestamp ↔ video clock** — синхронизация на стороне capture
4. **Unity adapter** — import `map.glb` + collision setup
5. **Cloud worker** — Docker + API для `nvc build`
6. **Качество mesh** — tuning voxel_size, coverage, similarity score

---

## 9. Известные ограничения

- Python 3.9+ (протестировано на 3.9, macOS ARM)
- Первый запуск качает Depth Anything V2 (~100 MB)
- Meshing чувствителен к `voxel_size` и числу points
- Без точных poses качественная комната **невозможна**
- `ffmpeg` не обязателен, но полезен для downscale video вручную

---

## 10. Файлы документации

| Файл | Содержание |
|------|------------|
| [VISION_AND_ARCHITECTURE.md](VISION_AND_ARCHITECTURE.md) | Видение, границы, контракты |
| [IMPLEMENTATION_SUMMARY.md](IMPLEMENTATION_SUMMARY.md) | Этот документ — что сделано |
| [../README.md](../README.md) | Быстрый старт |
| [../schemas/](../schemas/) | JSON Schema |
| [../examples/sample_run/](../examples/sample_run/) | Примеры poses/config |
