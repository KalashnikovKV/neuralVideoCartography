"""The API reference in docs/api/reference: the OpenAPI document and a Markdown page from it.

Both are generated from the routes, so they cannot drift from the code: ``nvc-service
api-docs`` writes them and a test fails while the committed copies differ from the code.
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Any

REFERENCE_DIR = Path("docs/api/reference")
SPEC_FILE = "openapi.json"
PAGE_FILE = "endpoints.md"
METHODS = ("get", "post", "put", "patch", "delete")


def document() -> dict[str, Any]:
    """The OpenAPI document of the API; no database, broker or cache is reached."""
    from nvc.service.api import create_app
    from nvc.service.settings import Settings

    with tempfile.TemporaryDirectory() as storage:
        settings = Settings(
            # The engine is created but never connects.
            database_url="postgresql://openapi@localhost/none",
            storage_dir=Path(storage),
            public_url="http://localhost:8000",
            web_dir=None,
            secure_cookies=False,
        )
        return create_app(settings).openapi()


def spec_text(spec: dict[str, Any]) -> str:
    return json.dumps(spec, ensure_ascii=False, indent=2) + "\n"


def write(root: Path) -> list[Path]:
    """Write both files under ``root`` (the repository); returns their paths."""
    spec = document()
    folder = root / REFERENCE_DIR
    folder.mkdir(parents=True, exist_ok=True)
    files = {SPEC_FILE: spec_text(spec), PAGE_FILE: page(spec)}
    for name, text in files.items():
        (folder / name).write_text(text, encoding="utf-8")
    return [folder / name for name in files]


# --- The Markdown page -------------------------------------------------------------------


def _ref_name(ref: str) -> str:
    return ref.rsplit("/", 1)[-1]


def type_of(schema: dict[str, Any]) -> str:
    """A short type for a table: `Job`, `string \\| null`, `array of Job`, `"queued" \\| …`."""
    if "$ref" in schema:
        name = _ref_name(schema["$ref"])
        return f"[`{name}`](#{name.lower()})"
    if "anyOf" in schema:
        return " \\| ".join(type_of(part) for part in schema["anyOf"])
    if "enum" in schema:
        return " \\| ".join(f"`{json.dumps(value)}`" for value in schema["enum"])
    if "const" in schema:
        return f"`{json.dumps(schema['const'])}`"
    kind = schema.get("type", "any")
    if kind == "array":
        if "prefixItems" in schema:
            return "[" + ", ".join(type_of(item) for item in schema["prefixItems"]) + "]"
        return f"array of {type_of(schema.get('items', {}))}"
    if kind == "string" and "format" in schema:
        return f"string ({schema['format']})"
    return str(kind)


def _cell(text: str) -> str:
    return " ".join(text.split()).replace("|", "\\|")


def _json_block(value: Any) -> list[str]:
    return ["```json", json.dumps(value, ensure_ascii=False, indent=2), "```"]


def _access(operation: dict[str, Any], spec: dict[str, Any]) -> str:
    requirements = operation.get("security")
    if not requirements:
        return "open: no credentials"
    schemes = spec["components"]["securitySchemes"]
    names = []
    for requirement in requirements:
        for name in requirement:
            scheme = schemes[name]
            how = (
                "`Authorization: Bearer <device key>`"
                if scheme["type"] == "http"
                else f"cookie `{scheme['name']}`"
            )
            names.append(f"{name} ({how})")
    return " or ".join(names)


def _examples(media: dict[str, Any]) -> list[tuple[str, Any]]:
    if "examples" in media:
        return [(name, example["value"]) for name, example in media["examples"].items()]
    if "example" in media:
        return [("", media["example"])]
    return []


def _schema_example(schema: dict[str, Any], spec: dict[str, Any]) -> Any | None:
    """The first example of a schema or of the schema it refers to, or of its items."""
    if "$ref" in schema:
        schema = spec["components"]["schemas"][_ref_name(schema["$ref"])]
    if schema.get("examples"):
        return schema["examples"][0]
    if schema.get("type") == "array":
        item = _schema_example(schema.get("items", {}), spec)
        return [item] if item is not None else None
    return None


def _operation(path: str, method: str, op: dict[str, Any], spec: dict[str, Any]) -> list[str]:
    lines = [f"### `{method.upper()} {path}`", "", f"**{op['summary']}** · `{op['operationId']}`"]
    if op.get("description"):
        lines += ["", op["description"]]
    lines += ["", f"Access: {_access(op, spec)}."]

    parameters = op.get("parameters", [])
    if parameters:
        lines += [
            "",
            "| Parameter | In | Type | Required | Description |",
            "| --- | --- | --- | --- | --- |",
        ]
        for item in parameters:
            lines.append(
                f"| `{item['name']}` | {item['in']} | {type_of(item.get('schema', {}))} | "
                f"{'yes' if item.get('required') else 'no'} | "
                f"{_cell(item.get('description', ''))} |"
            )

    body = op.get("requestBody")
    if body:
        for content_type, media in body["content"].items():
            schema = media.get("schema", {})
            lines += ["", f"Request body (`{content_type}`): {type_of(schema)}."]
            if "$ref" in schema and content_type == "multipart/form-data":
                fields = spec["components"]["schemas"][_ref_name(schema["$ref"])]["properties"]
                for name, field in fields.items():
                    lines.append(f"- `{name}`: {_cell(field.get('description', ''))}")
            example = _schema_example(schema, spec)
            if example is not None:
                lines += ["", *_json_block(example)]

    lines += ["", "| Status | Meaning | Body |", "| --- | --- | --- |"]
    for status, response in op["responses"].items():
        content = response.get("content", {})
        bodies = ", ".join(
            f"{type_of(media.get('schema', {}))} (`{content_type}`)"
            for content_type, media in content.items()
        )
        lines.append(f"| {status} | {_cell(response['description'])} | {bodies or '—'} |")

    for status, response in op["responses"].items():
        for content_type, media in response.get("content", {}).items():
            if content_type != "application/json":
                continue
            examples = _examples(media) or [
                ("", example)
                for example in [_schema_example(media.get("schema", {}), spec)]
                if example is not None
            ]
            for name, value in examples:
                title = f"{status} {name.replace('_', ' ')}".strip()
                lines += ["", f"<details><summary>{title}</summary>", "", *_json_block(value)]
                lines += ["", "</details>"]
    return lines


def _schema(name: str, schema: dict[str, Any]) -> list[str]:
    lines = [f"### {name}", ""]
    if schema.get("description"):
        lines += [schema["description"], ""]
    properties = schema.get("properties", {})
    required = set(schema.get("required", []))
    if properties:
        lines += ["| Field | Type | Required | Description |", "| --- | --- | --- | --- |"]
        for field, spec in properties.items():
            lines.append(
                f"| `{field}` | {type_of(spec)} | {'yes' if field in required else 'no'} | "
                f"{_cell(spec.get('description', ''))} |"
            )
    if schema.get("examples"):
        lines += ["", "Example:", "", *_json_block(schema["examples"][0])]
    return lines + [""]


def page(spec: dict[str, Any]) -> str:
    """The endpoint reference as Markdown, grouped by tag like Swagger UI."""
    info = spec["info"]
    lines = [
        f"# {info['title']} {info['version']} — endpoint reference",
        "",
        "Generated from the code by `nvc-service api-docs`; do not edit by hand. The same "
        f"content as [`{SPEC_FILE}`]({SPEC_FILE}) (OpenAPI {spec['openapi']}), which Swagger UI "
        "shows at `/api/docs` when the service runs with `NVC_API_DOCS=1`.",
        "",
        "Servers: "
        + ", ".join(f"`{server['url']}` ({server['description']})" for server in spec["servers"])
        + ".",
        "",
        "## Contents",
        "",
    ]
    operations: dict[str, list[tuple[str, str, dict[str, Any]]]] = {}
    for path, item in spec["paths"].items():
        for method in METHODS:
            if method in item:
                tag = item[method].get("tags", ["Other"])[0]
                operations.setdefault(tag, []).append((path, method, item[method]))
    for tag in spec["tags"]:
        lines.append(f"- {tag['name']}")
        for path, method, op in operations.get(tag["name"], []):
            anchor = f"{method}-{path}".lower().replace("/", "").replace("{", "").replace("}", "")
            lines.append(f"  - [`{method.upper()} {path}`](#{anchor}) — {op['summary']}")
    lines += ["- [Data models](#data-models)", ""]

    for tag in spec["tags"]:
        lines += [f"## {tag['name']}", "", tag["description"], ""]
        for path, method, op in operations.get(tag["name"], []):
            lines += _operation(path, method, op, spec) + [""]

    lines += ["## Data models", ""]
    for name, schema in spec["components"]["schemas"].items():
        lines += _schema(name, schema)
    return "\n".join(lines).rstrip() + "\n"
