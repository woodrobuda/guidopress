// Copyright 2026 Roy Woods
//! Persistence helpers for content, revisions, templates, recalls and audit listing.

use crate::audit;
use crate::error::AppError;
use crate::staff_assist::{AI_LABEL, PROVENANCE_AI};
use rusqlite::{params, Connection, OptionalExtension};
use serde_json::{json, Map, Value};
use time::OffsetDateTime;

#[derive(Debug, Clone)]
pub struct Revision {
    pub revision_number: i64,
    pub title: String,
    pub body: String,
    pub metadata_json: Value,
    pub change_note: String,
    pub created_by: String,
    pub created_at: String,
    pub provenance: String,
    pub ai_model: Option<String>,
}

#[derive(Debug, Clone)]
pub struct Item {
    pub id: i64,
    pub slug: String,
    pub status: String,
    pub owner_id: String,
    pub topic: String,
    pub audience: Vec<String>,
    pub template_id: Option<i64>,
    pub current_revision: i64,
    pub published_revision: Option<i64>,
    pub created_at: String,
    pub updated_at: String,
    pub submitted_at: Option<String>,
    pub submitted_by: Option<String>,
    pub approved_by: Option<String>,
    pub approved_at: Option<String>,
    pub approved_revision: Option<i64>,
    pub published_by: Option<String>,
    pub published_at: Option<String>,
    pub is_live: bool,
    pub review_due_at: Option<String>,
    pub last_reviewed_at: Option<String>,
    pub last_reviewed_by: Option<String>,
    pub needs_rereview: bool,
    pub rereview_reason: Option<String>,
    pub revisions: Vec<Revision>,
}

fn parse_json(raw: String) -> Value {
    serde_json::from_str(&raw).unwrap_or(Value::Null)
}

fn parse_audience(raw: String) -> Vec<String> {
    serde_json::from_str(&raw).unwrap_or_default()
}

fn load_revisions(db: &Connection, item_id: i64) -> Result<Vec<Revision>, AppError> {
    let mut stmt = db.prepare(
        "SELECT revision_number, title, body, metadata_json, change_note, created_by, created_at, provenance, ai_model
         FROM content_revisions WHERE item_id = ?1 ORDER BY revision_number",
    )?;
    let rows = stmt.query_map(params![item_id], |row| {
        Ok(Revision {
            revision_number: row.get(0)?,
            title: row.get(1)?,
            body: row.get(2)?,
            metadata_json: parse_json(row.get(3)?),
            change_note: row.get(4)?,
            created_by: row.get(5)?,
            created_at: row.get(6)?,
            provenance: row.get(7)?,
            ai_model: row.get(8)?,
        })
    })?;
    Ok(rows.filter_map(|r| r.ok()).collect())
}

fn row_to_item(row: &rusqlite::Row<'_>) -> rusqlite::Result<Item> {
    Ok(Item {
        id: row.get(0)?,
        slug: row.get(1)?,
        status: row.get(2)?,
        owner_id: row.get(3)?,
        topic: row.get(4)?,
        audience: parse_audience(row.get(5)?),
        template_id: row.get(6)?,
        current_revision: row.get(7)?,
        published_revision: row.get(8)?,
        created_at: row.get(9)?,
        updated_at: row.get(10)?,
        submitted_at: row.get(11)?,
        submitted_by: row.get(12)?,
        approved_by: row.get(13)?,
        approved_at: row.get(14)?,
        approved_revision: row.get(15)?,
        published_by: row.get(16)?,
        published_at: row.get(17)?,
        is_live: row.get::<_, i64>(18)? != 0,
        review_due_at: row.get(19)?,
        last_reviewed_at: row.get(20)?,
        last_reviewed_by: row.get(21)?,
        needs_rereview: row.get::<_, i64>(22)? != 0,
        rereview_reason: row.get(23)?,
        revisions: Vec::new(),
    })
}

const ITEM_COLS: &str =
    "id, slug, status, owner_id, topic, audience, template_id, current_revision, published_revision,
    created_at, updated_at, submitted_at, submitted_by, approved_by, approved_at, approved_revision, published_by,
    published_at, is_live, review_due_at, last_reviewed_at, last_reviewed_by, needs_rereview, rereview_reason";

pub fn load_item(db: &Connection, item_id: i64) -> Result<Item, AppError> {
    let mut item = db
        .query_row(
            &format!("SELECT {ITEM_COLS} FROM content_items WHERE id = ?1"),
            params![item_id],
            row_to_item,
        )
        .optional()?
        .ok_or_else(|| AppError::not_found("Content item not found"))?;
    item.revisions = load_revisions(db, item.id)?;
    Ok(item)
}

pub fn load_item_by_slug_live(db: &Connection, slug: &str) -> Result<Option<Item>, AppError> {
    let item = db
        .query_row(
            &format!("SELECT {ITEM_COLS} FROM content_items WHERE slug = ?1 AND is_live = 1"),
            params![slug],
            row_to_item,
        )
        .optional()?;
    if let Some(mut item) = item {
        item.revisions = load_revisions(db, item.id)?;
        Ok(Some(item))
    } else {
        Ok(None)
    }
}

pub fn slug_exists(db: &Connection, slug: &str) -> Result<bool, AppError> {
    let found: Option<i64> = db
        .query_row("SELECT id FROM content_items WHERE slug = ?1", params![slug], |r| {
            r.get(0)
        })
        .optional()?;
    Ok(found.is_some())
}

pub fn active_template(db: &Connection, id: i64) -> Result<bool, AppError> {
    let found: Option<i64> = db
        .query_row(
            "SELECT id FROM content_templates WHERE id = ?1 AND is_active = 1",
            params![id],
            |r| r.get(0),
        )
        .optional()?;
    Ok(found.is_some())
}

pub fn revision_authors(item: &Item) -> Vec<String> {
    item.revisions.iter().map(|r| r.created_by.clone()).collect()
}

pub fn current_revision(item: &Item) -> Result<&Revision, AppError> {
    item.revisions
        .iter()
        .find(|r| r.revision_number == item.current_revision)
        .ok_or(AppError::Internal)
}

pub fn published_revision(item: &Item) -> Option<&Revision> {
    item.published_revision
        .and_then(|n| item.revisions.iter().find(|r| r.revision_number == n))
}

pub fn revision_out(rev: &Revision) -> Value {
    json!({
        "revision_number": rev.revision_number,
        "title": rev.title,
        "body": rev.body,
        "metadata_json": rev.metadata_json,
        "change_note": rev.change_note,
        "created_by": rev.created_by,
        "created_at": rev.created_at,
        "provenance": rev.provenance,
        "ai_model": rev.ai_model,
        "ai_label": if rev.provenance == PROVENANCE_AI { Value::String(AI_LABEL.into()) } else { Value::Null },
    })
}

pub fn content_out(item: &Item) -> Result<Value, AppError> {
    let rev = current_revision(item)?;
    Ok(json!({
        "id": item.id,
        "slug": item.slug,
        "status": item.status,
        "owner_id": item.owner_id,
        "topic": item.topic,
        "audience": item.audience,
        "current_revision": item.current_revision,
        "approved_revision": item.approved_revision,
        "published_revision": item.published_revision,
        "approved_by": item.approved_by,
        "created_at": item.created_at,
        "updated_at": item.updated_at,
        "revision": revision_out(rev),
        "is_live": item.is_live,
        "review_due_at": item.review_due_at,
        "last_reviewed_at": item.last_reviewed_at,
        "needs_rereview": item.needs_rereview,
        "published_at": item.published_at,
        "ai_assisted": rev.provenance == PROVENANCE_AI,
    }))
}

pub fn public_out(item: &Item) -> Option<Value> {
    if !item.is_live {
        return None;
    }
    let rev = published_revision(item)?;
    Some(json!({
        "slug": item.slug,
        "title": rev.title,
        "topic": item.topic,
        "audience": item.audience,
        "revision": rev.revision_number,
        "body": rev.body,
        "metadata": rev.metadata_json,
        "published_at": item.published_at,
        "last_reviewed_at": item.last_reviewed_at,
    }))
}

pub fn touch(db: &Connection, item_id: i64, now: &str) -> Result<(), AppError> {
    db.execute(
        "UPDATE content_items SET updated_at = ?1 WHERE id = ?2",
        params![now, item_id],
    )?;
    Ok(())
}

pub fn insert_item(
    db: &Connection,
    slug: &str,
    owner_id: &str,
    topic: &str,
    audience: &[String],
    template_id: Option<i64>,
    now: &str,
) -> Result<i64, AppError> {
    db.execute(
        "INSERT INTO content_items (slug, status, owner_id, topic, audience, template_id, current_revision, created_at, updated_at, is_live, needs_rereview)
         VALUES (?1, 'draft', ?2, ?3, ?4, ?5, 1, ?6, ?6, 0, 0)",
        params![slug, owner_id, topic, serde_json::to_string(audience)?, template_id, now],
    )?;
    Ok(db.last_insert_rowid())
}

#[allow(clippy::too_many_arguments)]
pub fn insert_revision(
    db: &Connection,
    item_id: i64,
    number: i64,
    title: &str,
    body: &str,
    metadata: &Value,
    change_note: &str,
    created_by: &str,
    now: &str,
    provenance: &str,
    ai_model: Option<&str>,
) -> Result<(), AppError> {
    db.execute(
        "INSERT INTO content_revisions (item_id, revision_number, title, body, metadata_json, change_note, created_by, created_at, provenance, ai_model)
         VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10)",
        params![
            item_id,
            number,
            title,
            body,
            metadata.to_string(),
            change_note,
            created_by,
            now,
            provenance,
            ai_model
        ],
    )?;
    Ok(())
}

pub fn list_items(
    db: &Connection,
    owner_only: Option<&str>,
    status: Option<&str>,
    limit: i64,
    offset: i64,
) -> Result<(Vec<Item>, i64), AppError> {
    let mut sql = format!("SELECT {ITEM_COLS} FROM content_items WHERE 1=1");
    let mut count_sql = "SELECT COUNT(*) FROM content_items WHERE 1=1".to_string();
    if owner_only.is_some() {
        sql.push_str(" AND owner_id = ?");
        count_sql.push_str(" AND owner_id = ?");
    }
    if status.is_some() {
        sql.push_str(" AND status = ?");
        count_sql.push_str(" AND status = ?");
    }
    sql.push_str(" ORDER BY updated_at DESC, id DESC LIMIT ? OFFSET ?");

    let total: i64 = match (owner_only, status) {
        (Some(owner), Some(st)) => db.query_row(&count_sql, params![owner, st], |r| r.get(0))?,
        (Some(owner), None) => db.query_row(&count_sql, params![owner], |r| r.get(0))?,
        (None, Some(st)) => db.query_row(&count_sql, params![st], |r| r.get(0))?,
        (None, None) => db.query_row(&count_sql, [], |r| r.get(0))?,
    };

    let mut stmt = db.prepare(&sql)?;
    let mut items = Vec::new();
    let mut rows = match (owner_only, status) {
        (Some(owner), Some(st)) => stmt.query(params![owner, st, limit, offset])?,
        (Some(owner), None) => stmt.query(params![owner, limit, offset])?,
        (None, Some(st)) => stmt.query(params![st, limit, offset])?,
        (None, None) => stmt.query(params![limit, offset])?,
    };
    while let Some(row) = rows.next()? {
        let mut item = row_to_item(row)?;
        item.revisions = load_revisions(db, item.id)?;
        items.push(item);
    }
    Ok((items, total))
}

pub fn audit_page(db: &Connection, limit: i64, offset: i64) -> Result<(Vec<Value>, i64), AppError> {
    let total: i64 = db.query_row("SELECT COUNT(*) FROM audit_events", [], |r| r.get(0))?;
    let mut stmt = db.prepare(
        "SELECT seq, actor_id, action, object_type, object_id, details, created_at, prev_hash, hash
         FROM audit_events ORDER BY seq DESC LIMIT ?1 OFFSET ?2",
    )?;
    let rows = stmt.query_map(params![limit, offset], |row| {
        Ok(json!({
            "seq": row.get::<_, i64>(0)?,
            "actor_id": row.get::<_, String>(1)?,
            "action": row.get::<_, String>(2)?,
            "object_type": row.get::<_, String>(3)?,
            "object_id": row.get::<_, String>(4)?,
            "details": parse_json(row.get::<_, String>(5)?),
            "created_at": row.get::<_, String>(6)?,
            "prev_hash": row.get::<_, String>(7)?,
            "hash": row.get::<_, String>(8)?,
        }))
    })?;
    Ok((rows.filter_map(|r| r.ok()).collect(), total))
}

pub fn now_iso(now: OffsetDateTime) -> String {
    audit::iso_micros(now)
}

pub fn details(pairs: &[(&str, Value)]) -> Value {
    let mut map = Map::new();
    for (k, v) in pairs {
        map.insert((*k).to_string(), v.clone());
    }
    Value::Object(map)
}
