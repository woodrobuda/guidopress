// Copyright 2026 Roy Woods
//! Explicit content state machine and separation-of-duties rules.

use crate::auth::Actor;
use crate::config::Settings;
use crate::error::AppError;
use axum::http::StatusCode;
use std::collections::{HashMap, HashSet};

pub const STATUSES: &[&str] = &["draft", "in_review", "rejected", "approved", "published", "withdrawn"];

pub fn target_status(action: &str) -> Option<&'static str> {
    match action {
        "edit" => Some("draft"),
        "submit" => Some("in_review"),
        "approve" => Some("approved"),
        "reject" => Some("rejected"),
        "publish" => Some("published"),
        "withdraw" => Some("withdrawn"),
        _ => None,
    }
}

pub fn allowed_from(action: &str) -> &'static [&'static str] {
    match action {
        "edit" => &["draft", "rejected", "withdrawn", "published"],
        "submit" => &["draft"],
        "approve" | "reject" => &["in_review"],
        "publish" => &["approved"],
        "withdraw" => &["published"],
        _ => &[],
    }
}

pub fn ensure_transition(current: &str, action: &str) -> Result<&'static str, AppError> {
    if !allowed_from(action).contains(&current) {
        return Err(AppError::conflict(format!(
            "Cannot {action} content in state '{current}'"
        )));
    }
    target_status(action).ok_or_else(|| AppError::http(StatusCode::INTERNAL_SERVER_ERROR, "unknown action"))
}

pub fn authors(owner_id: &str, revision_authors: &[String]) -> HashSet<String> {
    let mut ids = HashSet::new();
    ids.insert(owner_id.to_string());
    ids.extend(revision_authors.iter().cloned());
    ids
}

pub fn check_can_approve(
    owner_id: &str,
    revision_authors: &[String],
    submitted_by: Option<&str>,
    actor: &Actor,
) -> Result<(), AppError> {
    if authors(owner_id, revision_authors).contains(&actor.user_id) {
        return Err(AppError::forbidden(
            "Separation of duties: authors cannot approve their own content",
        ));
    }
    if submitted_by == Some(actor.user_id.as_str()) {
        return Err(AppError::forbidden("Separation of duties: submitter cannot approve"));
    }
    Ok(())
}

pub fn check_can_reject(
    owner_id: &str,
    revision_authors: &[String],
    submitted_by: Option<&str>,
    actor: &Actor,
) -> Result<(), AppError> {
    if authors(owner_id, revision_authors).contains(&actor.user_id) {
        return Err(AppError::forbidden(
            "Separation of duties: authors cannot review their own content",
        ));
    }
    if submitted_by == Some(actor.user_id.as_str()) {
        return Err(AppError::forbidden(
            "Separation of duties: submitter cannot review their own submission",
        ));
    }
    Ok(())
}

pub fn check_can_publish(
    owner_id: &str,
    revision_authors: &[String],
    approved_by: Option<&str>,
    actor: &Actor,
    settings: &Settings,
) -> Result<(), AppError> {
    if settings.sod_reviewer_cannot_publish && approved_by == Some(actor.user_id.as_str()) {
        return Err(AppError::forbidden(
            "Separation of duties: the approver cannot also publish",
        ));
    }
    if settings.sod_author_cannot_publish && authors(owner_id, revision_authors).contains(&actor.user_id) {
        return Err(AppError::forbidden(
            "Separation of duties: authors cannot publish their own content",
        ));
    }
    Ok(())
}

pub fn transition_table() -> HashMap<String, HashMap<String, Vec<String>>> {
    let mut out = HashMap::new();
    for action in ["edit", "submit", "approve", "reject", "publish", "withdraw"] {
        let mut mapping = HashMap::new();
        let target = target_status(action).unwrap_or("draft").to_string();
        for from in allowed_from(action) {
            mapping.insert((*from).to_string(), vec![target.clone()]);
        }
        out.insert(action.to_string(), mapping);
    }
    out
}

/// Python 3 `round` (banker's rounding) of `months * 365.25 / 12`.
pub fn review_cycle_days(months: i64) -> i64 {
    python_round(months as f64 * 365.25 / 12.0) as i64
}

fn python_round(value: f64) -> f64 {
    let floor = value.floor();
    let frac = value - floor;
    if (frac - 0.5).abs() < f64::EPSILON {
        if (floor as i64) % 2 == 0 {
            floor
        } else {
            floor + 1.0
        }
    } else {
        value.round()
    }
}
