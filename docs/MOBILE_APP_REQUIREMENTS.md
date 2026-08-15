# Требования к мобильному приложению (MVP)

Что capture app **обязан** отдавать пакету `neuralVideoCartography` **прямо сейчас**, чтобы собрать карту.

Схема poses: [../schemas/poses.schema.json](../schemas/poses.schema.json)  
Пример: [../examples/sample_run/poses.example.json](../examples/sample_run/poses.example.json)

---

## 1. Одна задача MVP

**Записать video + точные camera poses → передать в `nvc build`.**

Без poses карта **не строится** (by design).

```text
capture app                         nvc package
────────────                        ───────────
video.mp4        ──┐
                   ├──►  nvc build video.mp4 --poses poses.json --out map_artifact
poses.json       ──┘
```

---

## 2. Обязательный выход

### 2.1 `video.mp4` (или `.mov`)

| Параметр | Требование |
|----------|------------|
| Формат | MP4 (H.264) предпочтительно; MOV с iPhone — ок |
| Длительность | 15–60 сек для MVP |
| Содержание | Медленный обход комнаты: пол + стены + углы |
| Стабильность | Без монтажа, один непрерывный клип |

### 2.2 `poses.json` — **обязателен**

Platform-neutral JSON. iOS (ARKit) и Android (ARCore) конвертируют свои poses **в один формат**.

---

## 3. Формат `poses.json`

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
      "transform": [
        [r11, r12, r13, tx],
        [r21, r22, r23, ty],
        [r31, r32, r33, tz],
        [0,   0,   0,   1 ]
      ]
    }
  ]
}
```

### Поля

| Поле | Обязательно | Описание |
|------|-------------|----------|
| `schema_version` | ✅ | Всегда `"1.0.0"` |
| `coordinate_system.up_axis` | ✅ | Всегда `"Y"` |
| `coordinate_system.units` | ✅ | Всегда `"meters"` |
| `coordinate_system.convention` | ✅ | Всегда `"camera_to_world"` |
| `source` | рекомендуется | `"arkit"` / `"arcore"` / `"unknown"` |
| `frames` | ✅ | Минимум **2** записи |
| `frames[].timestamp_sec` | ✅ | Секунды от **старта записи video** |
| `frames[].transform` | ✅ | Матрица 4×4, row-major |

### Что такое `camera_to_world`

4×4 матрица переводит точку из системы **камеры** в **мировую** (Y-up, метры):

```text
P_world = transform @ P_camera
```

Capture app отвечает за корректную конвертацию из ARKit / ARCore в эту систему.

---

## 4. Критично: синхронизация timestamps

**`timestamp_sec` в poses = время от начала записи video.**

Пакет берёт keyframes из video и для каждого ищет pose с ближайшим timestamp (интерполяция SLERP).

| Правило | Значение |
|---------|----------|
| Максимальный разрыв pose ↔ video frame | **0.25 сек** (настраивается в nvc) |
| Если pose дальше | `PoseValidationError`, карта не строится |

### Что должен делать capture app

1. Зафиксировать **общий t=0** в момент старта записи video **и** tracking session  
2. Каждый ARFrame / ARCore frame → `{ timestamp_sec, transform }`  
3. Timestamps **монотонно растут**, без дубликатов  
4. Poses покрывают **весь** интервал video (от 0 до duration)

---

## 5. Частота poses

| Параметр | MVP |
|----------|-----|
| Минимум poses | **2** (схема) |
| Рекомендуется | **30–60 Hz** (каждый ARKit/ARCore frame) |
| На практике | Чем чаще — тем точнее интерполяция |

Пакет сам выбирает ~12 keyframes из video (`keyframe_interval_sec ≈ 0.5`).  
Poses нужны **чаще**, чтобы интерполяция между ними была точной.

---

## 6. Координаты: iOS vs Android

Оба SDK должны экспортировать **одинаковый** `poses.json`.

| | iOS (ARKit) | Android (ARCore) |
|---|-------------|------------------|
| `source` | `"arkit"` | `"arcore"` |
| SLAM | ARSession + ARFrame.camera.transform | Session.update → Camera.getPose() |
| Конвертация | ARKit world → Y-up meters → 4×4 row-major | ARCore pose → Y-up meters → 4×4 row-major |
| Timestamp | `ARFrame.timestamp` синхронизирован со стартом video | `Frame.timestamp` / elapsed realtime |

**Важно:** проверить, что `up_axis: Y` и `meters` совпадают с тем, что ожидает nvc.  
ARKit/ARCore могут использовать другую handedness — конвертация **на стороне app**.

---

## 7. Опционально: `metadata.json`

Пока **не обязателен**, но полезен для отладки:

```json
{
  "device_model": "iPhone 15 Pro",
  "os_version": "iOS 18",
  "video_fps": 30,
  "video_width": 1920,
  "video_height": 1080,
  "duration_sec": 32.5,
  "horizontal_fov_deg": 62.0,
  "recorded_at": "2026-08-06T12:00:00Z"
}
```

`horizontal_fov_deg` позже может улучшить back-projection в nvc (сейчас default 62°).

---

## 8. Bundle для передачи в nvc

Минимальный набор файлов после одной съёмки:

```text
capture_2026-08-06_001/
├── video.mp4
└── poses.json
```

Передача на Mac / сервер — любым способом (AirDrop, upload, USB).

Запуск:

```bash
nvc build capture_2026-08-06_001/video.mp4 \
  --poses capture_2026-08-06_001/poses.json \
  --out ./map_artifact
```

---

## 9. Что **не нужно** в MVP capture app

| Не нужно сейчас | Когда |
|-----------------|-------|
| Overlay зоны съёмки | v2 UX |
| Подсказки «обойдите комнату» | v2 UX |
| Upload в облако | когда будет backend |
| In-app просмотр 3D карты | Unity / viewer |
| Unity integration | отдельный adapter |
| Редактирование / placement | игра |

**MVP capture app = recorder + pose logger.**

---

## 10. Preflight на стороне app (рекомендуется)

До отправки в nvc проверить:

- [ ] video файл существует и > 5 сек  
- [ ] poses.json валиден по schema  
- [ ] ≥ 2 pose frames  
- [ ] timestamps от 0 до ~duration video  
- [ ] нет gap > 0.5 сек между соседними poses  
- [ ] tracking не терялся дольше 1 сек (ARKit: `trackingState == .normal`)

Если preflight fail → «переснимите», не отправлять в nvc.

---

## 11. Acceptance criteria (готово, когда)

Capture app MVP считается готовым, если:

1. Одна кнопка «Запись» → `video.mp4` + `poses.json`  
2. `nvc build` с этими файлами → `method: depth_fusion` в manifest  
3. `map.glb` **узнаваемо** похож на снятую комнату (субъективно)  
4. iOS и Android отдают **один и тот же** JSON schema  

---

## 12. Checklist для разработчика capture app

```
[ ] ARSession / ARCore Session стартует до записи video
[ ] t=0 общий для video и poses
[ ] poses пишутся каждый AR frame (~30-60 Hz)
[ ] transform = camera_to_world, 4x4, row-major, meters, Y-up
[ ] poses.json соответствует schema 1.0.0
[ ] source = "arkit" | "arcore"
[ ] Файлы сохраняются локально, можно передать на Mac
[ ] Тестовый прогон: nvc build → map_artifact без PoseValidationError
```

---

## 13. Связанные документы

| Документ | Содержание |
|----------|------------|
| [VISION_AND_ARCHITECTURE.md](VISION_AND_ARCHITECTURE.md) | Общая архитектура |
| [IMPLEMENTATION_SUMMARY.md](IMPLEMENTATION_SUMMARY.md) | Что сделано в пакете |
| [../schemas/poses.schema.json](../schemas/poses.schema.json) | JSON Schema poses |
| [../README.md](../README.md) | Запуск nvc |

---

*Последнее обновление: август 2026*
