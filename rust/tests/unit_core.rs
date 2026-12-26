// Copyright 2026 Roy Woods
use guidopress::advisory::{completeness_check, revision_diff};
use guidopress::audit::{compute_hash, GENESIS};
use guidopress::auth::Actor;
use guidopress::config::{test_settings, AppEnv, Settings};
use guidopress::sanitize::{clean_html, plain_text, slugify_default};
use guidopress::workflow::{check_can_approve, ensure_transition, review_cycle_days};
use std::collections::HashSet;

#[test]
fn sanitize_matches_reference_examples() {
    assert_eq!(clean_html("<script>alert(1)</script><p>ok</p>"), "<p>ok</p>");
    assert_eq!(plain_text("Fish &amp; chips"), "Fish & chips");
    assert_eq!(slugify_default("Café  & Côte: Hydration!"), "cafe-cote-hydration");
}

#[test]
fn audit_hash_is_stable() {
    let details = serde_json::json!({"revision": 1});
    let hash = compute_hash(
        1,
        "dev:alice",
        "content.created",
        "content",
        "1",
        &details,
        "2026-10-31T18:00:00.123456+00:00",
        GENESIS,
    );
    assert_eq!(hash, "60163d7b02180260e5aa8081386377055f2f3270df59c9be4a4df18389d94535");
}

#[test]
fn workflow_and_sod() {
    assert_eq!(ensure_transition("draft", "submit").unwrap(), "in_review");
    assert!(ensure_transition("draft", "approve").is_err());
    let actor = Actor {
        user_id: "dev:alice".into(),
        roles: HashSet::from(["reviewer".into()]),
        issuer: "urn:guidopress:dev".into(),
    };
    assert!(check_can_approve("dev:alice", &[], Some("dev:alice"), &actor).is_err());
    assert_eq!(review_cycle_days(12), 365);
}

#[test]
fn production_config_fails_closed() {
    let mut settings = test_settings("x.db");
    settings.app_env = AppEnv::Production;
    settings.allow_dev_identity = true;
    assert!(settings.validate().is_err());
    let _ = Settings::from_env();
}

#[test]
fn advisory_helpers_are_read_only() {
    let incomplete = completeness_check("Hydration", "<p>Drink water.</p>");
    assert_eq!(incomplete["complete"], false);
    let diff = revision_diff("A", "<p>one</p>", "B", "<p>two</p>");
    assert_eq!(diff["title_changed"], true);
}
