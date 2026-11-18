"""The browser client served by the API itself, when it is not deployed behind its own nginx."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

from nvc.service.security import SPA_CSP


def web_router(web_dir: Path) -> APIRouter:
    """Files of the built client; any other path is a route of the single-page app."""
    root = web_dir.resolve()
    router = APIRouter()

    @router.get("/{path:path}", include_in_schema=False)
    def web(path: str) -> FileResponse:
        if path.startswith("api/"):
            raise HTTPException(404)
        file = (root / path).resolve()
        if path and root in file.parents and file.is_file():
            return FileResponse(file)
        return FileResponse(root / "index.html", headers={"content-security-policy": SPA_CSP})

    return router
