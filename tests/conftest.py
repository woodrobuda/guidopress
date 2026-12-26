"""Test fixtures: isolated SQLite DB via Alembic, local RSA keys + JWKS, token factory."""

from __future__ import annotations

import importlib.util
import json
import os
import time
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

# The AI layer is optional. Without the 'ai' dependencies (the MCP SDK), only the SDK-based AI tests are
# skipped; the application tests and tests/test_ai_kill_switch.py still run.
collect_ignore = [] if importlib.util.find_spec("mcp") else ["test_ai_core.py", "test_ai_adapter.py"]

ISSUER = "https://idp.example.test/realms/guidopress"
AUDIENCE = "guidopress-api"
JWKS_URL = "https://idp.example.test/realms/guidopress/protocol/openid-connect/certs"

BASE_ENV = {
    "APP_ENV": "test",
    "ALLOW_DEV_IDENTITY": "true",
    "OIDC_ISSUER": ISSUER,
    "OIDC_AUDIENCE": AUDIENCE,
    "OIDC_JWKS_URL": JWKS_URL,
    "OIDC_ROLES_CLAIM": "realm_access.roles",
    "ROLE_MAPPING": json.dumps(
        {"cur-author": "author", "cur-reviewer": "reviewer", "cur-publisher": "publisher", "cur-admin": "admin"}
    ),
    "RATE_LIMIT_PER_MINUTE": "100000",
    "RATE_LIMIT_PUBLIC_PER_MINUTE": "100000",
}


def reset_caches() -> None:
    from guidopress.auth import set_jwks_cache
    from guidopress.config import get_settings
    from guidopress.db import get_engine, get_sessionmaker

    if get_engine.cache_info().currsize:
        get_engine().dispose()
    get_settings.cache_clear()
    get_engine.cache_clear()
    get_sessionmaker.cache_clear()
    set_jwks_cache(None)


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[dict[str, str]]:
    values = dict(BASE_ENV, DATABASE_URL=f"sqlite:///{tmp_path / 'test.db'}")
    for k in list(os.environ):
        if k.startswith(("OIDC_", "SOD_", "CORS_", "APP_", "ALLOW_", "ROLE_", "RATE_", "MAX_", "TRUSTED_")):
            monkeypatch.delenv(k, raising=False)
    for k, v in values.items():
        monkeypatch.setenv(k, v)
    monkeypatch.chdir(tmp_path)  # no stray .env
    reset_caches()
    yield values
    reset_caches()


def migrate(url: str) -> None:
    from alembic import command
    from alembic.config import Config

    cfg = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    cfg.attributes["database_url"] = url
    cfg.attributes["skip_logging"] = True
    command.upgrade(cfg, "head")


class KeyPair:
    def __init__(self, kid: str) -> None:
        self.kid = kid
        self.private = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    def jwk(self) -> dict[str, Any]:
        data = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(self.private.public_key()))
        data.update(kid=self.kid, use="sig", alg="RS256")
        return data


@pytest.fixture(scope="session")
def keys() -> dict[str, KeyPair]:
    return {"good": KeyPair("k1"), "other": KeyPair("k2"), "rogue": KeyPair("k1")}


@pytest.fixture
def jwks_calls(keys: dict[str, KeyPair]) -> list[str]:
    return []


@pytest.fixture
def app_factory(
    monkeypatch: pytest.MonkeyPatch, env: dict[str, str], keys: dict[str, KeyPair], jwks_calls: list[str]
) -> Callable[..., TestClient]:
    from guidopress.auth import JWKSCache, set_jwks_cache

    def make(**overrides: str) -> TestClient:
        for k, v in overrides.items():
            monkeypatch.setenv(k.upper(), v)
        reset_caches()
        migrate(os.environ["DATABASE_URL"])

        def fetch(url: str) -> dict[str, Any]:
            jwks_calls.append(url)
            return {"keys": [keys["good"].jwk(), keys["other"].jwk()]}

        from guidopress.main import create_app

        app = create_app()
        set_jwks_cache(JWKSCache(JWKS_URL, 600, fetcher=fetch))
        return TestClient(app)

    return make


@pytest.fixture
def client(app_factory: Callable[..., TestClient]) -> Iterator[TestClient]:
    with app_factory() as c:
        yield c


TokenFactory = Callable[..., str]


@pytest.fixture
def make_token(keys: dict[str, KeyPair]) -> TokenFactory:
    def make(
        sub: str = "alice",
        roles: list[str] | None = None,
        *,
        key: str = "good",
        alg: str = "RS256",
        kid: str | None = None,
        **claims: Any,
    ) -> str:
        now = int(time.time())
        payload: dict[str, Any] = {
            "iss": ISSUER,
            "aud": AUDIENCE,
            "sub": sub,
            "iat": now,
            "nbf": now,
            "exp": now + 300,
            "jti": str(uuid.uuid4()),
            "realm_access": {"roles": roles if roles is not None else ["cur-author"]},
        }
        payload.update(claims)
        payload = {k: v for k, v in payload.items() if v is not None}
        kp = keys[key]
        return jwt.encode(payload, kp.private, algorithm=alg, headers={"kid": kid or kp.kid})

    return make


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


ROLE_GROUP = {"author": "cur-author", "reviewer": "cur-reviewer", "publisher": "cur-publisher", "admin": "cur-admin"}


@pytest.fixture
def as_user(make_token: TokenFactory) -> Callable[[str, str], dict[str, str]]:
    def h(user: str, *roles: str) -> dict[str, str]:
        return bearer(make_token(user, [ROLE_GROUP[r] for r in roles]))

    return h


def headers(user: str, role: str) -> dict[str, str]:
    """Dev-identity headers (development/test only)."""
    return {"X-Dev-User": user, "X-Dev-Role": role}
