// Copyright 2026 Roy Woods
//! Optional advisory AI layer. Compiled only with `--features ai`.
//! Runtime enablement also requires REPO_AI_ENABLED=1; REPO_AI_DISABLED=1 always wins.

pub mod backend;
pub mod killswitch;
pub mod mcp;
pub mod redaction;
pub mod tools;
pub mod web;
