"""JWT creation, verification, and role-based access control (Phase 3 — P3-1).

Uses HS256 via the ``PyJWT`` library.  In demo mode the signing key is random per
process (see :meth:`Settings._DEMO_SECRET <backend.app.core.config.Settings>`).
Production must set ``JWT_SECRET`` or ``SUPABASE_JWT_SECRET`` in the environment.

Public helpers
--------------
* :func:`create_access_token` — issue a signed HS256 JWT for a profile.
* :func:`decode_access_token` — verify and decode; returns the payload dict or
  raises ``jwt.InvalidTokenError``.
* :func:`create_demo_token_for_email` — look up a profile by email and issue a
  token (only in demo mode).
* :class:`require_role` — FastAPI dependency that guards a route by minimum role
  rank.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
from fastapi import HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from backend.app.core.config import get_settings
from backend.app.core.database import get_engine
from backend.app.models.entities import Profile
from backend.app.schemas.common import Role

logger = logging.getLogger(__name__)

# ── Token creation ──────────────────────────────────────────────────────────

#: Default token lifetime (matches MEMORY.md locked decision).
_DEFAULT_TOKEN_TTL_HOURS = 8


def create_access_token(
    profile_id: str,
    email: str,
    role: Role,
    *,
    expires_in_hours: int = _DEFAULT_TOKEN_TTL_HOURS,
) -> str:
    """Issue an HS256 JWT for the given profile.

    Parameters
    ----------
    profile_id:
        The profile's UUID primary key (``profiles.id``).
    email:
        The profile's email (``profiles.email``).
    role:
        The profile's role (``profiles.role``).
    expires_in_hours:
        Token lifetime in hours (default 8).

    Returns
    -------
    str
        The signed JWT.
    """
    settings = get_settings()
    now = datetime.now(UTC)
    payload: dict[str, Any] = {
        "sub": profile_id,
        "email": email,
        "role": role.value if isinstance(role, Role) else role,
        "iat": now,
        "exp": now + timedelta(hours=expires_in_hours),
    }
    return jwt.encode(payload, settings.effective_jwt_secret, algorithm="HS256")


# ── Token verification ──────────────────────────────────────────────────────


def decode_access_token(token: str) -> dict[str, Any]:
    """Verify and decode a JWT.

    Raises ``jwt.InvalidTokenError`` (or a subclass — ``ExpiredSignatureError``,
    ``DecodeError``) when the token is invalid, expired or tampered with.

    Parameters
    ----------
    token:
        The raw ``Authorization`` bearer token (without the ``Bearer `` prefix).

    Returns
    -------
    dict[str, Any]
        The decoded payload.
    """
    settings = get_settings()
    return jwt.decode(
        token,
        settings.effective_jwt_secret,
        algorithms=["HS256"],
        options={"require": ["exp", "iat", "sub"]},
    )


# ── Demo token helper (P3-2) ────────────────────────────────────────────────


def create_demo_token_for_email(email: str) -> dict[str, Any]:
    """Create a demo access token for a profile by email.

    Only usable when ``DEMO_MODE=true``; raises ``PermissionError`` otherwise.
    Returns the token string, the profile, and its serialised user info.

    Parameters
    ----------
    email:
        The profile's email address.

    Returns
    -------
    dict[str, Any]
        ``{"access_token": str, "token_type": "bearer", "user": dict}``

    Raises
    ------
    PermissionError
        When ``DEMO_MODE`` is not active.
    ValueError
        When no profile matches the email.
    """
    settings = get_settings()
    if not settings.is_demo_mode:
        msg = "Demo token creation is only available in DEMO_MODE"
        raise PermissionError(msg)

    # Synchronous session for startup-time or simple lookups.
    engine = get_engine()
    with Session(engine.sync_engine) as session:
        stmt = select(Profile).where(Profile.email == email)
        profile: Profile | None = session.scalar(stmt)

    if profile is None:
        msg = f"No profile found for email '{email}'"
        raise ValueError(msg)

    access_token = create_access_token(profile.id, profile.email, profile.role)
    return {
        "access_token": access_token,
        "token_type": "bearer",
        "user": {
            "id": profile.id,
            "email": profile.email,
            "full_name": profile.full_name,
            "role": profile.role.value,
        },
    }


# ── FastAPI dependency ──────────────────────────────────────────────────────
# Rank order: viewer (1) < agent (2) < admin (3).

_ROLE_RANK: dict[str, int] = {
    Role.VIEWER.value: 1,
    Role.AGENT.value: 2,
    Role.ADMIN.value: 3,
}


class require_role:
    """FastAPI dependency that enforces a minimum role rank.

    Usage::

        @router.get("/admin-only")
        async def admin_endpoint(profile: Profile = Depends(require_role(Role.ADMIN))):
            ...

    The dependency extracts the JWT from the ``Authorization`` header, decodes it,
    looks up the matching ``Profile`` in the database, and checks the role rank.

    Raises ``401`` when the token is missing/invalid, ``403`` when the profile's
    role is below the required rank.
    """

    def __init__(self, minimum: Role) -> None:
        self.minimum = minimum
        self._minimum_rank = _ROLE_RANK[minimum.value]

    async def __call__(self, request: Request) -> Profile:
        # 1. Extract the bearer token.
        auth = request.headers.get("Authorization", "")
        if not auth.startswith("Bearer "):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Missing or malformed Authorization header",
            )
        token = auth.removeprefix("Bearer ").strip()

        # 2. Decode the token.
        try:
            payload = decode_access_token(token)
        except jwt.ExpiredSignatureError:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Token has expired",
            )
        except jwt.InvalidTokenError:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or tampered token",
            )

        profile_id: str | None = payload.get("sub")
        if not profile_id:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Token payload missing subject",
            )

        # 3. Load the profile from the database.
        engine = get_engine()
        async with AsyncSession(engine) as session:
            profile = await session.get(Profile, profile_id)

        if profile is None or not profile.is_active:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Profile not found or inactive",
            )

        # 4. Check role rank.
        profile_rank = _ROLE_RANK.get(profile.role.value, 0)
        if profile_rank < self._minimum_rank:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=(
                    f"Role '{profile.role.value}' does not meet the "
                    f"minimum required role '{self.minimum.value}'"
                ),
            )

        return profile


__all__ = [
    "create_access_token",
    "create_demo_token_for_email",
    "decode_access_token",
    "require_role",
]