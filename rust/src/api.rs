// Copyright 2026 Roy Woods
//! Guidopress HTTP API: authoring, review, approval, publication, public read, audit.

use crate::advisory;
use crate::audit;
use crate::auth::{self, Actor, JwksCache};
use crate::config::Settings;
use crate::db;
use crate::error::AppError;
use crate::roles::{ADMIN, AUTHOR, PUBLISHER, REVIEWER};
use crate::sanitize::{escape_like, is_valid_slug};
use crate::schemas::{AIDraftIn, ContentCreateIn, ContentUpdateIn, ReasonIn, TemplateCreateIn};
use crate::staff_assist::{self, FakeProvider, Provider, PROVENANCE_AI, PROVENANCE_HUMAN};
use crate::store::{self, Item};
use crate::workflow::{self, review_cycle_days};
use axum::extract::{DefaultBodyLimit, Path, Query, State};
use axum::http::{HeaderMap, HeaderValue, Request, StatusCode};
use axum::middleware::{self, Next};
use axum::response::{IntoResponse, Response};
use axum::routing::{get, post};
use axum::{Json, Router};
use rusqlite::{params, Connection};
use serde::Deserialize;
use serde_json::{json, Value};
use std::collections::{HashMap, VecDeque};
use std::sync::{Arc, Mutex};
use std::time::Instant;
use time::{Duration, OffsetDateTime};

pub struct AppState {
    pub settings: Settings,
    pub db: Mutex<Connection>,
    pub jwks: Mutex<JwksCache>,
    pub api_limiter: Mutex<RateLimiter>,
    pub public_limiter: Mutex<RateLimiter>,
    pub provider: Mutex<Option<Arc<dyn Provider>>>,
}

pub struct RateLimiter {
    limit: u32,
    hits: HashMap<String, VecDeque<Instant>>,
}

impl RateLimiter {
    pub fn new(limit: u32) -> Self {
        Self {
            limit,
            hits: HashMap::new(),
        }
    }

    pub fn allow(&mut self, key: &str) -> bool {
        let now = Instant::now();
        if self.hits.len() > 50_000 {
            self.hits.clear();
        }
        let q = self.hits.entry(key.to_string()).or_default();
        while q.front().is_some_and(|t| now.duration_since(*t).as_secs_f64() > 60.0) {
            q.pop_front();
        }
        if q.len() as u32 >= self.limit {
            return false;
        }
        q.push_back(now);
        true
    }
}

impl AppState {
    pub fn new(settings: Settings, conn: Connection) -> Self {
        let jwks = JwksCache::new(settings.oidc_jwks_url.clone(), settings.oidc_jwks_cache_seconds);
        let provider: Option<Arc<dyn Provider>> = if settings.ai_enabled && settings.ai_provider == "fake" {
            Some(Arc::new(FakeProvider::new("Plain-language draft.")))
        } else {
            None
        };
        Self {
            api_limiter: Mutex::new(RateLimiter::new(settings.rate_limit_per_minute)),
            public_limiter: Mutex::new(RateLimiter::new(settings.rate_limit_public_per_minute)),
            settings,
            db: Mutex::new(conn),
            jwks: Mutex::new(jwks),
            provider: Mutex::new(provider),
        }
    }

    pub fn set_provider(&self, provider: Option<Arc<dyn Provider>>) {
        if let Ok(mut slot) = self.provider.lock() {
            *slot = provider;
        }
    }
}

fn db_lock(state: &AppState) -> Result<std::sync::MutexGuard<'_, Connection>, AppError> {
    state.db.lock().map_err(|_| AppError::Internal)
}

fn actor_from(state: &AppState, headers: &HeaderMap) -> Result<Actor, AppError> {
    let db = db_lock(state)?;
    auth::current_actor(headers, &state.settings, &db, &state.jwks)
}

fn can_view(actor: &Actor, item: &Item) -> bool {
    if actor.has(&[REVIEWER, PUBLISHER]) {
        return true;
    }
    actor.roles.contains(AUTHOR) && item.owner_id == actor.user_id
}

fn now() -> OffsetDateTime {
    OffsetDateTime::now_utc()
}

async fn security_headers(State(state): State<Arc<AppState>>, req: Request<axum::body::Body>, next: Next) -> Response {
    let mut response = next.run(req).await;
    let headers = response.headers_mut();
    headers.remove("server");
    headers.insert(
        "content-security-policy",
        HeaderValue::from_static("default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"),
    );
    headers.insert("x-content-type-options", HeaderValue::from_static("nosniff"));
    headers.insert("x-frame-options", HeaderValue::from_static("DENY"));
    headers.insert("referrer-policy", HeaderValue::from_static("no-referrer"));
    headers.insert(
        "permissions-policy",
        HeaderValue::from_static("camera=(), microphone=(), geolocation=(), interest-cohort=()"),
    );
    headers.insert("cross-origin-opener-policy", HeaderValue::from_static("same-origin"));
    headers.insert("cross-origin-resource-policy", HeaderValue::from_static("same-origin"));
    headers.insert("cache-control", HeaderValue::from_static("no-store"));
    if !matches!(
        state.settings.app_env,
        crate::config::AppEnv::Development | crate::config::AppEnv::Test
    ) {
        headers.insert(
            "strict-transport-security",
            HeaderValue::from_static("max-age=63072000; includeSubDomains; preload"),
        );
    }
    let rid = uuid_like();
    if let Ok(value) = HeaderValue::from_str(&rid) {
        headers.insert("x-request-id", value);
    }
    response
}

fn uuid_like() -> String {
    use rand::RngCore;
    let mut bytes = [0u8; 8];
    rand::thread_rng().fill_bytes(&mut bytes);
    hex::encode(bytes)
}

async fn rate_limit(State(state): State<Arc<AppState>>, req: Request<axum::body::Body>, next: Next) -> Response {
    let path = req.uri().path().to_string();
    if path == "/health" || path == "/ready" {
        return next.run(req).await;
    }
    let allowed = if path.starts_with("/api/public") {
        state
            .public_limiter
            .lock()
            .map(|mut l| l.allow("client"))
            .unwrap_or(false)
    } else {
        state.api_limiter.lock().map(|mut l| l.allow("client")).unwrap_or(false)
    };
    if !allowed {
        return AppError::http(StatusCode::TOO_MANY_REQUESTS, "Too many requests").into_response();
    }
    next.run(req).await
}

pub fn router(state: Arc<AppState>) -> Router {
    let max_bytes = state.settings.max_request_bytes;
    Router::new()
        .route("/health", get(health))
        .route("/ready", get(ready))
        .route("/api/content", post(create_content).get(list_content))
        .route("/api/content/{item_id}", get(get_content).put(update_content))
        .route("/api/content/{item_id}/revisions", get(list_revisions))
        .route("/api/content/{item_id}/submit", post(submit))
        .route("/api/content/{item_id}/approve", post(approve))
        .route("/api/content/{item_id}/reject", post(reject))
        .route("/api/content/{item_id}/publish", post(publish))
        .route("/api/content/{item_id}/withdraw", post(withdraw))
        .route("/api/content/{item_id}/recall", post(recall))
        .route("/api/content/{item_id}/source-changed", post(source_changed))
        .route("/api/content/{item_id}/periodic-review", post(periodic_review))
        .route("/api/content/{item_id}/ai/draft", post(ai_draft))
        .route("/api/content/{item_id}/ai/summary", post(ai_summary))
        .route("/api/ai/status", get(ai_status))
        .route("/api/review-queue", get(review_queue))
        .route("/api/public/content", get(public_search))
        .route("/api/public/content/{slug}", get(public_item))
        .route("/api/public/recalls", get(public_recalls))
        .route("/api/me", get(me))
        .route("/api/templates", get(list_templates).post(create_template))
        .route("/api/audit", get(audit_events))
        .route("/api/audit/verify", get(audit_verify))
        .layer(DefaultBodyLimit::max(max_bytes))
        .layer(middleware::from_fn_with_state(state.clone(), rate_limit))
        .layer(middleware::from_fn_with_state(state.clone(), security_headers))
        .with_state(state)
}

async fn health() -> Json<Value> {
    Json(json!({"status": "ok"}))
}

async fn ready(State(state): State<Arc<AppState>>) -> Response {
    let ok = db_lock(&state).map(|db| db::ping(&db)).unwrap_or(false);
    if ok {
        Json(json!({"status": "ready"})).into_response()
    } else {
        (StatusCode::SERVICE_UNAVAILABLE, Json(json!({"status": "unavailable"}))).into_response()
    }
}

async fn create_content(
    State(state): State<Arc<AppState>>,
    headers: HeaderMap,
    Json(payload): Json<ContentCreateIn>,
) -> Result<(StatusCode, Json<Value>), AppError> {
    let actor = actor_from(&state, &headers)?;
    auth::require(&actor, &[AUTHOR])?;
    let (fields, slug, template_id) = payload.validate()?;
    let db = db_lock(&state)?;
    if store::slug_exists(&db, &slug)? {
        return Err(AppError::conflict("Slug already exists"));
    }
    if let Some(tid) = template_id {
        if !store::active_template(&db, tid)? {
            return Err(AppError::unprocessable("Active template not found"));
        }
    }
    let ts = store::now_iso(now());
    let id = store::insert_item(
        &db,
        &slug,
        &actor.user_id,
        &fields.topic,
        &fields.audience,
        template_id,
        &ts,
    )?;
    store::insert_revision(
        &db,
        id,
        1,
        &fields.title,
        &fields.body,
        &fields.metadata,
        &fields.change_note,
        &actor.user_id,
        &ts,
        PROVENANCE_HUMAN,
        None,
    )?;
    audit::append(
        &db,
        &actor.user_id,
        "content.created",
        "content",
        &id.to_string(),
        &store::details(&[("revision", json!(1))]),
        now(),
    )?;
    let item = store::load_item(&db, id)?;
    Ok((StatusCode::CREATED, Json(store::content_out(&item)?)))
}

#[derive(Deserialize)]
struct ListQuery {
    limit: Option<i64>,
    offset: Option<i64>,
    status: Option<String>,
}

fn page_bounds(limit: Option<i64>, offset: Option<i64>, default_limit: i64) -> Result<(i64, i64), AppError> {
    let limit = limit.unwrap_or(default_limit);
    let offset = offset.unwrap_or(0);
    if !(1..=100).contains(&limit) || !(0..=100_000).contains(&offset) {
        return Err(AppError::validation("limit or offset out of range"));
    }
    Ok((limit, offset))
}

async fn list_content(
    State(state): State<Arc<AppState>>,
    headers: HeaderMap,
    Query(q): Query<ListQuery>,
) -> Result<Json<Value>, AppError> {
    let actor = actor_from(&state, &headers)?;
    if !actor.has(&[AUTHOR, REVIEWER, PUBLISHER]) {
        return Err(AppError::forbidden("Insufficient role"));
    }
    if let Some(status) = &q.status {
        if !workflow::STATUSES.contains(&status.as_str()) {
            return Err(AppError::validation("unknown status"));
        }
    }
    let (limit, offset) = page_bounds(q.limit, q.offset, 50)?;
    let owner = if actor.has(&[REVIEWER, PUBLISHER]) {
        None
    } else {
        Some(actor.user_id.as_str())
    };
    let db = db_lock(&state)?;
    let (items, total) = store::list_items(&db, owner, q.status.as_deref(), limit, offset)?;
    let mut out = Vec::new();
    for item in items {
        out.push(store::content_out(&item)?);
    }
    Ok(Json(
        json!({"items": out, "total": total, "limit": limit, "offset": offset}),
    ))
}

fn parse_item_id(raw: &str) -> Result<i64, AppError> {
    let id: i64 = raw.parse().map_err(|_| AppError::validation("invalid item id"))?;
    if !(1..=i32::MAX as i64).contains(&id) {
        return Err(AppError::validation("invalid item id"));
    }
    Ok(id)
}

async fn get_content(
    State(state): State<Arc<AppState>>,
    headers: HeaderMap,
    Path(item_id): Path<String>,
) -> Result<Json<Value>, AppError> {
    let actor = actor_from(&state, &headers)?;
    let id = parse_item_id(&item_id)?;
    let db = db_lock(&state)?;
    let item = store::load_item(&db, id)?;
    if !can_view(&actor, &item) {
        return Err(AppError::not_found("Content item not found"));
    }
    Ok(Json(store::content_out(&item)?))
}

async fn list_revisions(
    State(state): State<Arc<AppState>>,
    headers: HeaderMap,
    Path(item_id): Path<String>,
) -> Result<Json<Value>, AppError> {
    let actor = actor_from(&state, &headers)?;
    let id = parse_item_id(&item_id)?;
    let db = db_lock(&state)?;
    let item = store::load_item(&db, id)?;
    if !can_view(&actor, &item) {
        return Err(AppError::not_found("Content item not found"));
    }
    Ok(Json(Value::Array(
        item.revisions.iter().map(store::revision_out).collect(),
    )))
}

async fn update_content(
    State(state): State<Arc<AppState>>,
    headers: HeaderMap,
    Path(item_id): Path<String>,
    Json(payload): Json<ContentUpdateIn>,
) -> Result<Json<Value>, AppError> {
    let actor = actor_from(&state, &headers)?;
    auth::require(&actor, &[AUTHOR])?;
    let fields = payload.validate()?;
    let id = parse_item_id(&item_id)?;
    let db = db_lock(&state)?;
    let mut item = store::load_item(&db, id)?;
    if item.owner_id != actor.user_id && !actor.is_admin() {
        if !can_view(&actor, &item) {
            return Err(AppError::not_found("Content item not found"));
        }
        return Err(AppError::forbidden("Only the owner or an admin can edit this item"));
    }
    let target = workflow::ensure_transition(&item.status, "edit")?;
    item.current_revision += 1;
    let ts = store::now_iso(now());
    db.execute(
        "UPDATE content_items SET current_revision=?1, status=?2, submitted_at=NULL, submitted_by=NULL,
         approved_by=NULL, approved_at=NULL, approved_revision=NULL, topic=?3, audience=?4, updated_at=?5 WHERE id=?6",
        params![
            item.current_revision,
            target,
            fields.topic,
            serde_json::to_string(&fields.audience)?,
            ts,
            id
        ],
    )?;
    store::insert_revision(
        &db,
        id,
        item.current_revision,
        &fields.title,
        &fields.body,
        &fields.metadata,
        &fields.change_note,
        &actor.user_id,
        &ts,
        PROVENANCE_HUMAN,
        None,
    )?;
    let live_revision = if item.is_live { item.published_revision } else { None };
    audit::append(
        &db,
        &actor.user_id,
        "content.revised",
        "content",
        &id.to_string(),
        &store::details(&[
            ("revision", json!(item.current_revision)),
            ("live_revision", json!(live_revision)),
        ]),
        now(),
    )?;
    let item = store::load_item(&db, id)?;
    Ok(Json(store::content_out(&item)?))
}

async fn submit(
    State(state): State<Arc<AppState>>,
    headers: HeaderMap,
    Path(item_id): Path<String>,
) -> Result<Json<Value>, AppError> {
    let actor = actor_from(&state, &headers)?;
    auth::require(&actor, &[AUTHOR])?;
    let id = parse_item_id(&item_id)?;
    let db = db_lock(&state)?;
    let item = store::load_item(&db, id)?;
    if item.owner_id != actor.user_id && !actor.is_admin() {
        if !can_view(&actor, &item) {
            return Err(AppError::not_found("Content item not found"));
        }
        return Err(AppError::forbidden("Not the content owner"));
    }
    let target = workflow::ensure_transition(&item.status, "submit")?;
    let ts = store::now_iso(now());
    db.execute(
        "UPDATE content_items SET status=?1, submitted_at=?2, submitted_by=?3, updated_at=?2 WHERE id=?4",
        params![target, ts, actor.user_id, id],
    )?;
    audit::append(
        &db,
        &actor.user_id,
        "content.submitted",
        "content",
        &id.to_string(),
        &store::details(&[("revision", json!(item.current_revision))]),
        now(),
    )?;
    Ok(Json(store::content_out(&store::load_item(&db, id)?)?))
}

async fn approve(
    State(state): State<Arc<AppState>>,
    headers: HeaderMap,
    Path(item_id): Path<String>,
) -> Result<Json<Value>, AppError> {
    let actor = actor_from(&state, &headers)?;
    auth::require(&actor, &[REVIEWER])?;
    let id = parse_item_id(&item_id)?;
    let db = db_lock(&state)?;
    let item = store::load_item(&db, id)?;
    let target = workflow::ensure_transition(&item.status, "approve")?;
    workflow::check_can_approve(
        &item.owner_id,
        &store::revision_authors(&item),
        item.submitted_by.as_deref(),
        &actor,
    )?;
    let ts = store::now_iso(now());
    db.execute(
        "UPDATE content_items SET status=?1, approved_by=?2, approved_at=?3, approved_revision=?4, updated_at=?3 WHERE id=?5",
        params![target, actor.user_id, ts, item.current_revision, id],
    )?;
    audit::append(
        &db,
        &actor.user_id,
        "content.approved",
        "content",
        &id.to_string(),
        &store::details(&[
            ("revision", json!(item.current_revision)),
            ("roles", json!(actor.sorted_roles())),
        ]),
        now(),
    )?;
    Ok(Json(store::content_out(&store::load_item(&db, id)?)?))
}

async fn reject(
    State(state): State<Arc<AppState>>,
    headers: HeaderMap,
    Path(item_id): Path<String>,
    Json(payload): Json<ReasonIn>,
) -> Result<Json<Value>, AppError> {
    let actor = actor_from(&state, &headers)?;
    auth::require(&actor, &[REVIEWER])?;
    let reason = payload.validate()?;
    let id = parse_item_id(&item_id)?;
    let db = db_lock(&state)?;
    let item = store::load_item(&db, id)?;
    let target = workflow::ensure_transition(&item.status, "reject")?;
    workflow::check_can_reject(
        &item.owner_id,
        &store::revision_authors(&item),
        item.submitted_by.as_deref(),
        &actor,
    )?;
    let ts = store::now_iso(now());
    db.execute(
        "UPDATE content_items SET status=?1, approved_by=NULL, approved_at=NULL, approved_revision=NULL, updated_at=?2 WHERE id=?3",
        params![target, ts, id],
    )?;
    audit::append(
        &db,
        &actor.user_id,
        "content.rejected",
        "content",
        &id.to_string(),
        &store::details(&[("revision", json!(item.current_revision)), ("reason", json!(reason))]),
        now(),
    )?;
    Ok(Json(store::content_out(&store::load_item(&db, id)?)?))
}

async fn publish(
    State(state): State<Arc<AppState>>,
    headers: HeaderMap,
    Path(item_id): Path<String>,
) -> Result<Json<Value>, AppError> {
    let actor = actor_from(&state, &headers)?;
    auth::require(&actor, &[PUBLISHER])?;
    let id = parse_item_id(&item_id)?;
    let db = db_lock(&state)?;
    let item = store::load_item(&db, id)?;
    let target = workflow::ensure_transition(&item.status, "publish")?;
    workflow::check_can_publish(
        &item.owner_id,
        &store::revision_authors(&item),
        item.approved_by.as_deref(),
        &actor,
        &state.settings,
    )?;
    if item.approved_revision != Some(item.current_revision) {
        return Err(AppError::conflict("Approved revision does not match current revision"));
    }
    let ts_now = now();
    let ts = store::now_iso(ts_now);
    let due = store::now_iso(ts_now + Duration::days(review_cycle_days(state.settings.review_cycle_months)));
    db.execute(
        "UPDATE content_items SET status=?1, published_revision=?2, published_by=?3, published_at=?4, is_live=1,
         last_reviewed_at=?5, last_reviewed_by=?6, review_due_at=?7, needs_rereview=0, rereview_reason=NULL, updated_at=?4
         WHERE id=?8",
        params![
            target,
            item.approved_revision,
            actor.user_id,
            ts,
            item.approved_at,
            item.approved_by,
            due,
            id
        ],
    )?;
    audit::append(
        &db,
        &actor.user_id,
        "content.published",
        "content",
        &id.to_string(),
        &store::details(&[
            ("revision", json!(item.approved_revision)),
            ("approved_by", json!(item.approved_by)),
            ("roles", json!(actor.sorted_roles())),
        ]),
        ts_now,
    )?;
    Ok(Json(store::content_out(&store::load_item(&db, id)?)?))
}

async fn withdraw(
    State(state): State<Arc<AppState>>,
    headers: HeaderMap,
    Path(item_id): Path<String>,
    Json(payload): Json<ReasonIn>,
) -> Result<Json<Value>, AppError> {
    let actor = actor_from(&state, &headers)?;
    auth::require(&actor, &[PUBLISHER])?;
    let reason = payload.validate()?;
    let id = parse_item_id(&item_id)?;
    let db = db_lock(&state)?;
    let item = store::load_item(&db, id)?;
    if !item.is_live {
        return Err(AppError::conflict(format!(
            "Cannot withdraw content in state '{}'",
            item.status
        )));
    }
    let ts = store::now_iso(now());
    if item.status == "published" {
        let target = workflow::ensure_transition(&item.status, "withdraw")?;
        db.execute(
            "UPDATE content_items SET status=?1, is_live=0, updated_at=?2 WHERE id=?3",
            params![target, ts, id],
        )?;
    } else {
        db.execute(
            "UPDATE content_items SET is_live=0, updated_at=?1 WHERE id=?2",
            params![ts, id],
        )?;
    }
    audit::append(
        &db,
        &actor.user_id,
        "content.withdrawn",
        "content",
        &id.to_string(),
        &store::details(&[("revision", json!(item.published_revision)), ("reason", json!(reason))]),
        now(),
    )?;
    Ok(Json(store::content_out(&store::load_item(&db, id)?)?))
}

async fn recall(
    State(state): State<Arc<AppState>>,
    headers: HeaderMap,
    Path(item_id): Path<String>,
    Json(payload): Json<ReasonIn>,
) -> Result<Json<Value>, AppError> {
    let actor = actor_from(&state, &headers)?;
    auth::require(&actor, &[REVIEWER, PUBLISHER])?;
    let reason = payload.validate()?;
    let id = parse_item_id(&item_id)?;
    let db = db_lock(&state)?;
    let item = store::load_item(&db, id)?;
    let Some(published) = item.published_revision else {
        return Err(AppError::conflict("Only published content can be recalled"));
    };
    let ts = store::now_iso(now());
    if item.status == "published" {
        db.execute(
            "UPDATE content_items SET status='withdrawn', is_live=0, updated_at=?1 WHERE id=?2",
            params![ts, id],
        )?;
    } else {
        db.execute(
            "UPDATE content_items SET is_live=0, updated_at=?1 WHERE id=?2",
            params![ts, id],
        )?;
    }
    db.execute(
        "INSERT INTO content_recalls (item_id, slug, revision, reason, recalled_by, recalled_at) VALUES (?1,?2,?3,?4,?5,?6)",
        params![id, item.slug, published, reason, actor.user_id, ts],
    )?;
    audit::append(
        &db,
        &actor.user_id,
        "content.recalled",
        "content",
        &id.to_string(),
        &store::details(&[
            ("revision", json!(published)),
            ("reason", json!(reason)),
            ("roles", json!(actor.sorted_roles())),
        ]),
        now(),
    )?;
    Ok(Json(store::content_out(&store::load_item(&db, id)?)?))
}

async fn source_changed(
    State(state): State<Arc<AppState>>,
    headers: HeaderMap,
    Path(item_id): Path<String>,
    Json(payload): Json<ReasonIn>,
) -> Result<Json<Value>, AppError> {
    let actor = actor_from(&state, &headers)?;
    auth::require(&actor, &[AUTHOR, REVIEWER, PUBLISHER])?;
    let reason = payload.validate()?;
    let id = parse_item_id(&item_id)?;
    let db = db_lock(&state)?;
    let item = store::load_item(&db, id)?;
    if !can_view(&actor, &item) {
        return Err(AppError::not_found("Content item not found"));
    }
    let ts = store::now_iso(now());
    db.execute(
        "UPDATE content_items SET needs_rereview=1, rereview_reason=?1, updated_at=?2 WHERE id=?3",
        params![reason, ts, id],
    )?;
    audit::append(
        &db,
        &actor.user_id,
        "content.source_changed",
        "content",
        &id.to_string(),
        &store::details(&[("revision", json!(item.published_revision)), ("reason", json!(reason))]),
        now(),
    )?;
    Ok(Json(store::content_out(&store::load_item(&db, id)?)?))
}

async fn periodic_review(
    State(state): State<Arc<AppState>>,
    headers: HeaderMap,
    Path(item_id): Path<String>,
) -> Result<Json<Value>, AppError> {
    let actor = actor_from(&state, &headers)?;
    auth::require(&actor, &[REVIEWER])?;
    let id = parse_item_id(&item_id)?;
    let db = db_lock(&state)?;
    let item = store::load_item(&db, id)?;
    if !item.is_live {
        return Err(AppError::conflict("Only live content can be re-reviewed"));
    }
    workflow::check_can_reject(
        &item.owner_id,
        &store::revision_authors(&item),
        item.submitted_by.as_deref(),
        &actor,
    )?;
    let ts_now = now();
    let ts = store::now_iso(ts_now);
    let due = store::now_iso(ts_now + Duration::days(review_cycle_days(state.settings.review_cycle_months)));
    db.execute(
        "UPDATE content_items SET last_reviewed_at=?1, last_reviewed_by=?2, review_due_at=?3, needs_rereview=0, rereview_reason=NULL, updated_at=?1 WHERE id=?4",
        params![ts, actor.user_id, due, id],
    )?;
    audit::append(
        &db,
        &actor.user_id,
        "content.periodic_review",
        "content",
        &id.to_string(),
        &store::details(&[
            ("revision", json!(item.published_revision)),
            ("roles", json!(actor.sorted_roles())),
        ]),
        ts_now,
    )?;
    Ok(Json(store::content_out(&store::load_item(&db, id)?)?))
}

fn staff_ai_allowed(settings: &Settings) -> bool {
    if !settings.ai_enabled {
        return false;
    }
    #[cfg(feature = "ai")]
    {
        crate::ai::killswitch::ai_enabled(None)
    }
    #[cfg(not(feature = "ai"))]
    {
        false
    }
}

async fn ai_status(State(state): State<Arc<AppState>>, headers: HeaderMap) -> Result<Json<Value>, AppError> {
    let actor = actor_from(&state, &headers)?;
    if !actor.has(&[AUTHOR, REVIEWER, PUBLISHER]) {
        return Err(AppError::forbidden("Insufficient role"));
    }
    let mut status = staff_assist::status(&state.settings);
    if !staff_ai_allowed(&state.settings) {
        status = staff_assist::status(&Settings {
            ai_enabled: false,
            ..state.settings.clone()
        });
    }
    Ok(Json(status))
}

fn current_provider(state: &AppState) -> Result<Arc<dyn Provider>, AppError> {
    if !staff_ai_allowed(&state.settings) {
        return Err(AppError::forbidden("AI features are disabled for this deployment"));
    }
    state
        .provider
        .lock()
        .map_err(|_| AppError::Internal)?
        .clone()
        .ok_or_else(|| AppError::http(StatusCode::BAD_GATEWAY, "AI model endpoint unavailable"))
}

async fn ai_draft(
    State(state): State<Arc<AppState>>,
    headers: HeaderMap,
    Path(item_id): Path<String>,
    Json(payload): Json<AIDraftIn>,
) -> Result<Json<Value>, AppError> {
    let actor = actor_from(&state, &headers)?;
    auth::require(&actor, &[AUTHOR])?;
    let instruction = payload.validate()?;
    let provider = current_provider(&state)?;
    let id = parse_item_id(&item_id)?;
    let db = db_lock(&state)?;
    let item = store::load_item(&db, id)?;
    if item.owner_id != actor.user_id && !actor.is_admin() {
        if !can_view(&actor, &item) {
            return Err(AppError::not_found("Content item not found"));
        }
        return Err(AppError::forbidden("Only the owner or an admin can edit this item"));
    }
    workflow::ensure_transition(&item.status, "edit")?;
    let rev = store::current_revision(&item)?;
    let prompt = staff_assist::build_prompt("draft", &instruction, &rev.title, &rev.body);
    let text_out = crate::sanitize::clean_html(
        &provider
            .complete(staff_assist::SYSTEM_PROMPT, &prompt)
            .map_err(|_| AppError::http(StatusCode::BAD_GATEWAY, "AI model endpoint unavailable"))?,
    );
    if text_out.is_empty() {
        return Err(AppError::http(
            StatusCode::BAD_GATEWAY,
            "AI model returned no usable text",
        ));
    }
    let target = workflow::ensure_transition(&item.status, "edit")?;
    let next = item.current_revision + 1;
    let ts = store::now_iso(now());
    db.execute(
        "UPDATE content_items SET current_revision=?1, status=?2, submitted_at=NULL, submitted_by=NULL,
         approved_by=NULL, approved_at=NULL, approved_revision=NULL, updated_at=?3 WHERE id=?4",
        params![next, target, ts, id],
    )?;
    let note = format!("{} (requested by {})", staff_assist::AI_LABEL, actor.user_id);
    let model = format!("{}:{}", provider.name(), state.settings.ai_model);
    store::insert_revision(
        &db,
        id,
        next,
        &rev.title,
        &text_out.chars().take(crate::schemas::MAX_BODY).collect::<String>(),
        &rev.metadata_json,
        &note.chars().take(500).collect::<String>(),
        &actor.user_id,
        &ts,
        PROVENANCE_AI,
        Some(&model.chars().take(200).collect::<String>()),
    )?;
    audit::append(
        &db,
        &actor.user_id,
        "content.ai_draft_created",
        "content",
        &id.to_string(),
        &store::details(&[
            ("revision", json!(next)),
            ("base_revision", json!(item.current_revision)),
            ("provider", json!(provider.name())),
            ("model", json!(state.settings.ai_model)),
            ("endpoint_is_local", json!(state.settings.ai_endpoint_is_local())),
        ]),
        now(),
    )?;
    Ok(Json(store::content_out(&store::load_item(&db, id)?)?))
}

async fn ai_summary(
    State(state): State<Arc<AppState>>,
    headers: HeaderMap,
    Path(item_id): Path<String>,
) -> Result<Json<Value>, AppError> {
    let actor = actor_from(&state, &headers)?;
    let provider = current_provider(&state)?;
    let id = parse_item_id(&item_id)?;
    let db = db_lock(&state)?;
    let item = store::load_item(&db, id)?;
    if !can_view(&actor, &item) {
        return Err(AppError::not_found("Content item not found"));
    }
    let rev = store::current_revision(&item)?;
    let prompt = staff_assist::build_prompt("summarize", "", &rev.title, &rev.body);
    let summary = crate::sanitize::plain_text(
        &provider
            .complete(staff_assist::SYSTEM_PROMPT, &prompt)
            .map_err(|_| AppError::http(StatusCode::BAD_GATEWAY, "AI model endpoint unavailable"))?,
    );
    audit::append(
        &db,
        &actor.user_id,
        "content.ai_summary_generated",
        "content",
        &id.to_string(),
        &store::details(&[
            ("revision", json!(item.current_revision)),
            ("provider", json!(provider.name())),
            ("model", json!(state.settings.ai_model)),
            ("endpoint_is_local", json!(state.settings.ai_endpoint_is_local())),
        ]),
        now(),
    )?;
    Ok(Json(json!({
        "text": summary,
        "label": staff_assist::AI_LABEL,
        "ai_generated": true,
        "status": "draft",
        "provider": provider.name(),
        "model": state.settings.ai_model,
    })))
}

async fn review_queue(State(state): State<Arc<AppState>>, headers: HeaderMap) -> Result<Json<Value>, AppError> {
    let actor = actor_from(&state, &headers)?;
    auth::require(&actor, &[REVIEWER])?;
    let db = db_lock(&state)?;
    let now = store::now_iso(now());
    let mut stmt = db.prepare(
        "SELECT id, slug, published_revision, review_due_at, needs_rereview, rereview_reason
         FROM content_items WHERE is_live=1 AND (needs_rereview=1 OR (review_due_at IS NOT NULL AND review_due_at <= ?1))
         ORDER BY review_due_at, id",
    )?;
    let rows = stmt.query_map(params![now], |row| {
        let due: Option<String> = row.get(3)?;
        Ok(json!({
            "id": row.get::<_, i64>(0)?,
            "slug": row.get::<_, String>(1)?,
            "published_revision": row.get::<_, Option<i64>>(2)?,
            "review_due_at": due,
            "needs_rereview": row.get::<_, i64>(4)? != 0,
            "rereview_reason": row.get::<_, Option<String>>(5)?,
            "overdue": due.as_ref().is_some_and(|d| d <= &now),
        }))
    })?;
    Ok(Json(Value::Array(rows.filter_map(|r| r.ok()).collect())))
}

#[derive(Deserialize)]
struct PublicQuery {
    q: Option<String>,
    topic: Option<String>,
    limit: Option<i64>,
    offset: Option<i64>,
}

async fn public_search(
    State(state): State<Arc<AppState>>,
    Query(q): Query<PublicQuery>,
) -> Result<Json<Value>, AppError> {
    if q.q.as_ref().is_some_and(|s| s.len() > 100) || q.topic.as_ref().is_some_and(|s| s.len() > 120) {
        return Err(AppError::validation("query too long"));
    }
    let (limit, offset) = page_bounds(q.limit, q.offset, 20)?;
    let db = db_lock(&state)?;
    let mut sql = String::from(
        "SELECT i.id FROM content_items i
         JOIN content_revisions r ON r.item_id = i.id AND r.revision_number = i.published_revision
         WHERE i.is_live = 1",
    );
    if q.topic.as_ref().is_some_and(|t| !t.is_empty()) {
        sql.push_str(" AND i.topic = ?");
    }
    let pattern = q.q.as_ref().map(|s| s.trim().to_string()).filter(|s| !s.is_empty());
    if pattern.is_some() {
        sql.push_str(" AND (r.title LIKE ? ESCAPE '\\' OR r.body LIKE ? ESCAPE '\\')");
    }
    sql.push_str(" ORDER BY i.published_at DESC, i.id DESC");
    let like = pattern.as_ref().map(|s| format!("%{}%", escape_like(s)));
    let mut ids = Vec::new();
    {
        let mut stmt = db.prepare(&sql)?;
        let mut rows = match (&q.topic, &like) {
            (Some(topic), Some(like)) if !topic.is_empty() => stmt.query(params![topic, like, like])?,
            (Some(topic), None) if !topic.is_empty() => stmt.query(params![topic])?,
            (_, Some(like)) => stmt.query(params![like, like])?,
            _ => stmt.query([])?,
        };
        while let Some(row) = rows.next()? {
            ids.push(row.get::<_, i64>(0)?);
        }
    }
    let total = ids.len() as i64;
    let page: Vec<i64> = ids.into_iter().skip(offset as usize).take(limit as usize).collect();
    let mut items = Vec::new();
    for id in page {
        let item = store::load_item(&db, id)?;
        if let Some(public) = store::public_out(&item) {
            items.push(public);
        }
    }
    Ok(Json(
        json!({"items": items, "total": total, "limit": limit, "offset": offset}),
    ))
}

async fn public_item(State(state): State<Arc<AppState>>, Path(slug): Path<String>) -> Result<Json<Value>, AppError> {
    if !is_valid_slug(&slug) {
        return Err(AppError::validation("invalid slug"));
    }
    let db = db_lock(&state)?;
    let item = store::load_item_by_slug_live(&db, &slug)?;
    match item.as_ref().and_then(store::public_out) {
        Some(body) => Ok(Json(body)),
        None => Err(AppError::not_found("Published content not found")),
    }
}

#[derive(Deserialize)]
struct RecallQuery {
    since: Option<String>,
    limit: Option<i64>,
}

async fn public_recalls(
    State(state): State<Arc<AppState>>,
    Query(q): Query<RecallQuery>,
) -> Result<Json<Value>, AppError> {
    let limit = q.limit.unwrap_or(100);
    if !(1..=100).contains(&limit) {
        return Err(AppError::validation("limit out of range"));
    }
    if let Some(since) = &q.since {
        if !since.contains('+') && !since.ends_with('Z') && !since.contains('-') {
            return Err(AppError::unprocessable("since must include a timezone"));
        }
        if !(since.contains('+') || since.ends_with('Z') || since.rfind('-').is_some_and(|i| i > 10)) {
            return Err(AppError::unprocessable("since must include a timezone"));
        }
    }
    let db = db_lock(&state)?;
    let mut stmt = if q.since.is_some() {
        db.prepare(
            "SELECT slug, revision, reason, recalled_at FROM content_recalls WHERE recalled_at > ?1 ORDER BY recalled_at, id LIMIT ?2",
        )?
    } else {
        db.prepare("SELECT slug, revision, reason, recalled_at FROM content_recalls ORDER BY recalled_at, id LIMIT ?1")?
    };
    let rows = if let Some(since) = q.since {
        stmt.query_map(params![since, limit], |row| {
            Ok(json!({
                "slug": row.get::<_, String>(0)?,
                "revision": row.get::<_, i64>(1)?,
                "reason": row.get::<_, String>(2)?,
                "recalled_at": row.get::<_, String>(3)?,
            }))
        })?
        .filter_map(|r| r.ok())
        .collect::<Vec<_>>()
    } else {
        stmt.query_map(params![limit], |row| {
            Ok(json!({
                "slug": row.get::<_, String>(0)?,
                "revision": row.get::<_, i64>(1)?,
                "reason": row.get::<_, String>(2)?,
                "recalled_at": row.get::<_, String>(3)?,
            }))
        })?
        .filter_map(|r| r.ok())
        .collect::<Vec<_>>()
    };
    Ok(Json(Value::Array(rows)))
}

async fn me(State(state): State<Arc<AppState>>, headers: HeaderMap) -> Result<Json<Value>, AppError> {
    let actor = actor_from(&state, &headers)?;
    Ok(Json(json!({"user_id": actor.user_id, "roles": actor.sorted_roles()})))
}

async fn list_templates(State(state): State<Arc<AppState>>, headers: HeaderMap) -> Result<Json<Value>, AppError> {
    let actor = actor_from(&state, &headers)?;
    if actor.roles.is_empty() {
        return Err(AppError::forbidden("Insufficient role"));
    }
    let db = db_lock(&state)?;
    let mut stmt = db.prepare(
        "SELECT id, name, description, metadata_schema, is_active FROM content_templates WHERE is_active=1 ORDER BY name LIMIT 500",
    )?;
    let rows = stmt.query_map([], |row| {
        Ok(json!({
            "id": row.get::<_, i64>(0)?,
            "name": row.get::<_, String>(1)?,
            "description": row.get::<_, String>(2)?,
            "metadata_schema": serde_json::from_str::<Value>(&row.get::<_, String>(3)?).unwrap_or(json!({})),
            "is_active": row.get::<_, i64>(4)? != 0,
        }))
    })?;
    Ok(Json(Value::Array(rows.filter_map(|r| r.ok()).collect())))
}

async fn create_template(
    State(state): State<Arc<AppState>>,
    headers: HeaderMap,
    Json(payload): Json<TemplateCreateIn>,
) -> Result<(StatusCode, Json<Value>), AppError> {
    let actor = actor_from(&state, &headers)?;
    auth::require(&actor, &[ADMIN])?;
    let (name, description, schema) = payload.validate()?;
    let db = db_lock(&state)?;
    let exists: Option<i64> = db
        .query_row("SELECT id FROM content_templates WHERE name=?1", params![name], |r| {
            r.get(0)
        })
        .optional()
        .map_err(AppError::from)?;
    if exists.is_some() {
        return Err(AppError::conflict("Template already exists"));
    }
    let ts = store::now_iso(now());
    db.execute(
        "INSERT INTO content_templates (name, description, metadata_schema, is_active, created_at) VALUES (?1,?2,?3,1,?4)",
        params![name, description, schema.to_string(), ts],
    )?;
    let id = db.last_insert_rowid();
    audit::append(
        &db,
        &actor.user_id,
        "template.created",
        "template",
        &id.to_string(),
        &json!({}),
        now(),
    )?;
    Ok((
        StatusCode::CREATED,
        Json(json!({
            "id": id,
            "name": name,
            "description": description,
            "metadata_schema": schema,
            "is_active": true
        })),
    ))
}

#[derive(Deserialize)]
struct AuditQuery {
    limit: Option<i64>,
    offset: Option<i64>,
}

async fn audit_events(
    State(state): State<Arc<AppState>>,
    headers: HeaderMap,
    Query(q): Query<AuditQuery>,
) -> Result<Json<Value>, AppError> {
    let actor = actor_from(&state, &headers)?;
    auth::require(&actor, &[ADMIN])?;
    let (limit, offset) = page_bounds(q.limit, q.offset, 100)?;
    let db = db_lock(&state)?;
    let (items, total) = store::audit_page(&db, limit, offset)?;
    Ok(Json(
        json!({"items": items, "total": total, "limit": limit, "offset": offset}),
    ))
}

async fn audit_verify(State(state): State<Arc<AppState>>, headers: HeaderMap) -> Result<Json<Value>, AppError> {
    let actor = actor_from(&state, &headers)?;
    auth::require(&actor, &[ADMIN])?;
    let db = db_lock(&state)?;
    let (valid, n, bad) = audit::verify(&db)?;
    Ok(Json(
        json!({"valid": valid, "events_checked": n, "first_invalid_seq": bad}),
    ))
}

// Keep advisory helpers reachable from the library even when the HTTP API does not expose them.
#[allow(dead_code)]
fn _advisory_link() {
    let _ = advisory::REQUIRED_SECTIONS;
}

use rusqlite::OptionalExtension;
