"""Mandated §12 5-step validation helpers and canonical {error, message, detail} handlers."""

from __future__ import annotations

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.domain.enums import ErrorCode
from app.core.domain.errors import DomainError, InvalidInputError

_HTTP_STATUS_CODE_MAP: dict[int, str] = {
    status.HTTP_400_BAD_REQUEST: ErrorCode.INVALID_INPUT.value,
    status.HTTP_401_UNAUTHORIZED: "UNAUTHORIZED",
    status.HTTP_403_FORBIDDEN: ErrorCode.FORBIDDEN.value,
    status.HTTP_404_NOT_FOUND: ErrorCode.NOT_FOUND.value,
    status.HTTP_409_CONFLICT: ErrorCode.INVALID_STATE_TRANSITION.value,
    status.HTTP_422_UNPROCESSABLE_ENTITY: ErrorCode.INVALID_INPUT.value,
    status.HTTP_503_SERVICE_UNAVAILABLE: ErrorCode.DEPENDENCY_UNAVAILABLE.value,
}


def error_envelope(error: str, message: str, detail: str) -> dict[str, str]:
    """Build exact Problem Statement §12 JSON error body."""
    return {
        "error": error,
        "message": message,
        "detail": detail,
    }


async def parse_json_body[TModel: BaseModel](
    request: Request, model_cls: type[TModel]
) -> TModel:
    """Parse and validate JSON body AFTER auth/RBAC dependencies run.

    Guarantees 401 -> 403 -> 422 -> 404 -> 409 validation ordering.
    """
    try:
        payload = await request.json()
    except Exception as exc:
        raise InvalidInputError(
            "Malformed or empty JSON request body.",
            "Send a valid JSON object matching the endpoint schema.",
        ) from exc

    if not isinstance(payload, dict):
        raise InvalidInputError(
            "Request body must be a JSON object.",
            "Wrap request parameters in a JSON object.",
        )

    try:
        return model_cls.model_validate(payload)
    except ValidationError as exc:
        errors = exc.errors()
        if errors:
            first_err = errors[0]
            loc = ".".join(str(part) for part in first_err.get("loc", ())) or "body"
            msg = str(first_err.get("msg", "validation error"))
        else:
            loc = "body"
            msg = "validation error"
        raise InvalidInputError(
            f"Invalid field '{loc}'.",
            f"Correct field '{loc}': {msg}.",
        ) from exc


def register_exception_handlers(app: FastAPI) -> None:
    """Install §12 error-envelope handlers on the FastAPI app."""

    @app.exception_handler(DomainError)
    async def _domain_error_handler(_request: Request, exc: DomainError) -> JSONResponse:
        return JSONResponse(status_code=exc.http_status, content=exc.to_dict())

    @app.exception_handler(RequestValidationError)
    async def _validation_error_handler(
        _request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        first = exc.errors()[0] if exc.errors() else {}
        loc = ".".join(str(part) for part in first.get("loc", ())) or "request"
        msg = str(first.get("msg", "validation failed"))
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            content=error_envelope(
                ErrorCode.INVALID_INPUT.value,
                f"Invalid input at '{loc}'.",
                f"Correct '{loc}': {msg}.",
            ),
        )

    @app.exception_handler(StarletteHTTPException)
    async def _http_exception_handler(
        _request: Request, exc: StarletteHTTPException
    ) -> JSONResponse:
        code = _HTTP_STATUS_CODE_MAP.get(exc.status_code, ErrorCode.INVALID_INPUT.value)
        detail = str(exc.detail) if exc.detail else "Request rejected."
        return JSONResponse(
            status_code=exc.status_code,
            content=error_envelope(code, detail, detail),
        )
