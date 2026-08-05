# neuralVideoCartography — видение и архитектура

Документ фиксирует итоги проектирования: цели, границы пакета, контракты и план развития.

---

## 1. Идея

На основе видео с телефона строить **игровую 3D-карту** — не цифровой двойник помещения, а **узнаваемое пространство**, по которому игрок понимает: «это то место, которое я снимал».

Карта используется в играх: ходьба, коллизии, navmesh, размещение игровых объектов (сундуки и т.д.) — но **вся игровая логика живёт вне этого пакета**.

---

## 2. Scope пакета

### Одна задача

**Video → map.**

Пакет принимает видео (и опционально метаданные) и возвращает файлы готовой упрощённой карты + отчёт о качестве.

### Что входит

| Модуль | Назначение |
|--------|------------|
| **Ingest** | Приём видео, опционально poses/metadata, базовая валидация |
| **Reconstruct** | Грубая геометрия из видео (depth fusion, sparse geometry) |
| **Simplify** | Упрощение до узнаваемой карты (decimation, merge плоскостей, фильтр шума) |
| **Export** | Запись mesh, collision, manifest, report |
| **Config** | Параметры pipeline (лимиты полигонов, пороги качества) |

Публичный интерфейс:

- **Python API** — `build_map(video, config) -> MapArtifact`
- **CLI** — тонкая обёртка для CI и ручных прогонов (`nvc build ...`)

### Что не входит

| Компонент | Где живёт |
|-----------|-----------|
| Capture app (камера, overlay зоны съёмки) | Отдельное мобильное приложение |
| Ограничение зоны съёмки (UX рамки, подсказки) | Мобильное приложение |
| Auto-placement объектов (сундуки, враги) | Игра или отдельный tooling |
| In-game редактор для игрока | Конкретная игра |
| Unity / Unreal adapters | Отдельные репозитории или папки в играх |
| HTTP API / очередь задач | Отдельный сервис-обёртка (`nvc-service`) |
| Demo game | Отдельный проект |

---

## 3. Принципы качества карты

| Важно | Не важно |
|-------|----------|
| Пропорции и планировка | Пиксель-в-пиксель совпадение с реальностью |
| Крупные ориентиры (углы, проходы, мебель) | Мелкий декор, фотoreal текстуры |
| Проходимость и логика пространства | Высокополигональный mesh |
| Узнаваемость по силуэту и layout | Gaussian Splatting / тяжёлая фотограмметрия |

**Метрика успеха:** игрок заходит и узнаёт место, а не сравнивает текстуру стены с оригиналом.

Упрощение геометрии — **осознанное**: decimation до target budget, merge coplanar faces, удаление мелких артеfactов, отдельный упрощённый collision mesh.

> Примечание: «кубическая карта» обсуждалась как **иллюстрация принципа упрощения**, а не как требование к стилю. Финальный mesh — low/medium poly, не обязательно block/voxel.

---

## 4. Разделение ответственности

```text
┌─────────────────────┐     video (+ optional poses)     ┌──────────────────────────┐
│  Mobile capture app │ ───────────────────────────────► │  neuralVideoCartography  │
│  (iOS / Android)    │                                  │  (video → map)           │
└─────────────────────┘                                  └────────────┬─────────────┘
        │                                                               │
        │ overlay зоны, подсказки,                                      │ map.glb + manifest + report
        │ preflight «переснимите»                                       ▼
        │                                                      ┌─────────────────┐
        │                                                      │  Unity / другие │
        │                                                      │  игры           │
        └──────────────────────────────────────────────────────│  (import + gameplay)
                                                               └─────────────────┘
```

### Мобильное приложение

- Overlay зоны, которую нужно снять
- Подсказки: скорость, обход, покрытие
- Запись видео
- Опционально: ARKit/ARCore poses
- Preflight до отправки (blur, покрытие, длительность)

### Пакет

- Принимает **готовое видео** (минимальный контракт)
- Строит карту, не зная про UI камеры
- Отдаёт success/fail в `report.json`

### Игра (Unity и др.)

- Импортирует `map.glb`, `collision.glb`
- NavMesh bake, gameplay, placement, multiplayer
- Опционально: тонкий Editor adapter для автоматического setup сцены

---

## 5. Контракт входа

### Минимум (v1)

```text
video.mp4
```

### Опционально (улучшает качество)

```text
poses.json      # траектория камеры (ARKit / ARCore)
metadata.json   # fps, resolution, device, duration
```

### Config (параметры pipeline)

```text
max_triangles       # лимит полигонов визуального mesh
min_coverage        # порог покрытия для success
depth / fusion params
```

**Зона съёмки (bounds) в пакет не передаётся** — пользователь снимает нужную область под контролем мобильного приложения. При необходимости optional `bounds` можно добавить позже без смены архитектуры.

---

## 6. Контракт выхода

```text
map_artifact/
├── manifest.json    # версия pipeline, schema_version, checksums, scale/orientation
├── map.glb          # упрощённый визуальный mesh
├── collision.glb    # упрощённый mesh для физики
├── bounds.json      # вычисленный объём карты (output)
└── report.json      # success | fail, coverage, warnings, similarity hints
```

### manifest.json

- `schema_version` — semver схемы артеfactа
- `pipeline_version` — версия nvc
- Единицы: **метры**, ориентация: **Y-up** (или явно documented)
- Checksums файлов

### report.json

- `status`: `success` | `fail` | `warning`
- Причины fail: мало coverage, сильный blur, недостаточно parallax
- Метрики для показа пользователю в приложении

Опционально позже: `navmesh.obj` или `navmesh_hints.json` как производная геометрии.

---

## 7. Pipeline (внутренняя логика)

```text
Video (+ optional poses)
    → Extract keyframes
    → Depth / sparse geometry
    → Fuse geometry
    → Simplify (decimate, merge planes, denoise)
    → Export GLB + manifest + report
```

### Технологический фокус

- **Ядро:** monocular depth + fusion (Open3D, numpy)
- **Опционально:** poses из ARKit; лёгкий visual odometry
- **Не в MVP:** COLMAP как основной путь, Gaussian Splatting, texture baking

### Два уровня quality gate

1. **Mobile preflight** — экономит трафик и время («переснимите до отправки»)
2. **Package report** — универсальная проверка («из этого видео карту не построить»)

---

## 8. Переиспользование в Unity

Пакет **не встраивается в Unity как Python**. Unity — consumer готовых файлов.

### Сценарии интеграции

| Сценарий | Описание |
|----------|----------|
| **Offline** | Video → nvc на сервере/ПК → `map.glb` в Assets / Addressables |
| **Cloud** | App upload → backend `nvc build` → Unity runtime download |
| **Editor tool** | Отдельный mini-adapter: import GLB, auto colliders, layers |

### Импорт в Unity

- GLB через **glTFast**, **UnityGLTF** или FBX-конвертация в CI
- `collision.glb` → MeshCollider / отдельный layer
- NavMesh bake в Unity по collision mesh

### Несколько игр — один pipeline

```text
nvc (один раз)
  ├── Unity Game A
  ├── Unity Game B
  └── Unreal / Web (тот же GLB + manifest)
```

---

## 9. Отдельный пакет — решение

**Вывод:** вынос transform в отдельный пакет — **правильное направление**, если планируется несколько игр и отдельное capture app.

**Но:** не гнаться за PyPI day one. Этапы:

| Этап | Действие |
|------|----------|
| **1 (сейчас)** | Модуль в `neuralVideoCartography` с чистым API и контрактом выхода |
| **2** | Golden tests, стабильный artifact 4–6 недель без ломающих изменений |
| **3** | PyPI + Docker image, когда pipeline предсказуем |
| **4** | HTTP service как обёртка, если нужен cloud |

**Критерий «пора публиковать»:** pipeline стабилен на 3+ видео, формат выхода не меняется каждую неделю, есть вторая consumer-система (игра или capture app).

---

## 10. Структура репозитория

```text
neuralVideoCartography/
├── src/nvc/
│   ├── ingest/
│   ├── reconstruct/
│   ├── simplify/
│   ├── export/
│   └── types/           # MapArtifact, Config, Report
├── schemas/             # JSON Schema: manifest, report
├── tests/
│   ├── golden/          # video fixture → expected artifact
│   └── unit/
├── examples/
│   └── sample_run/      # одно видео + config + ожидаемый output
├── docs/
│   └── VISION_AND_ARCHITECTURE.md   # этот документ
├── pyproject.toml
└── README.md
```

---

## 11. MVP

| # | Цель | Результат |
|---|------|-----------|
| **M1** | Proof of pipeline | Video → coarse mesh → `map.glb` |
| **M2** | Production artifact | Simplify + collision + manifest + report |
| **M3** | Quality gate | Fail с понятной причиной в report |
| **M4** | Poses support | Optional ARKit poses улучшают fusion |
| **M5** | Reproducibility | Golden tests + Docker image |

Capture app и Unity adapter — **параллельно**, вне scope этого репозитория.

---

## 12. Стек

| Слой | Технология |
|------|------------|
| Core pipeline | Python 3.11+ |
| Depth / ML | PyTorch / ONNX (Depth Anything, MiDaS и аналоги) |
| Geometry | Open3D, trimesh, numpy |
| Export | GLB/GLTF |
| CLI / packaging | pyproject.toml, optional Docker |
| Deploy worker | Docker (CUDA optional extras) |

---

## 13. Риски и митигация

| Риск | Митигация |
|------|-----------|
| Карта «не узнаваема» | Similarity hints в report; ручной approve в игре на раннем этапе |
| Depth без AR poses плохой | Рекомендовать poses из capture app; warning в report |
| Mesh тяжёлый для мобилок | Жёсткий `max_triangles`, отдельный collision |
| Scope creep (placement, Unity) | Жёсткая граница: только video → map |
| Преждевременный PyPI | Сначала качество pipeline и golden tests |

---

## 14. Решения (checklist)

- [x] Пакет = **только** преобразование video → map
- [x] Узнаваемость важнее детализации
- [x] Зона съёмки — на стороне мобильного приложения
- [x] Игры и placement — вне пакета
- [x] Unity reuse через **GLB + manifest + report**, не через встроенный Python
- [x] Отдельный репозиторий для transform — да; публикация — когда pipeline стабилен

---

*Последнее обновление: август 2026*
