// Copyright 2026 Roy Woods
//! Master kill switch: AI access is OFF unless REPO_AI_ENABLED is explicitly on.
//! REPO_AI_DISABLED always wins.

use std::collections::HashMap;
use std::env;

pub const ENABLE_VAR: &str = "REPO_AI_ENABLED";
pub const DISABLE_VAR: &str = "REPO_AI_DISABLED";
pub const EXIT_DISABLED: i32 = 3;

pub const DISABLED_MESSAGE: &str = "AI access is disabled. Set REPO_AI_ENABLED=1 (and leave REPO_AI_DISABLED unset) to enable it; REPO_AI_DISABLED=1 always keeps it off. Nothing was started and no model was contacted.";

fn source_map(env_map: Option<&HashMap<String, String>>) -> HashMap<String, String> {
    if let Some(map) = env_map {
        return map.clone();
    }
    env::vars().collect()
}

pub fn ai_enabled(env_map: Option<&HashMap<String, String>>) -> bool {
    let source = source_map(env_map);
    let disabled = source
        .get(DISABLE_VAR)
        .map(|v| v.trim().to_ascii_lowercase())
        .unwrap_or_default();
    if !matches!(disabled.as_str(), "" | "0" | "false" | "no" | "off") {
        return false;
    }
    let enabled = source
        .get(ENABLE_VAR)
        .map(|v| v.trim().to_ascii_lowercase())
        .unwrap_or_default();
    matches!(enabled.as_str(), "1" | "true" | "yes" | "on")
}

pub fn require_enabled(env_map: Option<&HashMap<String, String>>) -> Result<(), String> {
    if ai_enabled(env_map) {
        Ok(())
    } else {
        Err(DISABLED_MESSAGE.to_string())
    }
}
