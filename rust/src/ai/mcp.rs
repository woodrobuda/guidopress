// Copyright 2026 Roy Woods
//! Minimal MCP JSON-RPC server (stdio) over the read-only tool layer.

use super::killswitch::require_enabled;
use super::tools::{available, call, tool_specs, Principal};
use serde_json::{json, Value};
use std::collections::HashMap;
use std::io::{BufRead, Write};

pub fn run_stdio(db_path: &str, principal: Principal, env: &HashMap<String, String>) -> Result<(), String> {
    require_enabled(Some(env))?;
    let stdin = std::io::stdin();
    let mut stdout = std::io::stdout();
    for line in stdin.lock().lines() {
        let line = line.map_err(|e| e.to_string())?;
        if line.trim().is_empty() {
            continue;
        }
        let req: Value = serde_json::from_str(&line).map_err(|e| e.to_string())?;
        let id = req.get("id").cloned().unwrap_or(Value::Null);
        let method = req.get("method").and_then(|v| v.as_str()).unwrap_or("");
        let result = match method {
            "initialize" => json!({
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "guidopress", "version": "1.0.0"}
            }),
            "tools/list" => {
                let tools: Vec<Value> = available(&principal)
                    .into_iter()
                    .map(|t| {
                        json!({
                            "name": t.name,
                            "description": t.description,
                            "inputSchema": {"type": "object", "additionalProperties": true},
                            "annotations": {"readOnlyHint": true}
                        })
                    })
                    .collect();
                json!({"tools": tools})
            }
            "tools/call" => {
                let name = req.pointer("/params/name").and_then(|v| v.as_str()).unwrap_or("");
                let args = req.pointer("/params/arguments").cloned().unwrap_or(json!({}));
                match call(db_path, &principal, name, &args, Some(env)) {
                    Ok(value) => json!({"content": [{"type": "text", "text": value.to_string()}], "isError": false}),
                    Err(err) => json!({"content": [{"type": "text", "text": err}], "isError": true}),
                }
            }
            "notifications/initialized" => continue,
            _ => {
                let resp =
                    json!({"jsonrpc": "2.0", "id": id, "error": {"code": -32601, "message": "method not found"}});
                writeln!(stdout, "{resp}").map_err(|e| e.to_string())?;
                continue;
            }
        };
        let resp = json!({"jsonrpc": "2.0", "id": id, "result": result});
        writeln!(stdout, "{resp}").map_err(|e| e.to_string())?;
        stdout.flush().map_err(|e| e.to_string())?;
    }
    let _ = tool_specs();
    Ok(())
}
