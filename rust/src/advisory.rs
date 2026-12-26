// Copyright 2026 Roy Woods
//! Deterministic advisory helpers: revision comparison, completeness, readability, SoD overview.
//! These never mutate content and never approve or publish.

use crate::sanitize::plain_text;
use serde_json::{json, Value};

pub const REQUIRED_SECTIONS: &[&str] = &["What this is", "What you can do", "When to get help"];
pub const TARGET_GRADE_MIN: f64 = 6.0;
pub const TARGET_GRADE_MAX: f64 = 8.0;

fn syllables(word: &str) -> usize {
    let w = word.to_ascii_lowercase();
    let mut count = 0usize;
    let mut prev_vowel = false;
    for ch in w.chars() {
        let vowel = matches!(ch, 'a' | 'e' | 'i' | 'o' | 'u' | 'y');
        if vowel && !prev_vowel {
            count += 1;
        }
        prev_vowel = vowel;
    }
    if w.ends_with('e') && count > 1 {
        count -= 1;
    }
    count.max(1)
}

pub fn flesch_kincaid_grade(text: &str) -> f64 {
    let plain = plain_text(text);
    let sentences = plain
        .split(['.', '!', '?'])
        .filter(|s| !s.trim().is_empty())
        .count()
        .max(1);
    let words: Vec<&str> = plain.split_whitespace().collect();
    if words.is_empty() {
        return 0.0;
    }
    let syll: usize = words.iter().map(|w| syllables(w)).sum();
    let w = words.len() as f64;
    let s = sentences as f64;
    0.39 * (w / s) + 11.8 * (syll as f64 / w) - 15.59
}

pub fn completeness_check(title: &str, body: &str) -> Value {
    let plain = plain_text(body);
    let haystack = format!("{title}\n{plain}").to_ascii_lowercase();
    let mut missing = Vec::new();
    for section in REQUIRED_SECTIONS {
        if !haystack.contains(&section.to_ascii_lowercase()) {
            missing.push(*section);
        }
    }
    let grade = flesch_kincaid_grade(body);
    let reading_ok =
        (TARGET_GRADE_MIN..=TARGET_GRADE_MAX).contains(&grade) || (grade > 0.0 && grade < TARGET_GRADE_MIN);
    json!({
        "title": title,
        "required_sections": REQUIRED_SECTIONS,
        "missing_sections": missing,
        "complete": missing.is_empty(),
        "reading_level_grade": (grade * 10.0).round() / 10.0,
        "reading_level_target": [TARGET_GRADE_MIN, TARGET_GRADE_MAX],
        "reading_level_ok": reading_ok && grade <= TARGET_GRADE_MAX + 0.5,
        "advisory": true,
        "disclaimer": "Research and non-clinical use only. Not a medical device. Synthetic data only.",
    })
}

pub fn revision_diff(from_title: &str, from_body: &str, to_title: &str, to_body: &str) -> Value {
    let from_plain = plain_text(from_body);
    let to_plain = plain_text(to_body);
    json!({
        "title_changed": from_title != to_title,
        "from_title": from_title,
        "to_title": to_title,
        "body_changed": from_body != to_body,
        "from_chars": from_body.len(),
        "to_chars": to_body.len(),
        "from_plain": from_plain,
        "to_plain": to_plain,
        "summary": if from_title == to_title && from_body == to_body {
            "No textual change between the two immutable revisions."
        } else {
            "The later revision differs from the earlier immutable revision. Review the title and body fields."
        },
        "advisory": true,
    })
}

pub fn sod_overview(
    owner_id: &str,
    submitted_by: Option<&str>,
    approved_by: Option<&str>,
    revision_authors: &[String],
    actor_id: &str,
) -> Value {
    let mut authors = revision_authors.to_vec();
    authors.push(owner_id.to_string());
    authors.sort();
    authors.dedup();
    let actor_is_author = authors.iter().any(|a| a == actor_id);
    let actor_is_submitter = submitted_by == Some(actor_id);
    let actor_is_approver = approved_by == Some(actor_id);
    json!({
        "authors": authors,
        "submitted_by": submitted_by,
        "approved_by": approved_by,
        "caller_is_author": actor_is_author,
        "caller_is_submitter": actor_is_submitter,
        "caller_is_approver": actor_is_approver,
        "caller_may_approve": !actor_is_author && !actor_is_submitter,
        "caller_may_publish": !actor_is_approver && !actor_is_author,
        "never_approves": true,
        "never_publishes": true,
        "advisory": true,
    })
}
