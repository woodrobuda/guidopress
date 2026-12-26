// Copyright 2026 Roy Woods
//! Optional local web chat UI. Read-only, advisory, loopback by default.

use super::backend::{backend_from_env, ChatBackend, MockBackend};
use super::killswitch::require_enabled;
use super::tools::{available, call, Principal};
use axum::extract::State;
use axum::http::{HeaderMap, StatusCode};
use axum::response::{Html, IntoResponse};
use axum::routing::{get, post};
use axum::{Json, Router};
use serde::Deserialize;
use serde_json::{json, Value};
use std::collections::HashMap;
use std::sync::Arc;

#[derive(Clone)]
struct ChatState {
    db_path: String,
    env: HashMap<String, String>,
    principal: Principal,
}

const PAGE: &str = r#"<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>Guidopress AI assistant</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
body { font-family: sans-serif; margin: 1.5rem; }
.banner { background: #fff3cd; padding: 0.75rem; }
</style></head>
<body>
<h1>Guidopress AI assistant</h1>
<p class="banner">Read-only and advisory. Synthetic data, research use only, not a medical device, not for clinical use.
Nothing is changed from here; drafts and proposals must be applied by a person through the normal workflow.</p>
<p>POST /api/tools or /api/chat with a JSON body. AI never approves or publishes.</p>
</body></html>
"#;

pub fn router(db_path: String, env: HashMap<String, String>, principal: Principal) -> Result<Router, String> {
    require_enabled(Some(&env))?;
    let state = Arc::new(ChatState {
        db_path,
        env,
        principal,
    });
    Ok(Router::new()
        .route("/", get(index))
        .route("/api/tools", post(tools))
        .route("/api/chat", post(chat))
        .with_state(state))
}

async fn index() -> Html<&'static str> {
    Html(PAGE)
}

#[derive(Deserialize)]
struct ToolCall {
    name: String,
    #[serde(default)]
    arguments: Value,
}

async fn tools(State(state): State<Arc<ChatState>>, Json(payload): Json<ToolCall>) -> impl IntoResponse {
    match call(
        &state.db_path,
        &state.principal,
        &payload.name,
        &payload.arguments,
        Some(&state.env),
    ) {
        Ok(value) => Json(value).into_response(),
        Err(err) => (StatusCode::BAD_REQUEST, Json(json!({"detail": err}))).into_response(),
    }
}

#[derive(Deserialize)]
struct ChatIn {
    message: String,
}

async fn chat(
    State(state): State<Arc<ChatState>>,
    headers: HeaderMap,
    Json(payload): Json<ChatIn>,
) -> impl IntoResponse {
    let _ = headers;
    let backend: Box<dyn ChatBackend> = match backend_from_env(&state.env) {
        Ok(Some(b)) => b,
        Ok(None) => Box::new(MockBackend::new(
            "No model is configured. Use the tool panel. Nothing was changed.",
        )),
        Err(err) => return (StatusCode::SERVICE_UNAVAILABLE, Json(json!({"detail": err}))).into_response(),
    };
    let tools = available(&state.principal);
    let messages = vec![
        json!({"role": "system", "content": "You are a read-only advisory assistant. Synthetic data only. Never approve or publish."}),
        json!({"role": "user", "content": payload.message}),
    ];
    match backend.complete(&messages, &[]) {
        Ok(reply) => Json(json!({
            "reply": reply.get("content").cloned().unwrap_or(json!("")),
            "advisory": true,
            "tools": tools.iter().map(|t| t.name).collect::<Vec<_>>(),
        }))
        .into_response(),
        Err(err) => (StatusCode::BAD_GATEWAY, Json(json!({"detail": err}))).into_response(),
    }
}
