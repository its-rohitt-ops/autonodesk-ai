"""Auth routes — demo login and identity (Phase 3 — P3-2).

Routes:
* ``POST /api/v1/auth/demo-login`` — issue a demo access token.
* ``GET /api/v1/auth/me`` — return the authenticated profile.

The demo-login route is only available when ``DEMO_MODE=true``; it accepts
an optional ``email`` and ``role`` and returns a signed HS256 JWT (8h TTL).
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from backend.app.core.config import get_settings
from backend.app.core.security import (
    create_access_token,
    require_role,
)
from backend.app.models.entities import Profile
from backend.app.schemas.common import Role

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


# ── Request / response schemas ──────────────────────────────────────────────


class DemoLoginRequest(BaseModel):
    """Body for ``POST /auth/demo-login``.

    Both fields are optional.  When omitted, the route returns a token for the
    first demo profile found in ``sample_data/profiles.json``.
    """

    email: str | None = Field(default=None, description="Demo profile email")
    role: Role | None = Field(default=None, description="Desired role (admin/agent/viewer)")


class UserResponse(BaseModel):
    """Contract shape for ``User`` in ``docs/API_CONTRACT.md``."""

    id: str
    email: str
    full_name: str | None
    role: Role


class DemoLoginResponse(BaseModel):
    """Response for ``POST /auth/demo-login``."""

    access_token: str
    token_type: str = "bearer"
    user: UserResponse


# ── Demo profile lookup helper ──────────────────────────────────────────────

#: The three demo profiles shipped in ``sample_data/profiles.json``.
#: These are hard-coded for the offline demo; a real deployment uses Supabase.
_DEMO_PROFILES: list[dict[str, str]] = [
    {
        "id": "7029f7ff-2895-59c7-90b0-473d69374127",
        "email": "admin@clouddesk.demo",
        "full_name": "Ada Admin",
        "role": "admin",
    },
    {
        "id": "81d18d49-c678-5d42-8a9b-2a30a975f85b",
        "email": "sam.agent@clouddesk.demo",
        "full_name": "Sam Agent",
        "role": "agent",
    },
    {
        "id": "56441d7a-67ee-5b80-b7c6-f68ad7c6f232",
        "email": "vic.viewer@clouddesk.demo",
        "full_name": "Vic Viewer",
        "role": "viewer",
    },
]


def _find_demo_profile(
    email: str | None,
    role: Role | None,
) -> dict[str, str]:
    """Find a demo profile by email and/or role.

    Returns the first match, or the first profile as a default.
    Raises ``ValueError`` when no profile matches both email and role.
    """
    candidates = _DEMO_PROFILES
    if email:
        candidates = [p for p in candidates if p["email"] == email]
    if role:
        candidates = [p for p in candidates if p["role"] == role.value]
    if not candidates:
        msg = "No demo profile matches the requested email/role"
        raise ValueError(msg)
    return candidates[0]


# ── Routes ──────────────────────────────────────────────────────────────────


@router.post("/demo-login", response_model=DemoLoginResponse)
async def demo_login(body: DemoLoginRequest) -> DemoLoginResponse:
    """Issue a demo access token.

    Only available when ``DEMO_MODE=true``.  The token is an HS256 JWT that
    expires in 8 hours.  Pass ``email`` and/or ``role`` to select a specific
    demo profile; omit both to get the first profile (admin).
    """
    settings = get_settings()
    if not settings.is_demo_mode:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Demo login is only available when DEMO_MODE=true",
        )

    try:
        profile = _find_demo_profile(body.email, body.role)
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No demo profile matches the requested email/role",
        )

    access_token = create_access_token(
        profile["id"],
        profile["email"],
        Role(profile["role"]),
    )
    return DemoLoginResponse(
        access_token=access_token,
        token_type="bearer",
        user=UserResponse(
            id=profile["id"],
            email=profile["email"],
            full_name=profile["full_name"],
            role=Role(profile["role"]),
        ),
    )


# Module-level dependency to avoid B008.
_require_any_authenticated_user = require_role(Role.VIEWER)


@router.get("/me", response_model=UserResponse)
async def get_me(
    profile: Profile = Depends(_require_any_authenticated_user),  # noqa: B008
) -> UserResponse:
    """Return the authenticated profile.

    Requires a valid Bearer token (any role).  The token must belong to an
    active profile in the database.
    """
    return UserResponse(
        id=profile.id,
        email=profile.email,
        full_name=profile.full_name,
        role=profile.role,
    )


__all__ = ["router"]