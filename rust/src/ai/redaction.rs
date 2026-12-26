// Copyright 2026 Roy Woods
//! Redaction of identifiers and secrets before anything reaches a model or a client.

use regex::Regex;
use serde_json::Value;
use std::collections::HashSet;
use std::sync::OnceLock;

const REDACTED: &str = "[REDACTED]";

fn sensitive_keys() -> HashSet<&'static str> {
    [
        "password",
        "passwd",
        "secret",
        "token",
        "access_token",
        "api_key",
        "authorization",
        "ssn",
        "owner_id",
        "submitted_by",
        "approved_by",
        "published_by",
        "recalled_by",
        "created_by",
    ]
    .into_iter()
    .collect()
}

fn patterns() -> &'static [(Regex, &'static str)] {
    static PATTERNS: OnceLock<Vec<(Regex, &'static str)>> = OnceLock::new();
    PATTERNS.get_or_init(|| {
        vec![
            (Regex::new(r"\b\d{3}-\d{2}-\d{4}\b").unwrap(), "[SSN]"),
            (
                Regex::new(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}").unwrap(),
                "[EMAIL]",
            ),
            (
                Regex::new(r"(?i)\b(bearer|basic)\s+[a-z0-9._~+/=-]{8,}").unwrap(),
                "$1 [REDACTED]",
            ),
        ]
    })
}

pub fn redact_text(value: &str) -> String {
    let mut out = value.to_string();
    for (re, repl) in patterns() {
        out = re.replace_all(&out, *repl).into_owned();
    }
    out
}

pub fn redact_value(value: &Value) -> Value {
    match value {
        Value::String(s) => Value::String(redact_text(s)),
        Value::Array(items) => Value::Array(items.iter().map(redact_value).collect()),
        Value::Object(map) => {
            let keys = sensitive_keys();
            let mut out = serde_json::Map::new();
            for (k, v) in map {
                if keys.contains(k.to_ascii_lowercase().as_str()) {
                    out.insert(k.clone(), Value::String(REDACTED.into()));
                } else {
                    out.insert(k.clone(), redact_value(v));
                }
            }
            Value::Object(out)
        }
        other => other.clone(),
    }
}
