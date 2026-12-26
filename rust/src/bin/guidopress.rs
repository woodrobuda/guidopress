// Copyright 2026 Roy Woods
//! Guidopress HTTP API server.

use guidopress::api::{router, AppState};
use guidopress::config::Settings;
use guidopress::db;
use std::sync::Arc;

#[tokio::main]
async fn main() {
    tracing_subscriber::fmt().json().with_env_filter("info").init();
    let settings = match Settings::from_env() {
        Ok(s) => s,
        Err(err) => {
            eprintln!("{err}");
            std::process::exit(1);
        }
    };
    tracing::info!("{}", guidopress::DISCLAIMER);
    if settings.ai_enabled {
        tracing::warn!("{}", guidopress::staff_assist::status_log_line(&settings));
    } else {
        tracing::info!("{}", guidopress::staff_assist::status_log_line(&settings));
    }
    let path = settings.sqlite_path().unwrap_or_else(|| "./guidopress.db".into());
    let conn = match db::open(&path) {
        Ok(c) => c,
        Err(_) => {
            eprintln!("database unavailable");
            std::process::exit(1);
        }
    };
    let state = Arc::new(AppState::new(settings, conn));
    let app = router(state);
    let listener = tokio::net::TcpListener::bind("127.0.0.1:8000").await.expect("bind");
    axum::serve(listener, app).await.expect("serve");
}
