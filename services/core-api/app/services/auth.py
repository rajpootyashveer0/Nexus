"""Authentication and user provisioning via OIDC JWT or HMAC-signed gateway headers."""

from __future__ import annotations

import hashlib
import hmac
import time
from dataclasses import dataclass

import jwt
from fastapi import Depends, Header, HTTPException, status
from jwt import PyJWKClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, get_settings
from app.db import get_db
from app.models.tenancy import User

_jwks_clients: dict[str, PyJWKClient] = {}


@dataclass(frozen=True)
class AuthenticatedClaims:
    """Normalized identity claims extracted from a verified token or gateway assertion."""

    subject: str
    email: str
    display_name: str


def _get_jwks_client(jwks_url: str) -> PyJWKClient:
    client = _jwks_clients.get(jwks_url)
    if client is None:
        client = PyJWKClient(jwks_url, cache_keys=True)
        _jwks_clients[jwks_url] = client
    return client


def compute_gateway_signature(
    secret: str, subject: str, email: str, display_name: str, timestamp: str
) -> str:
    """Compute HMAC-SHA256 signature over gateway-asserted identity headers."""
    message = f"{subject}\n{email}\n{display_name}\n{timestamp}".encode()
    return hmac.new(secret.encode("utf-8"), message, hashlib.sha256).hexdigest()


def verify_gateway_headers(
    secret: str,
    subject: str,
    email: str,
    display_name: str,
    timestamp: str,
    signature: str,
    max_skew_seconds: int = 300,
) -> AuthenticatedClaims:
    """Verify HMAC-signed identity headers forwarded by the API Gateway."""
    try:
        ts = int(timestamp)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid gateway timestamp header",
        ) from exc

    if abs(int(time.time()) - ts) > max_skew_seconds:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Expired gateway signature",
        )

    expected = compute_gateway_signature(secret, subject, email, display_name, timestamp)
    if not hmac.compare_digest(expected, signature):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid gateway signature",
        )

    return AuthenticatedClaims(subject=subject, email=email, display_name=display_name)


def verify_oidc_jwt(token: str, settings: Settings) -> AuthenticatedClaims:
    """Verify an OIDC RS256/ES256 Bearer JWT using the configured JWKS endpoint."""
    try:
        jwks_client = _get_jwks_client(settings.oidc_jwks_url)
        signing_key = jwks_client.get_signing_key_from_jwt(token)
        payload = jwt.decode(
            token,
            signing_key.key,
            algorithms=["RS256", "ES256"],
            audience=settings.oidc_audience,
            issuer=settings.oidc_issuer_url,
        )
    except jwt.PyJWTError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired bearer token",
        ) from exc

    subject = payload.get("sub")
    email = payload.get("email")
    if not isinstance(subject, str) or not subject:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token missing sub claim",
        )
    if not isinstance(email, str) or not email:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token missing email claim",
        )
    name = payload.get("name") or payload.get("preferred_username") or email.split("@")[0]
    return AuthenticatedClaims(subject=subject, email=email, display_name=str(name))


async def get_or_provision_user(db: AsyncSession, claims: AuthenticatedClaims) -> User:
    """Look up user by OIDC subject (or email), creating or updating as needed."""
    user = await db.scalar(select(User).where(User.oidc_subject == claims.subject))
    if user is None:
        user = User(
            oidc_subject=claims.subject,
            email=claims.email,
            display_name=claims.display_name,
        )
        db.add(user)
        await db.commit()
        await db.refresh(user)
        return user

    changed = False
    if user.email != claims.email:
        user.email = claims.email
        changed = True
    if user.display_name != claims.display_name:
        user.display_name = claims.display_name
        changed = True
    if changed:
        await db.commit()
        await db.refresh(user)
    return user


async def get_current_user(
    authorization: str | None = Header(default=None),
    x_nexus_user_sub: str | None = Header(default=None),
    x_nexus_user_email: str | None = Header(default=None),
    x_nexus_user_name: str | None = Header(default=None),
    x_nexus_timestamp: str | None = Header(default=None),
    x_nexus_signature: str | None = Header(default=None),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> User:
    """Authenticate request via signed gateway headers or direct OIDC Bearer JWT."""
    if (
        settings.internal_auth_secret
        and x_nexus_user_sub
        and x_nexus_user_email
        and x_nexus_timestamp
        and x_nexus_signature
    ):
        claims = verify_gateway_headers(
            secret=settings.internal_auth_secret,
            subject=x_nexus_user_sub,
            email=x_nexus_user_email,
            display_name=x_nexus_user_name or x_nexus_user_email.split("@")[0],
            timestamp=x_nexus_timestamp,
            signature=x_nexus_signature,
        )
        return await get_or_provision_user(db, claims)

    if authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
        claims = verify_oidc_jwt(token, settings)
        return await get_or_provision_user(db, claims)

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Authentication required",
        headers={"WWW-Authenticate": "Bearer"},
    )

