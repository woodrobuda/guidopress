from __future__ import annotations

import pytest

from guidopress.config import ConfigError, Settings, get_settings

PROD = {
    "APP_ENV": "production",
    "ALLOW_DEV_IDENTITY": "false",
    "DATABASE_URL": "postgresql+psycopg://app@db/guidopress",
    "OIDC_ISSUER": "https://idp.example.test",
    "OIDC_AUDIENCE": "guidopress-api",
    "OIDC_JWKS_URL": "https://idp.example.test/jwks",
}


@pytest.fixture
def prod(env, monkeypatch):  # type: ignore[no-untyped-def]
    for k, v in PROD.items():
        monkeypatch.setenv(k, v)
    get_settings.cache_clear()
    return monkeypatch


def test_valid_production_config(prod):  # type: ignore[no-untyped-def]
    s = get_settings()
    assert s.is_production and not s.docs_enabled


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("ALLOW_DEV_IDENTITY", "true"),
        ("OIDC_ISSUER", ""),
        ("OIDC_JWKS_URL", "http://idp.example.test/jwks"),
        ("CORS_ALLOW_ORIGINS", '["*"]'),
        ("DATABASE_URL", "sqlite:///x.db"),
        ("OIDC_ALGORITHMS", '["none"]'),
        ("OIDC_ALGORITHMS", '["HS256"]'),
        ("OIDC_ALGORITHMS", "[]"),
        ("ROLE_MAPPING", '{"g": "superuser"}'),
    ],
)
def test_production_fails_closed(prod, key, value):  # type: ignore[no-untyped-def]
    prod.setenv(key, value)
    get_settings.cache_clear()
    with pytest.raises(ConfigError):
        get_settings()


def test_app_refuses_to_start_with_dev_identity_in_prod(prod):  # type: ignore[no-untyped-def]
    prod.setenv("ALLOW_DEV_IDENTITY", "true")
    get_settings.cache_clear()
    from guidopress.main import create_app

    with pytest.raises(ConfigError):
        create_app()


def test_dev_identity_forbidden_in_staging(env, monkeypatch):  # type: ignore[no-untyped-def]
    monkeypatch.setenv("APP_ENV", "staging")
    get_settings.cache_clear()
    with pytest.raises(ConfigError):
        get_settings()


def test_default_env_is_production(env, monkeypatch):  # type: ignore[no-untyped-def]
    monkeypatch.delenv("APP_ENV")
    get_settings.cache_clear()
    with pytest.raises(ConfigError):  # production default + dev identity on => refuse
        get_settings()


def test_docs_toggle(env):  # type: ignore[no-untyped-def]
    s = Settings()
    assert s.docs_enabled
    assert not s.model_copy(update={"enable_docs": False}).docs_enabled
    assert s.model_copy(update={"enable_docs": True}).docs_enabled
    assert Settings(ROLE_MAPPING="").role_mapping == {}  # type: ignore[call-arg]
