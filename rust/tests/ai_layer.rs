// Copyright 2026 Roy Woods
#![cfg(feature = "ai")]

mod common;

use axum::http::StatusCode;
use common::*;
use guidopress::ai::backend::MockBackend;
use guidopress::ai::killswitch::{ai_enabled, EXIT_DISABLED};
use guidopress::ai::tools::{call, map_app_role, Principal};
use serde_json::json;
use std::collections::HashMap;
use std::sync::Arc;

#[test]
fn kill_switch_default_off_and_disabled_wins() {
    assert!(!ai_enabled(Some(&HashMap::new())));
    let mut on = HashMap::new();
    on.insert("REPO_AI_ENABLED".into(), "1".into());
    assert!(ai_enabled(Some(&on)));
    on.insert("REPO_AI_DISABLED".into(), "1".into());
    on.insert("REPO_AI_BASE_URL".into(), "https://api.example.org/v1".into());
    assert!(!ai_enabled(Some(&on)));
    assert_eq!(EXIT_DISABLED, 3);
}

#[test]
fn mock_backend_records_calls_without_network() {
    let backend = MockBackend::new("advisory");
    let reply = backend.complete_for_test();
    assert_eq!(reply, "advisory");
    assert_eq!(backend.call_count(), 1);
}

trait CompleteHelper {
    fn complete_for_test(&self) -> String;
}

impl CompleteHelper for MockBackend {
    fn complete_for_test(&self) -> String {
        use guidopress::ai::backend::ChatBackend;
        self.complete(&[], &[]).unwrap()["content"]
            .as_str()
            .unwrap()
            .to_string()
    }
}

#[tokio::test]
async fn staff_ai_disabled_by_default() {
    let app = TestApp::new();
    let (_, created, _) = app.request("POST", "/api/content", author(), Some(draft_body())).await;
    let id = created["id"].as_i64().unwrap();
    let (status, body, _) = app.request("GET", "/api/ai/status", author(), None).await;
    assert_eq!(status, StatusCode::OK);
    assert_eq!(body["ai_features"], "disabled");
    let (status, _, _) = app
        .request(
            "POST",
            &format!("/api/content/{id}/ai/draft"),
            author(),
            Some(json!({})),
        )
        .await;
    assert_eq!(status, StatusCode::FORBIDDEN);
}

#[tokio::test]
async fn staff_ai_enabled_creates_labelled_draft_only() {
    std::env::set_var("REPO_AI_ENABLED", "1");
    std::env::remove_var("REPO_AI_DISABLED");
    let app = TestApp::with_ai(true);
    let (_, created, _) = app.request("POST", "/api/content", author(), Some(draft_body())).await;
    let id = created["id"].as_i64().unwrap();
    let (status, drafted, _) = app
        .request(
            "POST",
            &format!("/api/content/{id}/ai/draft"),
            author(),
            Some(json!({"instruction": "shorten"})),
        )
        .await;
    assert_eq!(status, StatusCode::OK, "{drafted}");
    assert_eq!(drafted["status"], "draft");
    assert_eq!(drafted["revision"]["provenance"], "ai_assisted");
    assert!(drafted["revision"]["ai_label"].as_str().unwrap().contains("AI-drafted"));
    assert!(!drafted["revision"]["body"].as_str().unwrap().contains("script"));
    std::env::remove_var("REPO_AI_ENABLED");
}

#[test]
fn tools_are_role_scoped_and_never_mutate() {
    let dir = tempfile::tempdir().unwrap();
    let path = dir.path().join("ai.db");
    let conn = guidopress::db::open(path.to_str().unwrap()).unwrap();
    conn.execute(
        "INSERT INTO content_items (slug, status, owner_id, topic, audience, current_revision, created_at, updated_at, is_live, needs_rereview)
         VALUES ('live-one', 'published', 'dev:alice', 'wellness', '[]', 1, '2026-01-01T00:00:00.000000+00:00', '2026-01-01T00:00:00.000000+00:00', 1, 0)",
        [],
    )
    .unwrap();
    conn.execute(
        "INSERT INTO content_revisions (item_id, revision_number, title, body, metadata_json, change_note, created_by, created_at, provenance)
         VALUES (1, 1, 'Live', '<p>Synthetic</p>', '{}', '', 'dev:alice', '2026-01-01T00:00:00.000000+00:00', 'human')",
        [],
    )
    .unwrap();
    drop(conn);

    let mut env = HashMap::new();
    env.insert("REPO_AI_ENABLED".into(), "1".into());
    let viewer = Principal {
        id: "v".into(),
        role: "viewer".into(),
    };
    let analyst = Principal {
        id: "a".into(),
        role: "analyst".into(),
    };
    let listed = call(
        path.to_str().unwrap(),
        &viewer,
        "list_content_items",
        &json!({}),
        Some(&env),
    )
    .unwrap();
    assert!(listed["items"]
        .as_array()
        .unwrap()
        .iter()
        .any(|i| i["slug"] == "live-one"));
    let denied = call(
        path.to_str().unwrap(),
        &viewer,
        "review_workload",
        &json!({}),
        Some(&env),
    );
    assert!(denied.is_err());
    let workload = call(
        path.to_str().unwrap(),
        &analyst,
        "review_workload",
        &json!({}),
        Some(&env),
    )
    .unwrap();
    assert_eq!(workload["never_approves"], true);
    let verify = call(path.to_str().unwrap(), &analyst, "audit_verify", &json!({}), Some(&env)).unwrap();
    assert_eq!(verify["valid"], true);
    let draft = call(
        path.to_str().unwrap(),
        &analyst,
        "draft_wording",
        &json!({"item_id": 1}),
        Some(&env),
    )
    .unwrap();
    assert_eq!(draft["saved"], false);
    assert_eq!(draft["published"], false);
    assert_eq!(map_app_role(&["author".into()]), Some("viewer"));
    assert_eq!(map_app_role(&["reviewer".into()]), Some("analyst"));

    env.insert("REPO_AI_DISABLED".into(), "1".into());
    let blocked = call(path.to_str().unwrap(), &analyst, "audit_verify", &json!({}), Some(&env));
    assert!(blocked.is_err());
    let _ = Arc::new(());
}
