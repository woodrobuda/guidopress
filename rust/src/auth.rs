// Copyright 2026 Roy Woods
//! Verified OIDC bearer-token authentication with server-side role mapping.

use crate::config::Settings;
use crate::error::AppError;
use crate::roles::{is_valid_role, ADMIN};
use axum::http::{HeaderMap, StatusCode};
use jsonwebtoken::{decode, decode_header, Algorithm, DecodingKey, Validation};
use rusqlite::Connection;
use serde_json::Value;
use std::collections::{HashMap, HashSet};
use std::sync::Mutex;
use std::time::{Duration, Instant};

pub const DEV_ISSUER: &str = "urn:guidopress:dev";

#[derive(Debug, Clone)]
pub struct Actor {
    pub user_id: String,
    pub roles: HashSet<String>,
    pub issuer: String,
}

impl Actor {
    pub fn has(&self, roles: &[&str]) -> bool {
        self.roles.contains(ADMIN) || roles.iter().any(|r| self.roles.contains(*r))
    }

    pub fn is_admin(&self) -> bool {
        self.roles.contains(ADMIN)
    }

    pub fn sorted_roles(&self) -> Vec<String> {
        let mut roles: Vec<_> = self.roles.iter().cloned().collect();
        roles.sort();
        roles
    }
}

#[derive(Clone)]
pub struct Jwk {
    pub kid: String,
    pub alg: Option<String>,
    pub decoding: DecodingKey,
}

pub struct JwksCache {
    pub url: String,
    pub ttl: Duration,
    keys: HashMap<String, Jwk>,
    fetched_at: Option<Instant>,
    pub injected: Option<Value>,
}

impl JwksCache {
    pub fn new(url: String, ttl_seconds: u64) -> Self {
        Self {
            url,
            ttl: Duration::from_secs(ttl_seconds),
            keys: HashMap::new(),
            fetched_at: None,
            injected: None,
        }
    }

    pub fn inject(&mut self, jwks: Value) {
        self.injected = Some(jwks);
        self.keys.clear();
        self.fetched_at = None;
    }

    fn load_from_value(&mut self, data: &Value) -> Result<(), AppError> {
        let keys = data
            .get("keys")
            .and_then(|v| v.as_array())
            .ok_or_else(AppError::unauthorized)?;
        let mut map = HashMap::new();
        for key in keys {
            let kid = key.get("kid").and_then(|v| v.as_str()).unwrap_or("").to_string();
            if kid.is_empty() {
                continue;
            }
            let kty = key.get("kty").and_then(|v| v.as_str()).unwrap_or("");
            if kty != "RSA" {
                continue;
            }
            let n = key.get("n").and_then(|v| v.as_str()).unwrap_or("");
            let e = key.get("e").and_then(|v| v.as_str()).unwrap_or("");
            if n.is_empty() || e.is_empty() {
                continue;
            }
            let decoding = DecodingKey::from_rsa_components(n, e).map_err(|_| AppError::unauthorized())?;
            map.insert(
                kid.clone(),
                Jwk {
                    kid,
                    alg: key.get("alg").and_then(|v| v.as_str()).map(|s| s.to_string()),
                    decoding,
                },
            );
        }
        self.keys = map;
        self.fetched_at = Some(Instant::now());
        Ok(())
    }

    pub fn get(&mut self, kid: &str) -> Result<Jwk, AppError> {
        let stale = self.fetched_at.map(|t| t.elapsed() > self.ttl).unwrap_or(true);
        if self.keys.is_empty() || stale || !self.keys.contains_key(kid) {
            if let Some(injected) = self.injected.clone() {
                self.load_from_value(&injected)?;
            } else {
                return Err(AppError::http(
                    StatusCode::SERVICE_UNAVAILABLE,
                    "Identity provider is not configured",
                ));
            }
        }
        self.keys.get(kid).cloned().ok_or_else(AppError::unauthorized)
    }
}

fn claim_path<'a>(claims: &'a Value, path: &str) -> Option<&'a Value> {
    let mut cur = claims;
    for part in path.split('.') {
        cur = cur.get(part)?;
    }
    Some(cur)
}

pub fn map_roles(claims: &Value, settings: &Settings) -> HashSet<String> {
    let raw = claim_path(claims, &settings.oidc_roles_claim);
    let values: Vec<String> = match raw {
        Some(Value::String(s)) => s.split_whitespace().map(|v| v.to_string()).collect(),
        Some(Value::Array(items)) => items.iter().filter_map(|v| v.as_str().map(|s| s.to_string())).collect(),
        _ => Vec::new(),
    };
    values
        .into_iter()
        .filter_map(|v| settings.role_mapping.get(&v).cloned())
        .collect()
}

fn algorithm(name: &str) -> Option<Algorithm> {
    match name {
        "RS256" => Some(Algorithm::RS256),
        "RS384" => Some(Algorithm::RS384),
        "RS512" => Some(Algorithm::RS512),
        "PS256" => Some(Algorithm::PS256),
        "PS384" => Some(Algorithm::PS384),
        "PS512" => Some(Algorithm::PS512),
        "ES256" => Some(Algorithm::ES256),
        "ES384" => Some(Algorithm::ES384),
        "EdDSA" => Some(Algorithm::EdDSA),
        _ => None,
    }
}

pub fn verify_token(token: &str, settings: &Settings, cache: &mut JwksCache) -> Result<Value, AppError> {
    let header = decode_header(token).map_err(|_| AppError::unauthorized())?;
    let alg_name = format!("{:?}", header.alg);
    if !settings.oidc_algorithms.iter().any(|a| a == &alg_name) {
        return Err(AppError::unauthorized());
    }
    let kid = header.kid.ok_or_else(AppError::unauthorized)?;
    let key = cache.get(&kid)?;
    if let Some(declared) = &key.alg {
        if declared != &alg_name {
            return Err(AppError::unauthorized());
        }
    }
    let alg = algorithm(&alg_name).ok_or_else(AppError::unauthorized)?;
    let mut validation = Validation::new(alg);
    validation.set_audience(&[&settings.oidc_audience]);
    validation.set_issuer(&[&settings.oidc_issuer]);
    validation.leeway = settings.oidc_leeway_seconds;
    validation.validate_nbf = true;
    validation.set_required_spec_claims(&["exp", "iat", "iss", "aud", &settings.oidc_subject_claim]);
    let data = decode::<Value>(token, &key.decoding, &validation).map_err(|_| AppError::unauthorized())?;
    Ok(data.claims)
}

fn header_value<'a>(headers: &'a HeaderMap, name: &str) -> Option<&'a str> {
    headers.get(name).and_then(|v| v.to_str().ok())
}

pub fn current_actor(
    headers: &HeaderMap,
    settings: &Settings,
    db: &Connection,
    cache: &Mutex<JwksCache>,
) -> Result<Actor, AppError> {
    let authorization = header_value(headers, "authorization");
    if settings.allow_dev_identity && !settings.is_production() && authorization.is_none() {
        return dev_actor(header_value(headers, "x-dev-user"), header_value(headers, "x-dev-role"));
    }
    let Some(authorization) = authorization else {
        return Err(AppError::unauthorized());
    };
    let Some(token) = authorization.strip_prefix("Bearer ") else {
        return Err(AppError::unauthorized());
    };
    let token = token.trim();
    if token.is_empty() || token.len() > 8192 {
        return Err(AppError::unauthorized());
    }
    if settings.oidc_jwks_url.is_empty() {
        return Err(AppError::http(
            StatusCode::SERVICE_UNAVAILABLE,
            "Identity provider is not configured",
        ));
    }
    let claims = {
        let mut guard = cache.lock().map_err(|_| AppError::Internal)?;
        verify_token(token, settings, &mut guard)?
    };
    let subject = claims
        .get(&settings.oidc_subject_claim)
        .and_then(|v| v.as_str())
        .unwrap_or("");
    if subject.is_empty() || subject.len() > 255 {
        return Err(AppError::unauthorized());
    }
    let mut roles = map_roles(&claims, settings);
    let mut stmt = db
        .prepare("SELECT role FROM role_assignments WHERE issuer = ?1 AND subject = ?2")
        .map_err(|_| AppError::Internal)?;
    let assigned = stmt
        .query_map(rusqlite::params![settings.oidc_issuer, subject], |row| {
            row.get::<_, String>(0)
        })
        .map_err(|_| AppError::Internal)?;
    for role in assigned.flatten() {
        roles.insert(role);
    }
    roles.retain(|r| is_valid_role(r));
    Ok(Actor {
        user_id: subject.to_string(),
        roles,
        issuer: settings.oidc_issuer.clone(),
    })
}

fn dev_actor(user: Option<&str>, role: Option<&str>) -> Result<Actor, AppError> {
    let (Some(user), Some(role)) = (user, role) else {
        return Err(AppError::unauthorized());
    };
    if user.is_empty() || user.len() > 255 {
        return Err(AppError::forbidden("Unknown development role"));
    }
    let roles: HashSet<String> = role
        .split(',')
        .map(|r| r.trim().to_ascii_lowercase())
        .filter(|r| !r.is_empty())
        .collect();
    if roles.is_empty() || !roles.iter().all(|r| is_valid_role(r)) {
        return Err(AppError::forbidden("Unknown development role"));
    }
    Ok(Actor {
        user_id: format!("dev:{user}"),
        roles,
        issuer: DEV_ISSUER.into(),
    })
}

pub fn require(actor: &Actor, roles: &[&str]) -> Result<(), AppError> {
    if actor.has(roles) {
        Ok(())
    } else {
        Err(AppError::forbidden("Insufficient role"))
    }
}
