"""Verified OIDC bearer-token authentication with server-side role mapping."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import httpx
import jwt
from fastapi import Depends, Header, HTTPException, Request
from jwt import PyJWK, PyJWKSet
from sqlalchemy import select
from sqlalchemy.orm import Session

from guidopress.config import Settings, get_settings
from guidopress.db import get_db
from guidopress.models import RoleAssignment
from guidopress.roles import VALID_ROLES, Role

log = logging.getLogger("guidopress.auth")

_UNAUTHORIZED = HTTPException(
    status_code=401, detail="Invalid or missing credentials", headers={"WWW-Authenticate": "Bearer"}
)
DEV_ISSUER = "urn:guidopress:dev"


@dataclass(frozen=True)
class Actor:
    user_id: str
    roles: frozenset[str] = field(default_factory=frozenset)
    issuer: str = ""

    def has(self, *roles: str) -> bool:
        return Role.admin.value in self.roles or any(r in self.roles for r in roles)

    @property
    def is_admin(self) -> bool:
        return Role.admin.value in self.roles


JwksFetcher = Callable[[str], dict[str, Any]]


def _http_fetch(url: str) -> dict[str, Any]:
    resp = httpx.get(url, timeout=5.0, follow_redirects=False)
    resp.raise_for_status()
    data = resp.json()
    if not isinstance(data, dict):
        raise ValueError("JWKS document must be a JSON object")
    return data


class JWKSCache:
    """Caches a JWKS; refetches on TTL expiry or unknown kid (throttled)."""

    def __init__(self, url: str, ttl: int, fetcher: JwksFetcher = _http_fetch, min_refresh: int = 30):
        self.url, self.ttl, self.fetcher, self.min_refresh = url, ttl, fetcher, min_refresh
        self._keys: dict[str, PyJWK] = {}
        self._fetched_at = 0.0
        self._lock = threading.Lock()

    def _refresh(self) -> None:
        jwks = PyJWKSet.from_dict(self.fetcher(self.url))
        keys: dict[str, PyJWK] = {}
        for k in jwks.keys:
            if k.key_id and getattr(k, "public_key_use", None) in (None, "sig"):
                keys[k.key_id] = k
        self._keys = keys
        self._fetched_at = time.monotonic()

    def get(self, kid: str) -> PyJWK:
        with self._lock:
            age = time.monotonic() - self._fetched_at
            if not self._keys or age > self.ttl or (kid not in self._keys and age > self.min_refresh):
                try:
                    self._refresh()
                except Exception:
                    log.warning("jwks_fetch_failed")
                    if not self._keys:
                        raise
            key = self._keys.get(kid)
        if key is None:
            raise jwt.InvalidKeyError("unknown signing key")
        return key


_cache_lock = threading.Lock()
_jwks_cache: JWKSCache | None = None


def get_jwks_cache(settings: Settings) -> JWKSCache:
    global _jwks_cache
    with _cache_lock:
        if _jwks_cache is None or _jwks_cache.url != settings.oidc_jwks_url:
            _jwks_cache = JWKSCache(settings.oidc_jwks_url, settings.oidc_jwks_cache_seconds)
        return _jwks_cache


def set_jwks_cache(cache: JWKSCache | None) -> None:
    """Testing hook."""
    global _jwks_cache
    with _cache_lock:
        _jwks_cache = cache


def _claim(claims: dict[str, Any], path: str) -> Any:
    cur: Any = claims
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur


def map_roles(claims: dict[str, Any], settings: Settings) -> set[str]:
    raw = _claim(claims, settings.oidc_roles_claim)
    if isinstance(raw, str):
        raw = raw.split()
    if not isinstance(raw, list):
        return set()
    return {settings.role_mapping[v] for v in raw if isinstance(v, str) and v in settings.role_mapping}


def verify_token(token: str, settings: Settings, cache: JWKSCache) -> dict[str, Any]:
    try:
        header = jwt.get_unverified_header(token)
    except jwt.PyJWTError as exc:
        raise _UNAUTHORIZED from exc
    alg, kid = header.get("alg"), header.get("kid")
    if not isinstance(alg, str) or alg not in settings.oidc_algorithms or not isinstance(kid, str):
        raise _UNAUTHORIZED
    try:
        key = cache.get(kid)
        declared = getattr(key, "_jwk_data", {}).get("alg")
        if declared is not None and declared != alg:
            raise _UNAUTHORIZED
        claims: dict[str, Any] = jwt.decode(
            token,
            key=key.key,
            algorithms=[alg],
            audience=settings.oidc_audience,
            issuer=settings.oidc_issuer,
            leeway=settings.oidc_leeway_seconds,
            options={"require": ["exp", "iat", "iss", "aud", settings.oidc_subject_claim], "verify_nbf": True},
        )
    except HTTPException:
        raise
    except Exception as exc:  # any verification/JWKS failure is a 401, never a 500
        log.info("token_rejected", extra={"reason": type(exc).__name__})
        raise _UNAUTHORIZED from exc
    return claims


def current_actor(
    request: Request,
    authorization: str | None = Header(default=None),
    x_dev_user: str | None = Header(default=None),
    x_dev_role: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> Actor:
    settings = get_settings()
    if settings.allow_dev_identity and not settings.is_production and authorization is None:
        return _dev_actor(x_dev_user, x_dev_role)
    if not authorization or not authorization.startswith("Bearer "):
        raise _UNAUTHORIZED
    token = authorization[len("Bearer ") :].strip()
    if not token or len(token) > 8192:
        raise _UNAUTHORIZED
    if not settings.oidc_jwks_url:
        raise HTTPException(status_code=503, detail="Identity provider is not configured")
    claims = verify_token(token, settings, get_jwks_cache(settings))
    subject = claims.get(settings.oidc_subject_claim)
    if not isinstance(subject, str) or not subject or len(subject) > 255:
        raise _UNAUTHORIZED
    roles = map_roles(claims, settings)
    roles |= set(
        db.scalars(
            select(RoleAssignment.role).where(
                RoleAssignment.issuer == settings.oidc_issuer, RoleAssignment.subject == subject
            )
        )
    )
    roles &= VALID_ROLES
    actor = Actor(user_id=subject, roles=frozenset(roles), issuer=settings.oidc_issuer)
    request.state.actor_id = subject
    return actor


def _dev_actor(user: str | None, role: str | None) -> Actor:
    if not user or not role:
        raise _UNAUTHORIZED
    roles = {r.strip().lower() for r in role.split(",")}
    if not roles <= VALID_ROLES or len(user) > 255:
        raise HTTPException(status_code=403, detail="Unknown development role")
    return Actor(user_id=f"dev:{user}", roles=frozenset(roles), issuer=DEV_ISSUER)


def require(actor: Actor, *roles: str) -> None:
    if not actor.has(*roles):
        raise HTTPException(status_code=403, detail="Insufficient role")
