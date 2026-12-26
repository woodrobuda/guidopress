// Copyright 2026 Roy Woods
//! Read-only AI access CLI. Kill switch is checked before any database or model is touched.

use clap::{Parser, Subcommand};
use guidopress::ai::killswitch::{ai_enabled, DISABLED_MESSAGE, EXIT_DISABLED};
use guidopress::ai::mcp::run_stdio;
use guidopress::ai::tools::{available, Principal};
use guidopress::ai::web::router;
use std::collections::HashMap;
use std::net::SocketAddr;

#[derive(Parser)]
#[command(about = "Read-only, advisory AI access (MCP server + web chat)")]
struct Args {
    #[command(subcommand)]
    command: Command,
}

#[derive(Subcommand)]
enum Command {
    Mcp,
    Web {
        #[arg(long, default_value = "127.0.0.1")]
        host: String,
        #[arg(long, default_value_t = 8765)]
        port: u16,
    },
    Tools,
}

fn env_map() -> HashMap<String, String> {
    std::env::vars().collect()
}

fn db_path() -> String {
    std::env::var("GUIDOPRESS_AI_DATABASE_URL")
        .ok()
        .and_then(|u| u.strip_prefix("sqlite:///").map(|s| s.to_string()))
        .or_else(|| {
            std::env::var("DATABASE_URL")
                .ok()
                .and_then(|u| u.strip_prefix("sqlite:///").map(|s| s.to_string()))
        })
        .unwrap_or_else(|| "./guidopress.db".into())
}

fn principal() -> Principal {
    Principal {
        id: std::env::var("REPO_AI_MCP_PRINCIPAL").unwrap_or_else(|_| "local".into()),
        role: std::env::var("REPO_AI_MCP_ROLE").unwrap_or_else(|_| "viewer".into()),
    }
}

#[tokio::main]
async fn main() {
    let args = Args::parse();
    let env = env_map();
    if !ai_enabled(Some(&env)) {
        eprintln!("guidopress-ai: {DISABLED_MESSAGE}");
        std::process::exit(EXIT_DISABLED);
    }
    match args.command {
        Command::Tools => {
            let p = Principal {
                id: "cli".into(),
                role: "analyst".into(),
            };
            for tool in available(&p) {
                println!(
                    "{}",
                    serde_json::json!({"name": tool.name, "min_role": tool.min_role, "description": tool.description})
                );
            }
        }
        Command::Mcp => {
            if let Err(err) = run_stdio(&db_path(), principal(), &env) {
                eprintln!("{err}");
                std::process::exit(1);
            }
        }
        Command::Web { host, port } => {
            if host != "127.0.0.1" && host != "localhost" && host != "::1" {
                eprintln!("refusing non-loopback bind");
                std::process::exit(2);
            }
            let app = match router(db_path(), env, principal()) {
                Ok(app) => app,
                Err(err) => {
                    eprintln!("{err}");
                    std::process::exit(EXIT_DISABLED);
                }
            };
            let addr: SocketAddr = format!("{host}:{port}").parse().expect("addr");
            let listener = tokio::net::TcpListener::bind(addr).await.expect("bind");
            axum::serve(listener, app).await.expect("serve");
        }
    }
}
