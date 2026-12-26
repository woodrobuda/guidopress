// Copyright 2026 Roy Woods
#![allow(dead_code)]

use axum::body::Body;
use axum::http::{Request, StatusCode};
use guidopress::api::{router, AppState};
use guidopress::config::test_settings;
use guidopress::db;
use http_body_util::BodyExt;
use serde_json::{json, Value};
use std::sync::Arc;
use tower::ServiceExt;

pub struct TestApp {
    pub state: Arc<AppState>,
}

impl Default for TestApp {
    fn default() -> Self {
        Self::new()
    }
}

impl TestApp {
    pub fn new() -> Self {
        let conn = db::open_memory().expect("db");
        let settings = test_settings(":memory:");
        Self {
            state: Arc::new(AppState::new(settings, conn)),
        }
    }

    pub fn with_ai(settings_ai: bool) -> Self {
        let conn = db::open_memory().expect("db");
        let mut settings = test_settings(":memory:");
        settings.ai_enabled = settings_ai;
        settings.ai_provider = "fake".into();
        let state = Arc::new(AppState::new(settings, conn));
        if settings_ai {
            state.set_provider(Some(Arc::new(guidopress::staff_assist::FakeProvider::new(
                "<p>Rewritten plain-language draft.</p><script>alert(1)</script>",
            ))));
        }
        Self { state }
    }

    pub async fn request(
        &self,
        method: &str,
        path: &str,
        user: Option<(&str, &str)>,
        body: Option<Value>,
    ) -> (StatusCode, Value, axum::http::HeaderMap) {
        let mut builder = Request::builder().method(method).uri(path);
        if let Some((u, r)) = user {
            builder = builder.header("x-dev-user", u).header("x-dev-role", r);
        }
        let req = if let Some(body) = body {
            builder
                .header("content-type", "application/json")
                .body(Body::from(body.to_string()))
                .unwrap()
        } else {
            builder.body(Body::empty()).unwrap()
        };
        let response = router(self.state.clone()).oneshot(req).await.unwrap();
        let status = response.status();
        let headers = response.headers().clone();
        let bytes = response.into_body().collect().await.unwrap().to_bytes();
        let value = if bytes.is_empty() {
            Value::Null
        } else {
            serde_json::from_slice(&bytes).unwrap_or(Value::String(String::from_utf8_lossy(&bytes).into()))
        };
        (status, value, headers)
    }
}

pub fn author() -> Option<(&'static str, &'static str)> {
    Some(("alice", "author"))
}
pub fn reviewer() -> Option<(&'static str, &'static str)> {
    Some(("bob", "reviewer"))
}
pub fn publisher() -> Option<(&'static str, &'static str)> {
    Some(("carol", "publisher"))
}
pub fn admin() -> Option<(&'static str, &'static str)> {
    Some(("root", "admin"))
}

pub fn draft_body() -> Value {
    json!({
        "slug": "heart-health-basics",
        "title": "Heart health basics",
        "body": "<p>Synthetic educational content for testing only.</p>",
        "topic": "wellness",
        "audience": ["patient"],
        "metadata": {"reading_level": "plain"}
    })
}
