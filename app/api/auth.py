"""Server-side 6-role RBAC and HMAC-SHA256 token auth for FastAPI (REQ-013, REQ-014)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time
from collections.abc import Callable, Coroutine
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any

import yaml
from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel

from app.adapters.storage.postgres import _read_dotenv_values
from app.core.domain.enums import Role
from app.core.domain.errors import ForbiddenError, InvalidInputError

_DEFAULT_DEV_SECRET = "cha-bagan-local-dev-hmac-secret-change-me"


@dataclass(frozen=True, slots=True)
class RoleDefinition:
    """Role metadata loaded from config/roles.yaml."""

    role: Role
    actor_id: str
    display_name: str
    permissions: frozenset[str]


@dataclass(frozen=True, slots=True)
class Principal:
    """Authenticated request principal resolved from Bearer token or dev header."""

    actor_id: str
    role: Role
    display_name: str
    permissions: frozenset[str]


def _load_role_definitions(config_dir: Path | None = None) -> dict[Role, RoleDefinition]:
    path = (config_dir or Path("config")) / "roles.yaml"
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    roles_cfg = raw.get("roles", {})
    result: dict[Role, RoleDefinition] = {}
    for role_key, cfg in roles_cfg.items():
        role_enum = Role(str(role_key))
        result[role_enum] = RoleDefinition(
            role=role_enum,
            actor_id=str(cfg["actor_id"]),
            display_name=str(cfg["display_name"]),
            permissions=frozenset(str(p) for p in cfg.get("permissions", [])),
        )
    return result


ROLE_DEFINITIONS: dict[Role, RoleDefinition] = _load_role_definitions()


def _get_signing_secret() -> str:
    dotenv = _read_dotenv_values()
    secret = os.environ.get("AUTH_SIGNING_SECRET") or dotenv.get("AUTH_SIGNING_SECRET")
    if secret and len(secret.strip()) >= 8:
        return secret.strip()
    return _DEFAULT_DEV_SECRET


def _dev_header_enabled() -> bool:
    dotenv = _read_dotenv_values()
    raw = os.environ.get("AUTH_DEV_HEADER") or dotenv.get("AUTH_DEV_HEADER") or "true"
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(encoded: str) -> bytes:
    padding = "=" * (-len(encoded) % 4)
    return base64.urlsafe_b64decode(encoded + padding)


def issue_token(
    role: Role,
    actor_id: str | None = None,
    *,
    secret: str | None = None,
    ttl_seconds: int = 86_400,
) -> str:
    """Issue an HMAC-SHA256 signed bearer token for a seeded role."""
    role_def = ROLE_DEFINITIONS[role]
    payload = {
        "actor_id": actor_id or role_def.actor_id,
        "role": role.value,
        "exp": int(time.time()) + ttl_seconds,
    }
    payload_b64 = _b64url_encode(
        json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    )
    key = (secret or _get_signing_secret()).encode("utf-8")
    sig = hmac.new(key, payload_b64.encode("ascii"), hashlib.sha256).digest()
    return f"{payload_b64}.{_b64url_encode(sig)}"


def verify_token(token: str, *, secret: str | None = None) -> Principal:
    """Verify HMAC-SHA256 bearer token and return Principal or raise 401."""
    if "." not in token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Malformed bearer token.",
        )
    payload_b64, sig_b64 = token.split(".", 1)
    key = (secret or _get_signing_secret()).encode("utf-8")
    expected_sig = _b64url_encode(
        hmac.new(key, payload_b64.encode("ascii"), hashlib.sha256).digest()
    )
    if not hmac.compare_digest(sig_b64, expected_sig):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid bearer token signature.",
        )

    try:
        payload = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
        exp = int(payload["exp"])
        role = Role(str(payload["role"]))
        actor_id = str(payload["actor_id"])
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid bearer token payload.",
        ) from exc

    if exp < int(time.time()):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Bearer token has expired.",
        )

    role_def = ROLE_DEFINITIONS[role]
    return Principal(
        actor_id=actor_id,
        role=role,
        display_name=role_def.display_name,
        permissions=role_def.permissions,
    )


async def get_current_principal(request: Request) -> Principal:
    """Resolve authenticated Principal from Authorization Bearer token or X-Demo-Role."""
    auth_header = request.headers.get("Authorization")
    if auth_header:
        parts = auth_header.split(" ", 1)
        if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Authorization header must use Bearer <token> format.",
            )
        return verify_token(parts[1].strip())

    if _dev_header_enabled():
        demo_role = request.headers.get("X-Demo-Role")
        if demo_role:
            try:
                role = Role(demo_role.strip())
            except ValueError as exc:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail=f"Unknown X-Demo-Role '{demo_role}'.",
                ) from exc
            role_def = ROLE_DEFINITIONS[role]
            return Principal(
                actor_id=role_def.actor_id,
                role=role,
                display_name=role_def.display_name,
                permissions=role_def.permissions,
            )

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Authentication required. Provide Bearer token or POST /auth/switch-role.",
    )


def holders_for_permission(
    permission: str,
    *,
    extra_roles: tuple[Role, ...] = (),
) -> tuple[str, ...]:
    """Return sorted role values that hold a given RBAC permission."""
    holders = {
        role.value
        for role, defn in ROLE_DEFINITIONS.items()
        if permission in defn.permissions or role in extra_roles
    }
    return tuple(sorted(holders))


def require_permission(
    permission: str,
    *,
    extra_roles: tuple[Role, ...] = (),
) -> Callable[[Principal], Coroutine[Any, Any, Principal]]:
    """FastAPI dependency enforcing 401 authentication followed by 403 RBAC permission."""

    async def _dependency(
        principal: Annotated[Principal, Depends(get_current_principal)],
    ) -> Principal:
        if permission not in principal.permissions and principal.role not in extra_roles:
            holders = ", ".join(holders_for_permission(permission, extra_roles=extra_roles))
            raise ForbiddenError(
                f"Role '{principal.role.value}' lacks permission '{permission}'.",
                (
                    f"Required permission '{permission}' is held by role(s): {holders}. "
                    f"Switch role via POST /auth/switch-role."
                ),
            )
        return principal

    return _dependency


class SwitchRoleRequest(BaseModel):
    """Body for POST /auth/switch-role."""

    role: str
    actor_id: str | None = None


router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/switch-role")
async def switch_role(request: Request) -> dict[str, Any]:
    """Switch active seeded demo role and issue a signed HMAC bearer token."""
    try:
        raw = await request.json()
    except Exception as exc:
        raise InvalidInputError(
            "Invalid JSON request body.",
            "Provide JSON body {'role': '<seeded_role>'}.",
        ) from exc

    if not isinstance(raw, dict) or not raw.get("role"):
        raise InvalidInputError(
            "Missing required field 'role'.",
            f"Field 'role' must be one of: {', '.join(r.value for r in Role)}.",
        )

    role_raw = str(raw["role"]).strip()
    try:
        role = Role(role_raw)
    except ValueError as exc:
        raise InvalidInputError(
            f"Unknown role '{role_raw}'.",
            f"Field 'role' must be one of: {', '.join(r.value for r in Role)}.",
        ) from exc

    role_def = ROLE_DEFINITIONS[role]
    actor_id = str(raw["actor_id"]).strip() if raw.get("actor_id") else role_def.actor_id
    token = issue_token(role, actor_id=actor_id)
    return {
        "actor_id": actor_id,
        "role": role.value,
        "token": token,
        "permissions": sorted(role_def.permissions),
    }


@router.get("/me")
async def auth_me(
    principal: Annotated[Principal, Depends(get_current_principal)],
) -> dict[str, Any]:
    """Return authenticated principal actor_id, role, and permission list."""
    return {
        "actor_id": principal.actor_id,
        "role": principal.role.value,
        "permissions": sorted(principal.permissions),
    }
