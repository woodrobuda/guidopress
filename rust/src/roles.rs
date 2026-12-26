// Copyright 2026 Roy Woods
//! Application roles. Admin is a superset of roles, not an exemption from SoD.

pub const AUTHOR: &str = "author";
pub const REVIEWER: &str = "reviewer";
pub const PUBLISHER: &str = "publisher";
pub const ADMIN: &str = "admin";

pub const VALID_ROLES: &[&str] = &[AUTHOR, REVIEWER, PUBLISHER, ADMIN];

pub fn is_valid_role(role: &str) -> bool {
    VALID_ROLES.contains(&role)
}
