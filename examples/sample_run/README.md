# Sample run

Минимальный пример вызова pipeline (stub-реализация).

## CLI

```bash
# из корня репозитория, после pip install -e ".[dev]"
touch examples/sample_run/input.mp4
nvc build examples/sample_run/input.mp4 --out examples/sample_run/output
nvc validate examples/sample_run/output
```

## Python API

```python
from pathlib import Path

from nvc import build_map

artifact = build_map("examples/sample_run/input.mp4", "examples/sample_run/output")
print(artifact.report.status)
```

## Config

См. `config.example.yaml` — параметры pipeline для будущей поддержки config-файла в CLI.
