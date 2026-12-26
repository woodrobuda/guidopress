// Copyright 2026 Roy Woods
//! Optional AI drafting assistance. OFF by default (`AI_ENABLED=false`).
//! Output is always a draft. The model cannot change workflow state.

use crate::config::Settings;
use serde_json::{json, Value};

pub const AI_LABEL: &str = "AI-drafted — review before publishing";
pub const PROVENANCE_HUMAN: &str = "human";
pub const PROVENANCE_AI: &str = "ai_assisted";

pub const SYSTEM_PROMPT: &str = "You help a patient-information author draft plain-language health education content. Write clear, accurate, non-alarming text at roughly a 6th-8th grade reading level. Do not give individual medical advice, do not invent statistics or citations, and say when a clinician should be consulted. Your output is a draft that qualified humans will review and approve. Return only the requested text.";

#[derive(Debug, thiserror::Error)]
pub enum AssistError {
    #[error("AI features are disabled")]
    Disabled,
    #[error("model endpoint error")]
    Provider,
}

pub trait Provider: Send + Sync {
    fn name(&self) -> &str;
    fn complete(&self, system: &str, prompt: &str) -> Result<String, AssistError>;
}

#[derive(Default)]
pub struct FakeProvider {
    pub reply: String,
    pub calls: std::sync::Mutex<Vec<(String, String)>>,
}

impl FakeProvider {
    pub fn new(reply: impl Into<String>) -> Self {
        Self {
            reply: reply.into(),
            calls: std::sync::Mutex::new(Vec::new()),
        }
    }
}

impl Provider for FakeProvider {
    fn name(&self) -> &str {
        "fake"
    }

    fn complete(&self, system: &str, prompt: &str) -> Result<String, AssistError> {
        if let Ok(mut calls) = self.calls.lock() {
            calls.push((system.to_string(), prompt.to_string()));
        }
        Ok(self.reply.clone())
    }
}

pub fn status(settings: &Settings) -> Value {
    json!({
        "ai_features": if settings.ai_enabled { "enabled" } else { "disabled" },
        "enabled": settings.ai_enabled,
        "provider": if settings.ai_enabled { Value::String(settings.ai_provider.clone()) } else { Value::Null },
        "model": if settings.ai_enabled { Value::String(settings.ai_model.clone()) } else { Value::Null },
        "endpoint_is_local": settings.ai_endpoint_is_local(),
        "label": AI_LABEL,
        "notice": "AI output is saved only as a draft revision with ai_assisted provenance and must pass human review, approval and publication (separation of duties applies).",
    })
}

pub fn status_log_line(settings: &Settings) -> String {
    if !settings.ai_enabled {
        return "ai_features=disabled (default; set AI_ENABLED=true to opt in)".into();
    }
    let where_ = if settings.ai_endpoint_is_local() {
        "local"
    } else {
        "hosted (BAA required for PHI)"
    };
    format!(
        "ai_features=ENABLED provider={} model={} endpoint={where_}",
        settings.ai_provider, settings.ai_model
    )
}

pub fn build_prompt(task: &str, instruction: &str, title: &str, body: &str) -> String {
    let head = if task == "summarize" {
        "Write a short plain-language summary (3-5 sentences) of this patient-information article."
    } else {
        "Revise this patient-information article as a draft. Return only the new article body."
    };
    let extra = if instruction.is_empty() {
        String::new()
    } else {
        format!("\nAuthor instruction: {instruction}")
    };
    format!("{head}{extra}\n\nTitle: {title}\n\nArticle:\n{body}")
}

pub fn require_enabled(settings: &Settings) -> Result<(), AssistError> {
    if settings.ai_enabled {
        Ok(())
    } else {
        Err(AssistError::Disabled)
    }
}
