// Copyright 2026 Roy Woods
//! Input sanitisation: HTML allow-list, plain text, slugs, LIKE escaping.
//! Behaviour is matched to the frozen Python reference (`guidopress.sanitize`).

use ammonia::Builder;
use regex::Regex;
use std::collections::{HashMap, HashSet};
use std::sync::OnceLock;
use unicode_normalization::UnicodeNormalization;

fn control_re() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| Regex::new(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]").expect("control regex"))
}

fn slug_re() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| Regex::new(r"^[a-z0-9]+(?:-[a-z0-9]+)*$").expect("slug regex"))
}

fn strip_controls(value: &str) -> String {
    control_re().replace_all(value, "").into_owned()
}

fn allowed_tags() -> HashSet<&'static str> {
    [
        "p",
        "br",
        "h2",
        "h3",
        "h4",
        "ul",
        "ol",
        "li",
        "strong",
        "em",
        "b",
        "i",
        "u",
        "blockquote",
        "a",
        "table",
        "thead",
        "tbody",
        "tr",
        "th",
        "td",
        "abbr",
        "hr",
        "span",
    ]
    .into_iter()
    .collect()
}

fn allowed_attributes() -> HashMap<&'static str, HashSet<&'static str>> {
    let mut map = HashMap::new();
    map.insert("a", ["href", "title"].into_iter().collect());
    map.insert("abbr", ["title"].into_iter().collect());
    map.insert("th", ["scope"].into_iter().collect());
    map
}

/// Allow-list HTML sanitiser matching nh3/ammonia settings used by the Python reference.
pub fn clean_html(value: &str) -> String {
    let stripped = strip_controls(value);
    let tags = allowed_tags();
    let attributes = allowed_attributes();
    let schemes: HashSet<&str> = ["https", "mailto"].into_iter().collect();
    let mut builder = Builder::default();
    builder
        .tags(tags)
        .tag_attributes(attributes)
        .url_schemes(schemes)
        .link_rel(Some("noopener noreferrer nofollow"))
        .strip_comments(true);
    builder.clean(&stripped).to_string().trim().to_string()
}

/// Strip markup and control characters; collapse whitespace; drop angle brackets.
pub fn plain_text(value: &str) -> String {
    let stripped = strip_controls(value);
    let cleaned = Builder::default().tags(HashSet::new()).clean(&stripped).to_string();
    let unescaped = html_escape::decode_html_entities(&cleaned);
    let no_brackets = unescaped.replace(['<', '>'], "");
    no_brackets.split_whitespace().collect::<Vec<_>>().join(" ")
}

pub fn slugify(value: &str, max_length: usize) -> String {
    let norm: String = value.nfkd().filter(|c| c.is_ascii()).collect::<String>().to_lowercase();
    let mut slug = String::new();
    let mut last_hyphen = false;
    for ch in norm.chars() {
        if ch.is_ascii_alphanumeric() {
            slug.push(ch);
            last_hyphen = false;
        } else if !last_hyphen {
            slug.push('-');
            last_hyphen = true;
        }
    }
    let slug = slug.trim_matches('-');
    let truncated: String = slug.chars().take(max_length).collect();
    truncated.trim_matches('-').to_string()
}

pub fn slugify_default(value: &str) -> String {
    slugify(value, 180)
}

pub fn is_valid_slug(value: &str) -> bool {
    (2..=180).contains(&value.len()) && slug_re().is_match(value)
}

pub fn escape_like(value: &str) -> String {
    value.replace('\\', "\\\\").replace('%', "\\%").replace('_', "\\_")
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn strips_script_and_keeps_paragraph() {
        assert_eq!(clean_html("<script>alert(1)</script><p>ok</p>"), "<p>ok</p>");
    }

    #[test]
    fn plain_text_collapses() {
        assert_eq!(plain_text("  <b>Hello</b>\u{0000}  world "), "Hello world");
        assert_eq!(plain_text("Fish &amp; chips"), "Fish & chips");
    }

    #[test]
    fn slugify_unicode() {
        assert_eq!(slugify_default("  Ünïcödé -- Tëxt__42 "), "unicode-text-42");
        assert_eq!(slugify_default("Café  & Côte: Hydration!"), "cafe-cote-hydration");
    }
}
