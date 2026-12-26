// Copyright 2026 Roy Woods
//! Pluggable OpenAI-compatible chat backend. Off unless the kill switch is on.
//! Tests inject a mock and never open a network connection.

use super::killswitch::{ai_enabled, DISABLED_MESSAGE};
use serde_json::{json, Value};
use std::collections::HashMap;
use std::sync::Mutex;

pub trait ChatBackend: Send + Sync {
    fn complete(&self, messages: &[Value], tools: &[Value]) -> Result<Value, String>;
}

#[derive(Default)]
pub struct MockBackend {
    pub reply: String,
    pub calls: Mutex<u32>,
}

impl MockBackend {
    pub fn new(reply: impl Into<String>) -> Self {
        Self {
            reply: reply.into(),
            calls: Mutex::new(0),
        }
    }

    pub fn call_count(&self) -> u32 {
        self.calls.lock().map(|c| *c).unwrap_or(0)
    }
}

impl ChatBackend for MockBackend {
    fn complete(&self, _messages: &[Value], _tools: &[Value]) -> Result<Value, String> {
        if let Ok(mut calls) = self.calls.lock() {
            *calls += 1;
        }
        Ok(json!({"role": "assistant", "content": self.reply}))
    }
}

pub struct DisabledBackend;

impl ChatBackend for DisabledBackend {
    fn complete(&self, _messages: &[Value], _tools: &[Value]) -> Result<Value, String> {
        Err(DISABLED_MESSAGE.to_string())
    }
}

pub fn backend_from_env(env: &HashMap<String, String>) -> Result<Option<Box<dyn ChatBackend>>, String> {
    if !ai_enabled(Some(env)) {
        return Ok(None);
    }
    let base = env.get("REPO_AI_BASE_URL").cloned().unwrap_or_default();
    let model = env.get("REPO_AI_MODEL").cloned().unwrap_or_default();
    if base.is_empty() && model.is_empty() {
        return Ok(None);
    }
    if env.get("GUIDOPRESS_AI_MOCK").map(|v| v == "1").unwrap_or(false) {
        return Ok(Some(Box::new(MockBackend::new(
            "Advisory reply from the mock backend. Nothing was changed.",
        ))));
    }
    // Live HTTP is compiled only with the ai feature and is never used in tests/CI.
    #[cfg(feature = "ai")]
    {
        Ok(Some(Box::new(HttpBackend {
            base,
            model,
            env: env.clone(),
        })))
    }
    #[cfg(not(feature = "ai"))]
    {
        let _ = (base, model);
        Ok(None)
    }
}

#[cfg(feature = "ai")]
struct HttpBackend {
    base: String,
    model: String,
    env: HashMap<String, String>,
}

#[cfg(feature = "ai")]
impl ChatBackend for HttpBackend {
    fn complete(&self, messages: &[Value], tools: &[Value]) -> Result<Value, String> {
        if !ai_enabled(Some(&self.env)) {
            return Err(DISABLED_MESSAGE.to_string());
        }
        if std::env::var("GUIDOPRESS_TEST_NO_NETWORK").ok().as_deref() == Some("1") {
            return Err("network disabled in tests".into());
        }
        let url = format!("{}/chat/completions", self.base.trim_end_matches('/'));
        let mut payload = json!({
            "model": self.model,
            "messages": messages,
            "temperature": 0.1,
            "max_tokens": 800,
            "stream": false,
        });
        if !tools.is_empty() {
            payload["tools"] = json!(tools);
            payload["tool_choice"] = json!("auto");
        }
        let client = reqwest::blocking::Client::builder()
            .timeout(std::time::Duration::from_secs(60))
            .redirect(reqwest::redirect::Policy::none())
            .build()
            .map_err(|_| "model backend unreachable".to_string())?;
        let mut req = client.post(url).json(&payload);
        if let Some(key_var) = self.env.get("REPO_AI_API_KEY_ENV") {
            if let Some(key) = self.env.get(key_var) {
                req = req.bearer_auth(key);
            }
        } else if let Some(key) = self.env.get("REPO_AI_API_KEY") {
            req = req.bearer_auth(key);
        }
        let response = req.send().map_err(|_| "model backend unreachable".to_string())?;
        if !response.status().is_success() {
            return Err(format!("model backend returned HTTP {}", response.status().as_u16()));
        }
        let body: Value = response
            .json()
            .map_err(|_| "model backend returned an unexpected response".to_string())?;
        body.pointer("/choices/0/message")
            .cloned()
            .ok_or_else(|| "model backend returned an unexpected response".to_string())
    }
}
