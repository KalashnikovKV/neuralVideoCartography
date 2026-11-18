"""Domain errors as HTTP answers, in one table: the same ``{"detail": ...}`` as any error."""

from __future__ import annotations

from fastapi import Request
from fastapi.responses import JSONResponse

from nvc.service.domain.errors import (
    DomainError,
    Gone,
    Invalid,
    NotAllowed,
    NotFound,
    NotReady,
    NotSignedIn,
    TooLarge,
    TooMany,
)

STATUS: dict[type[DomainError], int] = {
    Invalid: 400,
    NotSignedIn: 401,
    NotAllowed: 403,
    NotFound: 404,
    NotReady: 409,
    Gone: 410,
    TooLarge: 413,
    TooMany: 429,
}


async def domain_error(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, DomainError)
    return JSONResponse({"detail": exc.detail}, status_code=STATUS[type(exc)])
