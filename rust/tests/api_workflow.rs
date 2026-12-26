// Copyright 2026 Roy Woods
mod common;

use axum::http::StatusCode;
use common::*;
use serde_json::json;

#[tokio::test]
async fn health_and_ready_and_security_headers() {
    let app = TestApp::new();
    let (status, body, headers) = app.request("GET", "/health", None, None).await;
    assert_eq!(status, StatusCode::OK);
    assert_eq!(body["status"], "ok");
    assert!(headers
        .get("content-security-policy")
        .unwrap()
        .to_str()
        .unwrap()
        .contains("default-src 'none'"));
    assert_eq!(headers.get("x-content-type-options").unwrap(), "nosniff");
    assert_eq!(headers.get("x-frame-options").unwrap(), "DENY");
    assert!(headers.get("x-request-id").is_some());
    assert!(headers.get("strict-transport-security").is_none());
    let (status, body, _) = app.request("GET", "/ready", None, None).await;
    assert_eq!(status, StatusCode::OK);
    assert_eq!(body["status"], "ready");
}

#[tokio::test]
async fn full_editorial_workflow_and_public_read() {
    let app = TestApp::new();
    let (status, created, _) = app.request("POST", "/api/content", author(), Some(draft_body())).await;
    assert_eq!(status, StatusCode::CREATED, "{created}");
    assert_eq!(created["status"], "draft");
    assert_eq!(created["owner_id"], "dev:alice");
    let id = created["id"].as_i64().unwrap();

    let (status, submitted, _) = app
        .request("POST", &format!("/api/content/{id}/submit"), author(), None)
        .await;
    assert_eq!(status, StatusCode::OK);
    assert_eq!(submitted["status"], "in_review");

    let (status, denied, _) = app
        .request("POST", &format!("/api/content/{id}/approve"), author(), None)
        .await;
    assert_eq!(status, StatusCode::FORBIDDEN);
    assert_eq!(denied["detail"], "Insufficient role");

    let (status, approved, _) = app
        .request("POST", &format!("/api/content/{id}/approve"), reviewer(), None)
        .await;
    assert_eq!(status, StatusCode::OK, "{approved}");
    assert_eq!(approved["status"], "approved");

    let (status, published, _) = app
        .request("POST", &format!("/api/content/{id}/publish"), publisher(), None)
        .await;
    assert_eq!(status, StatusCode::OK, "{published}");
    assert_eq!(published["is_live"], true);

    let (status, public, _) = app
        .request("GET", "/api/public/content/heart-health-basics", None, None)
        .await;
    assert_eq!(status, StatusCode::OK);
    assert_eq!(public["revision"], 1);

    let (status, edited, _) = app
        .request(
            "PUT",
            &format!("/api/content/{id}"),
            author(),
            Some(json!({"title": "Heart health basics", "body": "<p>Updated synthetic educational content.</p>"})),
        )
        .await;
    assert_eq!(status, StatusCode::OK, "{edited}");
    assert_eq!(edited["current_revision"], 2);
    assert_eq!(edited["is_live"], true);
    let (_, public, _) = app
        .request("GET", "/api/public/content/heart-health-basics", None, None)
        .await;
    assert_eq!(public["revision"], 1);

    let (status, withdrawn, _) = app
        .request(
            "POST",
            &format!("/api/content/{id}/withdraw"),
            publisher(),
            Some(json!({"reason": "outdated"})),
        )
        .await;
    assert_eq!(status, StatusCode::OK, "{withdrawn}");
    let (status, _, _) = app
        .request("GET", "/api/public/content/heart-health-basics", None, None)
        .await;
    assert_eq!(status, StatusCode::NOT_FOUND);

    let (status, verify, _) = app.request("GET", "/api/audit/verify", admin(), None).await;
    assert_eq!(status, StatusCode::OK);
    assert_eq!(verify["valid"], true);
}

#[tokio::test]
async fn sanitizes_input_and_hides_other_authors() {
    let app = TestApp::new();
    let (status, item, _) = app
        .request(
            "POST",
            "/api/content",
            author(),
            Some(json!({
                "title": "<b>Heart</b> health",
                "body": "<p>Hi</p><script>alert(1)</script>",
                "topic": "<i>cardio</i>",
                "audience": ["<b>patient</b>", "patient", "carer"],
                "metadata": {"level": "<b>plain</b>", "n": 3, "ok": true, "none": null}
            })),
        )
        .await;
    assert_eq!(status, StatusCode::CREATED, "{item}");
    assert_eq!(item["revision"]["title"], "Heart health");
    assert_eq!(item["revision"]["body"], "<p>Hi</p>");
    assert_eq!(item["topic"], "cardio");
    let id = item["id"].as_i64().unwrap();
    let (status, _, _) = app
        .request("GET", &format!("/api/content/{id}"), Some(("erin", "author")), None)
        .await;
    assert_eq!(status, StatusCode::NOT_FOUND);
}

#[tokio::test]
async fn rejects_invalid_payloads_without_echo() {
    let app = TestApp::new();
    let (status, body, _) = app
        .request(
            "POST",
            "/api/content",
            author(),
            Some(json!({"title": "SECRET-PHI-MARKER".repeat(20), "body": "x"})),
        )
        .await;
    assert_eq!(status, StatusCode::UNPROCESSABLE_ENTITY);
    assert!(!body.to_string().contains("SECRET-PHI-MARKER"));
}

#[tokio::test]
async fn separation_of_duties_blocks_self_approval() {
    let app = TestApp::new();
    let (_, created, _) = app
        .request("POST", "/api/content", Some(("root", "admin")), Some(draft_body()))
        .await;
    let id = created["id"].as_i64().unwrap();
    app.request(
        "POST",
        &format!("/api/content/{id}/submit"),
        Some(("root", "admin")),
        None,
    )
    .await;
    let (status, body, _) = app
        .request(
            "POST",
            &format!("/api/content/{id}/approve"),
            Some(("root", "admin")),
            None,
        )
        .await;
    assert_eq!(status, StatusCode::FORBIDDEN);
    assert!(body["detail"].as_str().unwrap().contains("Separation of duties"));
}

#[tokio::test]
async fn templates_and_me() {
    let app = TestApp::new();
    let (status, me, _) = app.request("GET", "/api/me", author(), None).await;
    assert_eq!(status, StatusCode::OK);
    assert_eq!(me["user_id"], "dev:alice");
    let (status, tmpl, _) = app
        .request(
            "POST",
            "/api/templates",
            admin(),
            Some(json!({"name": "Leaflet", "metadata_schema": {"level": "plain"}})),
        )
        .await;
    assert_eq!(status, StatusCode::CREATED, "{tmpl}");
    let (status, list, _) = app.request("GET", "/api/templates", author(), None).await;
    assert_eq!(status, StatusCode::OK);
    assert_eq!(list[0]["name"], "Leaflet");
}
