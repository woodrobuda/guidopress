"""Application settings. Fails closed on unsafe combinations."""

from __future__ import annotations

import json
from enum import StrEnum
from functools import lru_cache
from pathlib import Path

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_SECRETS_DIR = "/run/secrets"


class AppEnv(StrEnum):
    development = "development"
    test = "test"
    staging = "staging"
    production = "production"


class ConfigError(RuntimeError):
    """Raised when configuration is unsafe; the process must not start."""


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        extra="ignore",
        case_sensitive=False,
        secrets_dir=_SECRETS_DIR if Path(_SECRETS_DIR).is_dir() else None,
    )

    app_env: AppEnv = AppEnv.production  # secure default
    database_url: str = "sqlite:///./guidopress.db"
    log_level: str = "INFO"

    # Identity -------------------------------------------------------------
    allow_dev_identity: bool = False
    oidc_issuer: str = ""
    oidc_audience: str = ""
    oidc_jwks_url: str = ""
    oidc_algorithms: list[str] = Field(default_factory=lambda: ["RS256"])
    oidc_leeway_seconds: int = Field(default=30, ge=0, le=120)
    oidc_jwks_cache_seconds: int = Field(default=600, ge=30, le=86400)
    oidc_subject_claim: str = "sub"
    # Dotted path to the claim holding IdP roles/groups, e.g. "realm_access.roles".
    oidc_roles_claim: str = "roles"
    # Mapping from IdP role/group value -> application role. Only mapped values count.
    role_mapping: dict[str, str] = Field(default_factory=dict)

    # Separation of duties -------------------------------------------------
    sod_reviewer_cannot_publish: bool = True
    sod_author_cannot_publish: bool = True

    # Content review cycle ---------------------------------------------------
    review_cycle_months: int = Field(default=12, ge=1, le=60)

    # HTTP hardening ---------------------------------------------------------
    cors_allow_origins: list[str] = Field(default_factory=list)
    max_request_bytes: int = Field(default=512 * 1024, ge=1024, le=10 * 1024 * 1024)
    rate_limit_per_minute: int = Field(default=120, ge=1)
    rate_limit_public_per_minute: int = Field(default=300, ge=1)
    trusted_hosts: list[str] = Field(default_factory=lambda: ["*"])
    enable_docs: bool | None = None

    # AI features (OFF by default; see docs/AI.md) ------------------------------
    ai_enabled: bool = False
    ai_provider: str = "local"  # local | openai-compatible | openai | anthropic | fake (tests only)
    ai_base_url: str = "http://127.0.0.1:11434/v1"  # Ollama / llama.cpp OpenAI-compatible server
    ai_model: str = "llama3.1"
    ai_api_key_env: str = ""  # NAME of the env var holding the key, never the key itself
    ai_timeout_seconds: float = Field(default=60.0, gt=0, le=600)
    # Hosted providers receive PHI-adjacent content: the operator must confirm a BAA is in place.
    ai_hosted_baa_confirmed: bool = False
    # Set true when AI_BASE_URL is a self-hosted model inside your own network (e.g. http://ollama:11434/v1).
    ai_endpoint_on_premises: bool = False

    @field_validator("oidc_algorithms")
    @classmethod
    def _pin_algorithms(cls, v: list[str]) -> list[str]:
        allowed = {"RS256", "RS384", "RS512", "PS256", "PS384", "PS512", "ES256", "ES384", "ES512", "EdDSA"}
        cleaned = [a.strip() for a in v if a.strip()]
        if not cleaned:
            raise ValueError("at least one OIDC algorithm is required")
        bad = [a for a in cleaned if a not in allowed]
        if bad:
            raise ValueError(f"disallowed OIDC algorithms (asymmetric only, never 'none'/HS*): {bad}")
        return cleaned

    @field_validator("role_mapping", mode="before")
    @classmethod
    def _parse_mapping(cls, v: object) -> object:
        if isinstance(v, str):
            return json.loads(v) if v.strip() else {}
        return v

    @field_validator("role_mapping")
    @classmethod
    def _check_mapping(cls, v: dict[str, str]) -> dict[str, str]:
        from guidopress.roles import VALID_ROLES

        bad = {k: r for k, r in v.items() if r not in VALID_ROLES}
        if bad:
            raise ValueError(f"role_mapping targets unknown roles: {bad}")
        return v

    @model_validator(mode="after")
    def _fail_closed(self) -> Settings:
        if self.app_env == AppEnv.production:
            if self.allow_dev_identity:
                raise ValueError("ALLOW_DEV_IDENTITY must never be enabled when APP_ENV=production")
            if not (self.oidc_issuer and self.oidc_audience and self.oidc_jwks_url):
                raise ValueError("OIDC_ISSUER, OIDC_AUDIENCE and OIDC_JWKS_URL are required in production")
            if not self.oidc_jwks_url.startswith("https://"):
                raise ValueError("OIDC_JWKS_URL must use https in production")
            if "*" in self.cors_allow_origins:
                raise ValueError("wildcard CORS origin is not allowed in production")
            if self.database_url.startswith("sqlite"):
                raise ValueError("SQLite is not supported in production")
        if self.ai_enabled:
            if self.ai_provider not in ("local", "openai-compatible", "openai", "anthropic", "fake"):
                raise ValueError(f"unknown AI_PROVIDER {self.ai_provider!r}")
            if self.ai_provider == "fake" and self.app_env not in (AppEnv.development, AppEnv.test):
                raise ValueError("AI_PROVIDER=fake is only permitted for APP_ENV=development or test")
            if not self.ai_endpoint_is_local and not self.ai_hosted_baa_confirmed:
                raise ValueError(
                    "AI_BASE_URL is not a local endpoint: set AI_HOSTED_BAA_CONFIRMED=true only after a "
                    "Business Associate Agreement with the provider is in place (see docs/AI.md)"
                )
        if self.allow_dev_identity and self.app_env not in (AppEnv.development, AppEnv.test):
            raise ValueError("ALLOW_DEV_IDENTITY is only permitted for APP_ENV=development or test")
        return self

    @property
    def docs_enabled(self) -> bool:
        if self.enable_docs is not None:
            return self.enable_docs and self.app_env != AppEnv.production
        return self.app_env in (AppEnv.development, AppEnv.test)

    @property
    def ai_endpoint_is_local(self) -> bool:
        if self.ai_provider == "fake":
            return True
        if self.ai_provider in ("openai", "anthropic"):
            return False
        if self.ai_endpoint_on_premises:
            return True
        return self.ai_base_url.startswith(("http://127.0.0.1", "http://localhost", "http://[::1]"))

    @property
    def ai_effective_base_url(self) -> str:
        hosted = {"openai": "https://api.openai.com/v1", "anthropic": "https://api.anthropic.com/v1"}
        if self.ai_provider in hosted and "ai_base_url" not in self.model_fields_set:
            return hosted[self.ai_provider]
        return self.ai_base_url

    @property
    def is_production(self) -> bool:
        return self.app_env == AppEnv.production


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    try:
        return Settings()
    except ValueError as exc:  # pydantic ValidationError subclasses ValueError
        raise ConfigError(f"Refusing to start: {exc}") from exc
