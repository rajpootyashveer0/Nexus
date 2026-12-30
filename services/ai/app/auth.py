"""Authentication and authoritative ACL tag resolution via Core API."""

from __future__ import annotations

import hashlib
import hmac
import time
from dataclasses import dataclass, field
from typing import Protocol

import httpx
from fastapi import Depends, Header, HTTPException, status

from app.config import Settings, get_settings


@dataclass(frozen=True)
class CallerContext:
    """Verified caller identity and authoritative ACL tags."""

    user_id: str
    subject: str
    email: str
    acl_tags: list[str]
    organization_ids: list[str] = field(default_factory=list)
    auth_headers: dict[str, str] = field(default_factory=dict)


class AclResolver(Protocol):
    """Protocol for resolving authoritative ACL principal tags for a caller."""

    async def resolve(
        self,
        *,
        authorization: str | None,
        gateway_headers: dict[str, str],
    ) -> CallerContext:
        """Return verified user_id and ACL tags from Core API."""


def _verify_gateway_hmac(
    secret: str,
    subject: str,
    email: str,
    display_name: str,
    timestamp: str,
    signature: str,
    max_skew_seconds: int = 300,
) -> None:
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

    message = f"{subject}\n{email}\n{display_name}\n{ts}".encode()
    expected = hmac.new(secret.encode("utf-8"), message, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, signature):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid gateway signature",
        )


class CoreApiAclResolver:
    """Resolves caller ACL principal tags directly from Core API."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    async def resolve(
        self,
        *,
        authorization: str | None,
        gateway_headers: dict[str, str],
    ) -> CallerContext:
        """Call Core API `/api/v1/authz/acl-tags` forwarding verified auth headers."""
        headers: dict[str, str] = {}
        if authorization:
            headers["Authorization"] = authorization

        if (
            self.settings.internal_auth_secret
            and "x-nexus-user-sub" in gateway_headers
            and "x-nexus-user-email" in gateway_headers
            and "x-nexus-timestamp" in gateway_headers
            and "x-nexus-signature" in gateway_headers
        ):
            _verify_gateway_hmac(
                secret=self.settings.internal_auth_secret,
                subject=gateway_headers["x-nexus-user-sub"],
                email=gateway_headers["x-nexus-user-email"],
                display_name=gateway_headers.get(
                    "x-nexus-user-name",
                    gateway_headers["x-nexus-user-email"].split("@")[0],
                ),
                timestamp=gateway_headers["x-nexus-timestamp"],
                signature=gateway_headers["x-nexus-signature"],
            )
            headers.update(gateway_headers)
        elif not authorization:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Authentication required",
            )

        async with httpx.AsyncClient(timeout=10.0) as client:
            res = await client.get(
                f"{self.settings.core_api_url.rstrip('/')}/api/v1/authz/acl-tags",
                headers=headers,
            )
        if res.status_code == 401:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or expired credentials",
            )
        res.raise_for_status()
        data = res.json()
        return CallerContext(
            user_id=str(data["user_id"]),
            subject=gateway_headers.get("x-nexus-user-sub", str(data["user_id"])),
            email=gateway_headers.get("x-nexus-user-email", ""),
            acl_tags=[str(t) for t in data["acl_tags"]],
            organization_ids=[str(o) for o in data.get("organization_ids", [])],
            auth_headers=headers,
        )


def get_acl_resolver(settings: Settings = Depends(get_settings)) -> AclResolver:
    """Dependency returning CoreApiAclResolver (overrideable in tests)."""
    return CoreApiAclResolver(settings)


async def get_caller_context(
    authorization: str | None = Header(default=None),
    x_nexus_user_sub: str | None = Header(default=None),
    x_nexus_user_email: str | None = Header(default=None),
    x_nexus_user_name: str | None = Header(default=None),
    x_nexus_timestamp: str | None = Header(default=None),
    x_nexus_signature: str | None = Header(default=None),
    resolver: AclResolver = Depends(get_acl_resolver),
) -> CallerContext:
    """Resolve authenticated caller context and authoritative ACL tags."""
    gw_headers: dict[str, str] = {}
    if x_nexus_user_sub:
        gw_headers["x-nexus-user-sub"] = x_nexus_user_sub
    if x_nexus_user_email:
        gw_headers["x-nexus-user-email"] = x_nexus_user_email
    if x_nexus_user_name:
        gw_headers["x-nexus-user-name"] = x_nexus_user_name
    if x_nexus_timestamp:
        gw_headers["x-nexus-timestamp"] = x_nexus_timestamp
    if x_nexus_signature:
        gw_headers["x-nexus-signature"] = x_nexus_signature

    return await resolver.resolve(authorization=authorization, gateway_headers=gw_headers)
