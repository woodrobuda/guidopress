// Copyright 2026 Roy Woods
//! SQLite connection and schema bootstrap matching Alembic head 0003.

use crate::error::AppError;
use rusqlite::Connection;
use std::path::Path;

pub const SCHEMA: &str = include_str!("../schema/sqlite.sql");

pub fn open(path: &str) -> Result<Connection, AppError> {
    if let Some(parent) = Path::new(path).parent() {
        if !parent.as_os_str().is_empty() {
            std::fs::create_dir_all(parent).map_err(|_| AppError::Internal)?;
        }
    }
    let conn = Connection::open(path)?;
    conn.execute_batch("PRAGMA foreign_keys=ON;")?;
    conn.execute_batch(SCHEMA)?;
    Ok(conn)
}

pub fn open_memory() -> Result<Connection, AppError> {
    let conn = Connection::open_in_memory()?;
    conn.execute_batch("PRAGMA foreign_keys=ON;")?;
    conn.execute_batch(SCHEMA)?;
    Ok(conn)
}

pub fn ping(conn: &Connection) -> bool {
    conn.query_row("SELECT 1", [], |_| Ok(())).is_ok()
}
