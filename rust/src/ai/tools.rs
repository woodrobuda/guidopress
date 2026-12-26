// Copyright 2026 Roy Woods
//! Read-only MCP/web tools scoped to the caller's AI role.

use super::killswitch::require_enabled;
use super::redaction::redact_value;
use crate::advisory::{completeness_check, revision_diff, sod_overview};
use crate::audit;
use crate::db;
use crate::store;
use rusqlite::Connection;
use serde_json::{json, Value};
use std::collections::HashMap;

#[derive(Debug, Clone)]
pub struct Principal {
    pub id: String,
    pub role: String,
}

impl Principal {
    pub fn is_analyst(&self) -> bool {
        self.role == "analyst"
    }
}

pub fn map_app_role(roles: &[String]) -> Option<&'static str> {
    if roles
        .iter()
        .any(|r| matches!(r.as_str(), "reviewer" | "publisher" | "admin"))
    {
        Some("analyst")
    } else if roles.iter().any(|r| r == "author") {
        Some("viewer")
    } else {
        None
    }
}

pub struct ToolSpec {
    pub name: &'static str,
    pub description: &'static str,
    pub min_role: &'static str,
}

pub fn tool_specs() -> Vec<ToolSpec> {
    vec![
        ToolSpec {
            name: "list_content_items",
            description: "List content items visible to the caller.",
            min_role: "viewer",
        },
        ToolSpec {
            name: "get_content_item",
            description: "Read one content item.",
            min_role: "viewer",
        },
        ToolSpec {
            name: "get_revision",
            description: "Read one immutable revision.",
            min_role: "analyst",
        },
        ToolSpec {
            name: "workflow_state",
            description: "Workflow state and revision history titles.",
            min_role: "analyst",
        },
        ToolSpec {
            name: "review_workload",
            description: "Items awaiting review or publication and live items due for re-review.",
            min_role: "analyst",
        },
        ToolSpec {
            name: "audit_verify",
            description: "Verify the hash-chained audit log. Read-only.",
            min_role: "analyst",
        },
        ToolSpec {
            name: "revision_compare",
            description: "Summarise what changed between two immutable revisions.",
            min_role: "analyst",
        },
        ToolSpec {
            name: "completeness_check",
            description: "Check a draft against required sections and a reading-level target.",
            min_role: "analyst",
        },
        ToolSpec {
            name: "draft_wording",
            description: "Suggest draft wording for an editor. Delivered only as a draft; nothing is saved.",
            min_role: "analyst",
        },
        ToolSpec {
            name: "sod_overview",
            description: "Review-workload and separation-of-duties overview. Never approves or publishes.",
            min_role: "analyst",
        },
        ToolSpec {
            name: "search_published",
            description: "Search live patient-facing content.",
            min_role: "viewer",
        },
        ToolSpec {
            name: "propose_change",
            description: "Record a suggested change as a proposal. Nothing is applied.",
            min_role: "viewer",
        },
    ]
}

pub fn available(principal: &Principal) -> Vec<ToolSpec> {
    tool_specs()
        .into_iter()
        .filter(|t| principal.is_analyst() || t.min_role == "viewer")
        .collect()
}

fn open_ro(path: &str) -> Result<Connection, String> {
    let conn = db::open(path).map_err(|_| "database unavailable".to_string())?;
    conn.execute_batch("PRAGMA query_only=ON;")
        .map_err(|_| "database unavailable".to_string())?;
    Ok(conn)
}

pub fn call(
    db_path: &str,
    principal: &Principal,
    name: &str,
    args: &Value,
    env: Option<&HashMap<String, String>>,
) -> Result<Value, String> {
    require_enabled(env)?;
    let spec = tool_specs()
        .into_iter()
        .find(|t| t.name == name)
        .ok_or_else(|| "unknown tool".to_string())?;
    if spec.min_role == "analyst" && !principal.is_analyst() {
        return Err(format!("the 'analyst' AI role is required for '{name}'"));
    }
    let conn = open_ro(db_path)?;
    let result = dispatch(&conn, principal, name, args)?;
    Ok(redact_value(&result))
}

fn arg_i64(args: &Value, key: &str) -> Result<i64, String> {
    args.get(key)
        .and_then(|v| v.as_i64())
        .ok_or_else(|| format!("missing argument {key}"))
}

fn dispatch(conn: &Connection, principal: &Principal, name: &str, args: &Value) -> Result<Value, String> {
    match name {
        "list_content_items" => {
            let (items, total) = store::list_items(conn, None, None, 50, 0).map_err(|e| e.to_string())?;
            let visible: Vec<Value> = items
                .into_iter()
                .filter(|item| principal.is_analyst() || item.is_live)
                .map(|item| {
                    json!({
                        "id": item.id,
                        "slug": item.slug,
                        "status": if principal.is_analyst() { item.status } else { "published".into() },
                        "topic": item.topic,
                        "is_live": item.is_live,
                    })
                })
                .collect();
            Ok(json!({"items": visible, "total": total}))
        }
        "get_content_item" => {
            let id = arg_i64(args, "item_id")?;
            let item = store::load_item(conn, id).map_err(|_| "unknown content item".to_string())?;
            if !principal.is_analyst() && !item.is_live {
                return Err("unknown content item".into());
            }
            Ok(json!({
                "id": item.id,
                "slug": item.slug,
                "status": item.status,
                "topic": item.topic,
                "is_live": item.is_live,
                "current_revision": item.current_revision,
                "published_revision": item.published_revision,
            }))
        }
        "get_revision" => {
            let id = arg_i64(args, "item_id")?;
            let item = store::load_item(conn, id).map_err(|_| "unknown content item".to_string())?;
            let number = args.get("revision").and_then(|v| v.as_i64()).unwrap_or(0);
            let number = if number == 0 { item.current_revision } else { number };
            let rev = item
                .revisions
                .iter()
                .find(|r| r.revision_number == number)
                .ok_or_else(|| "unknown revision".to_string())?;
            Ok(json!({
                "id": item.id,
                "slug": item.slug,
                "revision": rev.revision_number,
                "title": rev.title,
                "body": rev.body,
                "change_note": rev.change_note,
            }))
        }
        "workflow_state" => {
            let id = arg_i64(args, "item_id")?;
            let item = store::load_item(conn, id).map_err(|_| "unknown content item".to_string())?;
            Ok(json!({
                "id": item.id,
                "slug": item.slug,
                "status": item.status,
                "is_live": item.is_live,
                "current_revision": item.current_revision,
                "approved_revision": item.approved_revision,
                "published_revision": item.published_revision,
                "revisions": item.revisions.iter().map(|r| json!({
                    "revision": r.revision_number,
                    "title": r.title,
                    "change_note": r.change_note,
                })).collect::<Vec<_>>(),
            }))
        }
        "review_workload" => {
            let mut stmt = conn
                .prepare(
                    "SELECT id, slug, status FROM content_items WHERE status IN ('in_review','approved') ORDER BY id",
                )
                .map_err(|_| "database query failed".to_string())?;
            let pending: Vec<Value> = stmt
                .query_map([], |row| {
                    Ok(json!({"id": row.get::<_, i64>(0)?, "slug": row.get::<_, String>(1)?, "status": row.get::<_, String>(2)?}))
                })
                .map_err(|_| "database query failed".to_string())?
                .filter_map(|r| r.ok())
                .collect();
            Ok(json!({"awaiting_decision": pending, "advisory": true, "never_approves": true, "never_publishes": true}))
        }
        "audit_verify" => {
            let (valid, n, bad) = audit::verify(conn).map_err(|_| "audit verify failed".to_string())?;
            Ok(json!({"valid": valid, "events_checked": n, "first_invalid_seq": bad}))
        }
        "revision_compare" => {
            let id = arg_i64(args, "item_id")?;
            let from = arg_i64(args, "from_revision")?;
            let to = arg_i64(args, "to_revision")?;
            let item = store::load_item(conn, id).map_err(|_| "unknown content item".to_string())?;
            let a = item
                .revisions
                .iter()
                .find(|r| r.revision_number == from)
                .ok_or("unknown revision")?;
            let b = item
                .revisions
                .iter()
                .find(|r| r.revision_number == to)
                .ok_or("unknown revision")?;
            Ok(revision_diff(&a.title, &a.body, &b.title, &b.body))
        }
        "completeness_check" => {
            let id = arg_i64(args, "item_id")?;
            let item = store::load_item(conn, id).map_err(|_| "unknown content item".to_string())?;
            let rev = store::current_revision(&item).map_err(|_| "current revision missing".to_string())?;
            Ok(completeness_check(&rev.title, &rev.body))
        }
        "draft_wording" => {
            let id = arg_i64(args, "item_id")?;
            let item = store::load_item(conn, id).map_err(|_| "unknown content item".to_string())?;
            let rev = store::current_revision(&item).map_err(|_| "current revision missing".to_string())?;
            let instruction = args.get("instruction").and_then(|v| v.as_str()).unwrap_or("");
            Ok(json!({
                "status": "draft",
                "delivered_to": "editor",
                "saved": false,
                "approved": false,
                "published": false,
                "title": rev.title,
                "suggested_body": rev.body,
                "instruction": instruction,
                "label": crate::staff_assist::AI_LABEL,
                "how_to_apply": "An editor reviews this draft and applies it through the normal Guidopress workflow. Nothing was changed.",
            }))
        }
        "sod_overview" => {
            let id = arg_i64(args, "item_id")?;
            let item = store::load_item(conn, id).map_err(|_| "unknown content item".to_string())?;
            Ok(sod_overview(
                &item.owner_id,
                item.submitted_by.as_deref(),
                item.approved_by.as_deref(),
                &store::revision_authors(&item),
                &principal.id,
            ))
        }
        "search_published" => {
            let query = args.get("query").and_then(|v| v.as_str()).unwrap_or("");
            let (items, _) = store::list_items(conn, None, None, 50, 0).map_err(|e| e.to_string())?;
            let hits: Vec<Value> = items
                .into_iter()
                .filter(|i| i.is_live)
                .filter(|i| {
                    query.is_empty()
                        || store::published_revision(i).is_some_and(|r| {
                            r.title.to_lowercase().contains(&query.to_lowercase())
                                || r.body.to_lowercase().contains(&query.to_lowercase())
                        })
                })
                .filter_map(|i| store::public_out(&i))
                .collect();
            Ok(json!(hits))
        }
        "propose_change" => {
            let summary = args.get("summary").and_then(|v| v.as_str()).unwrap_or("");
            Ok(json!({
                "status": "proposed_not_applied",
                "requires_human_approval": true,
                "summary": summary,
                "how_to_apply": "An author edits the draft in Guidopress; a reviewer approves and a publisher publishes it under separation of duties. Nothing was changed by the AI.",
            }))
        }
        _ => Err("unknown tool".into()),
    }
}
