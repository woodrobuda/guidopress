// Copyright 2026 Roy Woods
//! Application settings. Fails closed on unsafe combinations.

use crate::roles::is_valid_role;
use std::collections::HashMap;
use std::env;
use std::path::Path;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum AppEnv {
    Development,
    Test,
    Staging,
    Production,
}

impl AppEnv {
    pub fn parse(value: &str) -> Result<Self, String> {
        match value {
            "development" => Ok(Self::Development),
            "test" => Ok(Self::Test),
            "staging" => Ok(Self::Staging),
            "production" => Ok(Self::Production),
            other => Err(format!("unknown APP_ENV {other}")),
        }
    }

    pub fn as_str(self) -> &'static str {
        match self {
            Self::Development => "development",
            Self::Test => "test",
            Self::Staging => "staging",
            Self::Production => "production",
        }
    }
}

#[derive(Debug, Clone)]
pub struct Settings {
    pub app_env: AppEnv,
    pub database_url: String,
    pub log_level: String,
    pub allow_dev_identity: bool,
    pub oidc_issuer: String,
    pub oidc_audience: String,
    pub oidc_jwks_url: String,
    pub oidc_algorithms: Vec<String>,
    pub oidc_leeway_seconds: u64,
    pub oidc_jwks_cache_seconds: u64,
    pub oidc_subject_claim: String,
    pub oidc_roles_claim: String,
    pub role_mapping: HashMap<String, String>,
    pub sod_reviewer_cannot_publish: bool,
    pub sod_author_cannot_publish: bool,
    pub review_cycle_months: i64,
    pub cors_allow_origins: Vec<String>,
    pub max_request_bytes: usize,
    pub rate_limit_per_minute: u32,
    pub rate_limit_public_per_minute: u32,
    pub trusted_hosts: Vec<String>,
    pub enable_docs: Option<bool>,
    pub ai_enabled: bool,
    pub ai_provider: String,
    pub ai_base_url: String,
    pub ai_model: String,
    pub ai_api_key_env: String,
    pub ai_timeout_seconds: f64,
    pub ai_hosted_baa_confirmed: bool,
    pub ai_endpoint_on_premises: bool,
}

#[derive(Debug, thiserror::Error)]
#[error("Refusing to start: {0}")]
pub struct ConfigError(pub String);

fn env_or(name: &str, default: &str) -> String {
    if let Ok(value) = env::var(name) {
        return value;
    }
    let secret = Path::new("/run/secrets").join(name.to_lowercase());
    if secret.is_file() {
        if let Ok(value) = std::fs::read_to_string(secret) {
            return value.trim().to_string();
        }
    }
    default.to_string()
}

fn parse_bool(value: &str) -> bool {
    matches!(value.trim().to_ascii_lowercase().as_str(), "1" | "true" | "yes" | "on")
}

fn parse_json_list(value: &str) -> Vec<String> {
    if value.trim().is_empty() {
        return Vec::new();
    }
    serde_json::from_str::<Vec<String>>(value).unwrap_or_else(|_| {
        value
            .split(',')
            .map(|s| s.trim().trim_matches('"').to_string())
            .filter(|s| !s.is_empty())
            .collect()
    })
}

fn parse_mapping(value: &str) -> HashMap<String, String> {
    if value.trim().is_empty() {
        return HashMap::new();
    }
    serde_json::from_str(value).unwrap_or_default()
}

impl Settings {
    pub fn from_env() -> Result<Self, ConfigError> {
        let app_env = AppEnv::parse(&env_or("APP_ENV", "production")).map_err(ConfigError)?;
        let algorithms = parse_json_list(&env_or("OIDC_ALGORITHMS", "[\"RS256\"]"));
        let allowed = [
            "RS256", "RS384", "RS512", "PS256", "PS384", "PS512", "ES256", "ES384", "ES512", "EdDSA",
        ];
        if algorithms.is_empty() {
            return Err(ConfigError("at least one OIDC algorithm is required".into()));
        }
        let bad: Vec<_> = algorithms
            .iter()
            .filter(|a| !allowed.contains(&a.as_str()))
            .cloned()
            .collect();
        if !bad.is_empty() {
            return Err(ConfigError(format!(
                "disallowed OIDC algorithms (asymmetric only, never 'none'/HS*): {bad:?}"
            )));
        }
        let role_mapping = parse_mapping(&env_or("ROLE_MAPPING", "{}"));
        let unknown: HashMap<_, _> = role_mapping
            .iter()
            .filter(|(_, role)| !is_valid_role(role))
            .map(|(k, v)| (k.clone(), v.clone()))
            .collect();
        if !unknown.is_empty() {
            return Err(ConfigError(format!("role_mapping targets unknown roles: {unknown:?}")));
        }
        let settings = Self {
            app_env,
            database_url: env_or("DATABASE_URL", "sqlite:///./guidopress.db"),
            log_level: env_or("LOG_LEVEL", "INFO"),
            allow_dev_identity: parse_bool(&env_or("ALLOW_DEV_IDENTITY", "false")),
            oidc_issuer: env_or("OIDC_ISSUER", ""),
            oidc_audience: env_or("OIDC_AUDIENCE", ""),
            oidc_jwks_url: env_or("OIDC_JWKS_URL", ""),
            oidc_algorithms: algorithms,
            oidc_leeway_seconds: env_or("OIDC_LEEWAY_SECONDS", "30").parse().unwrap_or(30),
            oidc_jwks_cache_seconds: env_or("OIDC_JWKS_CACHE_SECONDS", "600").parse().unwrap_or(600),
            oidc_subject_claim: env_or("OIDC_SUBJECT_CLAIM", "sub"),
            oidc_roles_claim: env_or("OIDC_ROLES_CLAIM", "roles"),
            role_mapping,
            sod_reviewer_cannot_publish: parse_bool(&env_or("SOD_REVIEWER_CANNOT_PUBLISH", "true")),
            sod_author_cannot_publish: parse_bool(&env_or("SOD_AUTHOR_CANNOT_PUBLISH", "true")),
            review_cycle_months: env_or("REVIEW_CYCLE_MONTHS", "12").parse().unwrap_or(12),
            cors_allow_origins: parse_json_list(&env_or("CORS_ALLOW_ORIGINS", "[]")),
            max_request_bytes: env_or("MAX_REQUEST_BYTES", "524288").parse().unwrap_or(524288),
            rate_limit_per_minute: env_or("RATE_LIMIT_PER_MINUTE", "120").parse().unwrap_or(120),
            rate_limit_public_per_minute: env_or("RATE_LIMIT_PUBLIC_PER_MINUTE", "300").parse().unwrap_or(300),
            trusted_hosts: parse_json_list(&env_or("TRUSTED_HOSTS", "[\"*\"]")),
            enable_docs: env::var("ENABLE_DOCS").ok().map(|v| parse_bool(&v)),
            ai_enabled: parse_bool(&env_or("AI_ENABLED", "false")),
            ai_provider: env_or("AI_PROVIDER", "local"),
            ai_base_url: env_or("AI_BASE_URL", "http://127.0.0.1:11434/v1"),
            ai_model: env_or("AI_MODEL", "llama3.1"),
            ai_api_key_env: env_or("AI_API_KEY_ENV", ""),
            ai_timeout_seconds: env_or("AI_TIMEOUT_SECONDS", "60").parse().unwrap_or(60.0),
            ai_hosted_baa_confirmed: parse_bool(&env_or("AI_HOSTED_BAA_CONFIRMED", "false")),
            ai_endpoint_on_premises: parse_bool(&env_or("AI_ENDPOINT_ON_PREMISES", "false")),
        };
        settings.validate()?;
        Ok(settings)
    }

    pub fn validate(&self) -> Result<(), ConfigError> {
        if self.app_env == AppEnv::Production {
            if self.allow_dev_identity {
                return Err(ConfigError(
                    "ALLOW_DEV_IDENTITY must never be enabled when APP_ENV=production".into(),
                ));
            }
            if self.oidc_issuer.is_empty() || self.oidc_audience.is_empty() || self.oidc_jwks_url.is_empty() {
                return Err(ConfigError(
                    "OIDC_ISSUER, OIDC_AUDIENCE and OIDC_JWKS_URL are required in production".into(),
                ));
            }
            if !self.oidc_jwks_url.starts_with("https://") {
                return Err(ConfigError("OIDC_JWKS_URL must use https in production".into()));
            }
            if self.cors_allow_origins.iter().any(|o| o == "*") {
                return Err(ConfigError("wildcard CORS origin is not allowed in production".into()));
            }
            if self.database_url.starts_with("sqlite") {
                return Err(ConfigError("SQLite is not supported in production".into()));
            }
        }
        if self.ai_enabled {
            if !["local", "openai-compatible", "openai", "anthropic", "fake"].contains(&self.ai_provider.as_str()) {
                return Err(ConfigError(format!("unknown AI_PROVIDER {:?}", self.ai_provider)));
            }
            if self.ai_provider == "fake" && !matches!(self.app_env, AppEnv::Development | AppEnv::Test) {
                return Err(ConfigError(
                    "AI_PROVIDER=fake is only permitted for APP_ENV=development or test".into(),
                ));
            }
            if !self.ai_endpoint_is_local() && !self.ai_hosted_baa_confirmed {
                return Err(ConfigError(
                    "AI_BASE_URL is not a local endpoint: set AI_HOSTED_BAA_CONFIRMED=true only after a Business Associate Agreement with the provider is in place (see docs/AI.md)".into(),
                ));
            }
        }
        if self.allow_dev_identity && !matches!(self.app_env, AppEnv::Development | AppEnv::Test) {
            return Err(ConfigError(
                "ALLOW_DEV_IDENTITY is only permitted for APP_ENV=development or test".into(),
            ));
        }
        if !(1..=60).contains(&self.review_cycle_months) {
            return Err(ConfigError("REVIEW_CYCLE_MONTHS must be 1-60".into()));
        }
        Ok(())
    }

    pub fn docs_enabled(&self) -> bool {
        if let Some(flag) = self.enable_docs {
            return flag && self.app_env != AppEnv::Production;
        }
        matches!(self.app_env, AppEnv::Development | AppEnv::Test)
    }

    pub fn ai_endpoint_is_local(&self) -> bool {
        if self.ai_provider == "fake" {
            return true;
        }
        if self.ai_provider == "openai" || self.ai_provider == "anthropic" {
            return false;
        }
        if self.ai_endpoint_on_premises {
            return true;
        }
        self.ai_base_url.starts_with("http://127.0.0.1")
            || self.ai_base_url.starts_with("http://localhost")
            || self.ai_base_url.starts_with("http://[::1]")
    }

    pub fn is_production(&self) -> bool {
        self.app_env == AppEnv::Production
    }

    pub fn sqlite_path(&self) -> Option<String> {
        let url = &self.database_url;
        if let Some(rest) = url.strip_prefix("sqlite:///") {
            return Some(rest.to_string());
        }
        if let Some(rest) = url.strip_prefix("sqlite://") {
            return Some(rest.to_string());
        }
        None
    }
}

/// Test helper: settings that match the Python test environment.
pub fn test_settings(db_path: &str) -> Settings {
    Settings {
        app_env: AppEnv::Test,
        database_url: format!("sqlite:///{db_path}"),
        log_level: "WARNING".into(),
        allow_dev_identity: true,
        oidc_issuer: "https://idp.example.test/realms/guidopress".into(),
        oidc_audience: "guidopress-api".into(),
        oidc_jwks_url: "https://idp.example.test/realms/guidopress/protocol/openid-connect/certs".into(),
        oidc_algorithms: vec!["RS256".into()],
        oidc_leeway_seconds: 30,
        oidc_jwks_cache_seconds: 600,
        oidc_subject_claim: "sub".into(),
        oidc_roles_claim: "realm_access.roles".into(),
        role_mapping: HashMap::from([
            ("cur-author".into(), "author".into()),
            ("cur-reviewer".into(), "reviewer".into()),
            ("cur-publisher".into(), "publisher".into()),
            ("cur-admin".into(), "admin".into()),
        ]),
        sod_reviewer_cannot_publish: true,
        sod_author_cannot_publish: true,
        review_cycle_months: 12,
        cors_allow_origins: vec![],
        max_request_bytes: 512 * 1024,
        rate_limit_per_minute: 100_000,
        rate_limit_public_per_minute: 100_000,
        trusted_hosts: vec!["*".into()],
        enable_docs: None,
        ai_enabled: false,
        ai_provider: "local".into(),
        ai_base_url: "http://127.0.0.1:11434/v1".into(),
        ai_model: "llama3.1".into(),
        ai_api_key_env: String::new(),
        ai_timeout_seconds: 60.0,
        ai_hosted_baa_confirmed: false,
        ai_endpoint_on_premises: false,
    }
}
