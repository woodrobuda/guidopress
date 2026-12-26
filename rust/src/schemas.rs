// Copyright 2026 Roy Woods
//! Strict request validation matching the frozen Python Pydantic schemas.

use crate::error::AppError;
use crate::sanitize::{clean_html, is_valid_slug, plain_text, slugify_default};
use serde::Deserialize;
use serde_json::{Map, Value};

pub const MAX_BODY: usize = 200_000;
pub const MAX_META_KEYS: usize = 32;

fn validate_metadata(value: &Value) -> Result<Value, AppError> {
    let obj = value
        .as_object()
        .ok_or_else(|| AppError::validation("metadata values must be scalars"))?;
    if obj.len() > MAX_META_KEYS {
        return Err(AppError::validation(format!(
            "metadata may contain at most {MAX_META_KEYS} keys"
        )));
    }
    let mut out = Map::new();
    for (k, val) in obj {
        let key_ok =
            (1..=64).contains(&k.len()) && k.chars().all(|c| c.is_ascii_alphanumeric() || c == '_' || c == '-');
        if !key_ok {
            return Err(AppError::validation(
                "metadata keys must be 1-64 chars of [A-Za-z0-9_-]",
            ));
        }
        match val {
            Value::String(s) => {
                if s.len() > 1000 {
                    return Err(AppError::validation("metadata string values are limited to 1000 chars"));
                }
                out.insert(k.clone(), Value::String(plain_text(s)));
            }
            Value::Number(_) | Value::Bool(_) | Value::Null => {
                out.insert(k.clone(), val.clone());
            }
            _ => return Err(AppError::validation("metadata values must be scalars")),
        }
    }
    Ok(Value::Object(out))
}

fn validate_audience(values: &[String]) -> Result<Vec<String>, AppError> {
    if values.len() > 20 {
        return Err(AppError::validation("audience is limited to 20 labels"));
    }
    let mut cleaned = Vec::new();
    for a in values {
        let s = plain_text(a);
        if !(1..=60).contains(&s.len()) {
            return Err(AppError::validation("audience labels must be 1-60 characters"));
        }
        if !cleaned.contains(&s) {
            cleaned.push(s);
        }
    }
    Ok(cleaned)
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ContentCreateIn {
    pub title: String,
    pub body: String,
    #[serde(default)]
    pub topic: String,
    #[serde(default)]
    pub audience: Vec<String>,
    #[serde(default)]
    pub metadata: Value,
    pub slug: Option<String>,
    pub template_id: Option<i64>,
    #[serde(default = "default_create_note")]
    pub change_note: String,
}

fn default_create_note() -> String {
    "Initial draft".into()
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ContentUpdateIn {
    pub title: String,
    pub body: String,
    #[serde(default)]
    pub topic: String,
    #[serde(default)]
    pub audience: Vec<String>,
    #[serde(default)]
    pub metadata: Value,
    #[serde(default = "default_update_note")]
    pub change_note: String,
}

fn default_update_note() -> String {
    "Updated draft".into()
}

#[derive(Debug, Clone)]
pub struct ContentFields {
    pub title: String,
    pub body: String,
    pub topic: String,
    pub audience: Vec<String>,
    pub metadata: Value,
    pub change_note: String,
}

fn validate_fields(
    title: &str,
    body: &str,
    topic: &str,
    audience: &[String],
    metadata: &Value,
    change_note: &str,
) -> Result<ContentFields, AppError> {
    if title.chars().count() > 240 {
        return Err(AppError::validation("title is limited to 240 characters"));
    }
    if body.len() > MAX_BODY {
        return Err(AppError::validation("body is limited to 200000 characters"));
    }
    if topic.chars().count() > 120 {
        return Err(AppError::validation("topic is limited to 120 characters"));
    }
    if change_note.chars().count() > 500 {
        return Err(AppError::validation("change_note is limited to 500 characters"));
    }
    let title = plain_text(title.trim());
    if title.is_empty() {
        return Err(AppError::validation("title must contain text"));
    }
    let body = clean_html(body.trim());
    if body.is_empty() {
        return Err(AppError::validation("body is empty after sanitisation"));
    }
    let metadata = if metadata.is_null() {
        Value::Object(Map::new())
    } else {
        validate_metadata(metadata)?
    };
    Ok(ContentFields {
        title,
        body,
        topic: plain_text(topic.trim()),
        audience: validate_audience(audience)?,
        metadata,
        change_note: plain_text(change_note.trim()),
    })
}

impl ContentCreateIn {
    pub fn validate(self) -> Result<(ContentFields, String, Option<i64>), AppError> {
        if let Some(id) = self.template_id {
            if id < 1 {
                return Err(AppError::validation("template_id must be >= 1"));
            }
        }
        if let Some(slug) = &self.slug {
            if slug.len() > 180 || !is_valid_slug(slug) {
                return Err(AppError::validation(
                    "slug must be 2-180 chars of lowercase a-z, 0-9 and single hyphens",
                ));
            }
        }
        let empty_meta = Value::Object(Map::new());
        let metadata = if self.metadata.is_null() {
            &empty_meta
        } else {
            &self.metadata
        };
        let fields = validate_fields(
            &self.title,
            &self.body,
            &self.topic,
            &self.audience,
            metadata,
            &self.change_note,
        )?;
        let slug = self.slug.unwrap_or_else(|| slugify_default(&fields.title));
        if !is_valid_slug(&slug) {
            return Err(AppError::unprocessable(
                "Could not derive a valid slug; supply one explicitly",
            ));
        }
        Ok((fields, slug, self.template_id))
    }
}

impl ContentUpdateIn {
    pub fn validate(self) -> Result<ContentFields, AppError> {
        let empty_meta = Value::Object(Map::new());
        let metadata = if self.metadata.is_null() {
            &empty_meta
        } else {
            &self.metadata
        };
        validate_fields(
            &self.title,
            &self.body,
            &self.topic,
            &self.audience,
            metadata,
            &self.change_note,
        )
    }
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ReasonIn {
    pub reason: String,
}

impl ReasonIn {
    pub fn validate(self) -> Result<String, AppError> {
        if self.reason.chars().count() > 500 || self.reason.is_empty() {
            return Err(AppError::validation("reason must contain text"));
        }
        let reason = plain_text(&self.reason);
        if reason.is_empty() {
            return Err(AppError::validation("reason must contain text"));
        }
        Ok(reason)
    }
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct TemplateCreateIn {
    pub name: String,
    #[serde(default)]
    pub description: String,
    #[serde(default)]
    pub metadata_schema: Value,
}

impl TemplateCreateIn {
    pub fn validate(self) -> Result<(String, String, Value), AppError> {
        let name = plain_text(self.name.trim());
        if name.is_empty() || name.chars().count() > 120 {
            return Err(AppError::validation("name must be 1-120 characters"));
        }
        let description = plain_text(self.description.trim());
        if description.chars().count() > 500 {
            return Err(AppError::validation("description is limited to 500 characters"));
        }
        let schema = if self.metadata_schema.is_null() {
            Value::Object(Map::new())
        } else {
            validate_metadata(&self.metadata_schema)?
        };
        Ok((name, description, schema))
    }
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct AIDraftIn {
    #[serde(default)]
    pub instruction: String,
}

impl AIDraftIn {
    pub fn validate(self) -> Result<String, AppError> {
        if self.instruction.chars().count() > 1000 {
            return Err(AppError::validation("instruction is limited to 1000 characters"));
        }
        Ok(plain_text(self.instruction.trim()))
    }
}
