// Copyright 2026 Roy Woods
//! Guidopress Rust port. Research and non-clinical use only. Synthetic data only.
//! Not a medical device. The Python tree remains the frozen reference.

pub mod advisory;
pub mod api;
pub mod audit;
pub mod auth;
pub mod config;
pub mod db;
pub mod error;
pub mod parity;
pub mod roles;
pub mod sanitize;
pub mod schemas;
pub mod staff_assist;
pub mod store;
pub mod workflow;

#[cfg(feature = "ai")]
pub mod ai;

pub const DISCLAIMER: &str =
    "Research and non-clinical use only. Not a medical device. Synthetic data only. Copyright 2026 Roy Woods.";
