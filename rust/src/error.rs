// Copyright 2026 Roy Woods
//! HTTP-facing errors. Messages never echo request bodies.

use axum::http::{header, HeaderValue, StatusCode};
use axum::response::{IntoResponse, Response};
use axum::Json;
use serde_json::json;

#[derive(Debug, thiserror::Error)]
pub enum AppError {
    #[error("{detail}")]
    Http {
        status: StatusCode,
        detail: String,
        www_authenticate: bool,
    },
    #[error("validation failed")]
    Validation(Vec<ValidationIssue>),
    #[error("internal error")]
    Internal,
}

#[derive(Debug, Clone, serde::Serialize)]
pub struct ValidationIssue {
    pub loc: Vec<String>,
    pub msg: String,
    #[serde(rename = "type")]
    pub kind: String,
}

impl AppError {
    pub fn http(status: StatusCode, detail: impl Into<String>) -> Self {
        Self::Http {
            status,
            detail: detail.into(),
            www_authenticate: false,
        }
    }

    pub fn unauthorized() -> Self {
        Self::Http {
            status: StatusCode::UNAUTHORIZED,
            detail: "Invalid or missing credentials".into(),
            www_authenticate: true,
        }
    }

    pub fn forbidden(detail: impl Into<String>) -> Self {
        Self::http(StatusCode::FORBIDDEN, detail)
    }

    pub fn not_found(detail: impl Into<String>) -> Self {
        Self::http(StatusCode::NOT_FOUND, detail)
    }

    pub fn conflict(detail: impl Into<String>) -> Self {
        Self::http(StatusCode::CONFLICT, detail)
    }

    pub fn unprocessable(detail: impl Into<String>) -> Self {
        Self::http(StatusCode::UNPROCESSABLE_ENTITY, detail)
    }

    pub fn validation(msg: impl Into<String>) -> Self {
        Self::Validation(vec![ValidationIssue {
            loc: vec!["body".into()],
            msg: msg.into(),
            kind: "value_error".into(),
        }])
    }
}

impl IntoResponse for AppError {
    fn into_response(self) -> Response {
        match self {
            Self::Http {
                status,
                detail,
                www_authenticate,
            } => {
                let mut response = (status, Json(json!({ "detail": detail }))).into_response();
                if www_authenticate {
                    response
                        .headers_mut()
                        .insert(header::WWW_AUTHENTICATE, HeaderValue::from_static("Bearer"));
                }
                response
            }
            Self::Validation(errors) => {
                (StatusCode::UNPROCESSABLE_ENTITY, Json(json!({ "detail": errors }))).into_response()
            }
            Self::Internal => (
                StatusCode::INTERNAL_SERVER_ERROR,
                Json(json!({ "detail": "Internal server error" })),
            )
                .into_response(),
        }
    }
}

impl From<rusqlite::Error> for AppError {
    fn from(err: rusqlite::Error) -> Self {
        tracing::error!(exc_type = "rusqlite", "db_error");
        let _ = err;
        Self::Internal
    }
}

impl From<serde_json::Error> for AppError {
    fn from(_: serde_json::Error) -> Self {
        Self::Internal
    }
}
