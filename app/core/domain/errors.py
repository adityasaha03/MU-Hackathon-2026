"""Typed domain errors mapping 1:1 to Problem Statement §12 ErrorCode shapes."""

from __future__ import annotations

from app.core.domain.enums import ErrorCode


class DomainError(Exception):
    """Base domain error serializing to the mandatory §12 JSON shape."""

    def __init__(
        self,
        code: ErrorCode,
        message: str,
        detail: str,
        http_status: int = 400,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail
        self.http_status = http_status

    def to_dict(self) -> dict[str, str]:
        """Serialize to exact §12 error body: {error, message, detail}."""
        return {
            "error": self.code.value,
            "message": self.message,
            "detail": self.detail,
        }


class InvalidInputError(DomainError):
    """400/422 validation error."""

    def __init__(self, message: str, detail: str, http_status: int = 422) -> None:
        super().__init__(ErrorCode.INVALID_INPUT, message, detail, http_status=http_status)


class NotFoundError(DomainError):
    """404 unknown entity error (never coerce unknown IDs)."""

    def __init__(self, message: str, detail: str) -> None:
        super().__init__(ErrorCode.NOT_FOUND, message, detail, http_status=404)


class ForbiddenError(DomainError):
    """403 RBAC permission error naming required permission and holder roles."""

    def __init__(self, message: str, detail: str) -> None:
        super().__init__(ErrorCode.FORBIDDEN, message, detail, http_status=403)


class ApprovalRequiredError(DomainError):
    """409 missing human approval error."""

    def __init__(self, message: str, detail: str) -> None:
        super().__init__(ErrorCode.APPROVAL_REQUIRED, message, detail, http_status=409)


class InvalidStateTransitionError(DomainError):
    """409 illegal §9 state transition error."""

    def __init__(self, message: str, detail: str) -> None:
        super().__init__(ErrorCode.INVALID_STATE_TRANSITION, message, detail, http_status=409)


class RecentHumanChangeError(DomainError):
    """409 recent human change (<=30m) or declared emergency error."""

    def __init__(self, message: str, detail: str) -> None:
        super().__init__(ErrorCode.RECENT_HUMAN_CHANGE, message, detail, http_status=409)


class SelfHealConflictError(DomainError):
    """409 GitOps self-healing controller ownership conflict."""

    def __init__(self, message: str, detail: str) -> None:
        super().__init__(ErrorCode.SELF_HEAL_CONFLICT, message, detail, http_status=409)


class VerificationRequiredError(DomainError):
    """409 closure attempted without recorded verification."""

    def __init__(self, message: str, detail: str) -> None:
        super().__init__(ErrorCode.VERIFICATION_REQUIRED, message, detail, http_status=409)


class DependencyUnavailableError(DomainError):
    """503 external AI or telemetry dependency unavailable."""

    def __init__(self, message: str, detail: str) -> None:
        super().__init__(ErrorCode.DEPENDENCY_UNAVAILABLE, message, detail, http_status=503)
