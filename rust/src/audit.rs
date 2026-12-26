// Copyright 2026 Roy Woods
//! Tamper-evident, hash-chained audit log. Canonical JSON matches Python
//! `json.dumps(..., sort_keys=True, separators=(",", ":"), ensure_ascii=True)`.

use crate::error::AppError;
use rusqlite::{params, Connection, OptionalExtension};
use serde_json::{Map, Value};
use sha2::{Digest, Sha256};
use time::{OffsetDateTime, UtcOffset};

pub const GENESIS: &str = "0000000000000000000000000000000000000000000000000000000000000000";

pub fn iso_micros(ts: OffsetDateTime) -> String {
    let ts = ts.to_offset(UtcOffset::UTC);
    format!(
        "{:04}-{:02}-{:02}T{:02}:{:02}:{:02}.{:06}+00:00",
        ts.year(),
        u8::from(ts.month()),
        ts.day(),
        ts.hour(),
        ts.minute(),
        ts.second(),
        ts.microsecond()
    )
}

fn escape_ascii(s: &str) -> String {
    let mut out = String::from("\"");
    for ch in s.chars() {
        match ch {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\u{0008}' => out.push_str("\\b"),
            '\u{000c}' => out.push_str("\\f"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if (c as u32) < 0x20 => out.push_str(&format!("\\u{:04x}", c as u32)),
            c if c.is_ascii() => out.push(c),
            c => {
                let mut buf = [0u16; 2];
                for unit in c.encode_utf16(&mut buf) {
                    out.push_str(&format!("\\u{unit:04x}"));
                }
            }
        }
    }
    out.push('"');
    out
}

fn canonical_value(value: &Value) -> String {
    match value {
        Value::Null => "null".into(),
        Value::Bool(true) => "true".into(),
        Value::Bool(false) => "false".into(),
        Value::Number(n) => n.to_string(),
        Value::String(s) => escape_ascii(s),
        Value::Array(items) => {
            let inner = items.iter().map(canonical_value).collect::<Vec<_>>().join(",");
            format!("[{inner}]")
        }
        Value::Object(map) => canonical_object(map),
    }
}

fn canonical_object(map: &Map<String, Value>) -> String {
    let mut keys: Vec<&String> = map.keys().collect();
    keys.sort();
    let inner = keys
        .into_iter()
        .map(|k| format!("{}:{}", escape_ascii(k), canonical_value(&map[k])))
        .collect::<Vec<_>>()
        .join(",");
    format!("{{{inner}}}")
}

#[allow(clippy::too_many_arguments)]
pub fn canonical_payload(
    seq: i64,
    actor_id: &str,
    action: &str,
    object_type: &str,
    object_id: &str,
    details: &Value,
    created_at: &str,
    prev_hash: &str,
) -> String {
    let mut map = Map::new();
    map.insert("action".into(), Value::String(action.into()));
    map.insert("actor_id".into(), Value::String(actor_id.into()));
    map.insert("created_at".into(), Value::String(created_at.into()));
    map.insert("details".into(), details.clone());
    map.insert("object_id".into(), Value::String(object_id.into()));
    map.insert("object_type".into(), Value::String(object_type.into()));
    map.insert("prev_hash".into(), Value::String(prev_hash.into()));
    map.insert("seq".into(), Value::Number(seq.into()));
    canonical_object(&map)
}

#[allow(clippy::too_many_arguments)]
pub fn compute_hash(
    seq: i64,
    actor_id: &str,
    action: &str,
    object_type: &str,
    object_id: &str,
    details: &Value,
    created_at: &str,
    prev_hash: &str,
) -> String {
    let payload = canonical_payload(
        seq,
        actor_id,
        action,
        object_type,
        object_id,
        details,
        created_at,
        prev_hash,
    );
    hex::encode(Sha256::digest(payload.as_bytes()))
}

pub fn append(
    db: &Connection,
    actor_id: &str,
    action: &str,
    object_type: &str,
    object_id: &str,
    details: &Value,
    now: OffsetDateTime,
) -> Result<(), AppError> {
    let head: Option<(i64, String)> = db
        .query_row("SELECT seq, last_hash FROM audit_chain_head WHERE id = 1", [], |row| {
            Ok((row.get(0)?, row.get(1)?))
        })
        .optional()?;
    let (seq, prev) = match head {
        Some((seq, hash)) => (seq, hash),
        None => {
            db.execute(
                "INSERT INTO audit_chain_head (id, seq, last_hash) VALUES (1, 0, ?1)",
                params![GENESIS],
            )?;
            (0, GENESIS.to_string())
        }
    };
    let next = seq + 1;
    let created = iso_micros(now);
    let digest = compute_hash(next, actor_id, action, object_type, object_id, details, &created, &prev);
    db.execute(
        "INSERT INTO audit_events (seq, actor_id, action, object_type, object_id, details, created_at, prev_hash, hash)
         VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9)",
        params![
            next,
            actor_id,
            action,
            object_type,
            object_id,
            details.to_string(),
            created,
            prev,
            digest
        ],
    )?;
    db.execute(
        "UPDATE audit_chain_head SET seq = ?1, last_hash = ?2 WHERE id = 1",
        params![next, digest],
    )?;
    Ok(())
}

pub fn verify(db: &Connection) -> Result<(bool, i64, Option<i64>), AppError> {
    let mut stmt = db.prepare(
        "SELECT seq, actor_id, action, object_type, object_id, details, created_at, prev_hash, hash
         FROM audit_events ORDER BY seq",
    )?;
    let mut rows = stmt.query([])?;
    let mut prev = GENESIS.to_string();
    let mut expected_seq = 1i64;
    let mut count = 0i64;
    while let Some(row) = rows.next()? {
        count += 1;
        let seq: i64 = row.get(0)?;
        let actor_id: String = row.get(1)?;
        let action: String = row.get(2)?;
        let object_type: String = row.get(3)?;
        let object_id: String = row.get(4)?;
        let details_raw: String = row.get(5)?;
        let created_at: String = row.get(6)?;
        let prev_hash: String = row.get(7)?;
        let hash: String = row.get(8)?;
        let details: Value = serde_json::from_str(&details_raw).unwrap_or(Value::Object(Map::new()));
        let recomputed = compute_hash(
            seq,
            &actor_id,
            &action,
            &object_type,
            &object_id,
            &details,
            &created_at,
            &prev_hash,
        );
        if seq != expected_seq || prev_hash != prev || recomputed != hash {
            return Ok((false, count, Some(seq)));
        }
        prev = hash;
        expected_seq += 1;
    }
    let head: Option<(i64, String)> = db
        .query_row("SELECT seq, last_hash FROM audit_chain_head WHERE id = 1", [], |row| {
            Ok((row.get(0)?, row.get(1)?))
        })
        .optional()?;
    if let Some((seq, last)) = head {
        if seq != count || last != prev {
            return Ok((false, count, Some(count + 1)));
        }
    }
    Ok((true, count, None))
}
