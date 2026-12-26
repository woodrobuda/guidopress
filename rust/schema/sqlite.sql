-- Copyright 2026 Roy Woods
-- SQLite schema matching the frozen Python Alembic head (0003). Synthetic data only.
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS audit_chain_head (
  id INTEGER PRIMARY KEY,
  seq INTEGER NOT NULL,
  last_hash TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_events (
  id INTEGER PRIMARY KEY,
  seq INTEGER NOT NULL UNIQUE,
  actor_id TEXT NOT NULL,
  action TEXT NOT NULL,
  object_type TEXT NOT NULL,
  object_id TEXT NOT NULL,
  details TEXT NOT NULL,
  created_at TEXT NOT NULL,
  prev_hash TEXT NOT NULL,
  hash TEXT NOT NULL UNIQUE
);
CREATE INDEX IF NOT EXISTS ix_audit_events_action ON audit_events(action);
CREATE INDEX IF NOT EXISTS ix_audit_events_actor_id ON audit_events(actor_id);
CREATE INDEX IF NOT EXISTS ix_audit_events_seq ON audit_events(seq);

CREATE TABLE IF NOT EXISTS content_templates (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL UNIQUE,
  description TEXT NOT NULL,
  metadata_schema TEXT NOT NULL,
  is_active INTEGER NOT NULL,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS role_assignments (
  id INTEGER PRIMARY KEY,
  issuer TEXT NOT NULL,
  subject TEXT NOT NULL,
  role TEXT NOT NULL,
  created_at TEXT NOT NULL,
  UNIQUE(issuer, subject, role)
);
CREATE INDEX IF NOT EXISTS ix_role_assignments_subject ON role_assignments(subject);

CREATE TABLE IF NOT EXISTS content_items (
  id INTEGER PRIMARY KEY,
  slug TEXT NOT NULL UNIQUE,
  status TEXT NOT NULL,
  owner_id TEXT NOT NULL,
  topic TEXT NOT NULL,
  audience TEXT NOT NULL,
  template_id INTEGER,
  current_revision INTEGER NOT NULL,
  published_revision INTEGER,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  submitted_at TEXT,
  submitted_by TEXT,
  approved_by TEXT,
  approved_at TEXT,
  approved_revision INTEGER,
  published_by TEXT,
  published_at TEXT,
  is_live INTEGER NOT NULL DEFAULT 0,
  review_due_at TEXT,
  last_reviewed_at TEXT,
  last_reviewed_by TEXT,
  needs_rereview INTEGER NOT NULL DEFAULT 0,
  rereview_reason TEXT,
  FOREIGN KEY(template_id) REFERENCES content_templates(id)
);
CREATE INDEX IF NOT EXISTS ix_content_items_owner_id ON content_items(owner_id);
CREATE INDEX IF NOT EXISTS ix_content_items_status ON content_items(status);
CREATE INDEX IF NOT EXISTS ix_content_items_topic ON content_items(topic);
CREATE INDEX IF NOT EXISTS ix_content_items_updated_at ON content_items(updated_at);
CREATE INDEX IF NOT EXISTS ix_content_items_is_live ON content_items(is_live);
CREATE INDEX IF NOT EXISTS ix_content_items_review_due_at ON content_items(review_due_at);

CREATE TABLE IF NOT EXISTS content_revisions (
  id INTEGER PRIMARY KEY,
  item_id INTEGER NOT NULL,
  revision_number INTEGER NOT NULL,
  title TEXT NOT NULL,
  body TEXT NOT NULL,
  metadata_json TEXT NOT NULL,
  change_note TEXT NOT NULL,
  created_by TEXT NOT NULL,
  created_at TEXT NOT NULL,
  provenance TEXT NOT NULL DEFAULT 'human',
  ai_model TEXT,
  UNIQUE(item_id, revision_number),
  FOREIGN KEY(item_id) REFERENCES content_items(id) ON DELETE RESTRICT
);
CREATE INDEX IF NOT EXISTS ix_content_revisions_item_id ON content_revisions(item_id);

CREATE TABLE IF NOT EXISTS content_recalls (
  id INTEGER PRIMARY KEY,
  item_id INTEGER NOT NULL,
  slug TEXT NOT NULL,
  revision INTEGER NOT NULL,
  reason TEXT NOT NULL,
  recalled_by TEXT NOT NULL,
  recalled_at TEXT NOT NULL,
  FOREIGN KEY(item_id) REFERENCES content_items(id) ON DELETE RESTRICT
);
CREATE INDEX IF NOT EXISTS ix_content_recalls_item_id ON content_recalls(item_id);
CREATE INDEX IF NOT EXISTS ix_content_recalls_slug ON content_recalls(slug);
CREATE INDEX IF NOT EXISTS ix_content_recalls_recalled_at ON content_recalls(recalled_at);

INSERT OR IGNORE INTO audit_chain_head (id, seq, last_hash)
VALUES (1, 0, '0000000000000000000000000000000000000000000000000000000000000000');

CREATE TRIGGER IF NOT EXISTS content_revisions_no_update
BEFORE UPDATE ON content_revisions
BEGIN
  SELECT RAISE(ABORT, 'content_revisions records are immutable (update blocked)');
END;
CREATE TRIGGER IF NOT EXISTS content_revisions_no_delete
BEFORE DELETE ON content_revisions
BEGIN
  SELECT RAISE(ABORT, 'content_revisions records are immutable (delete blocked)');
END;
CREATE TRIGGER IF NOT EXISTS audit_events_no_update
BEFORE UPDATE ON audit_events
BEGIN
  SELECT RAISE(ABORT, 'audit_events records are immutable (update blocked)');
END;
CREATE TRIGGER IF NOT EXISTS audit_events_no_delete
BEFORE DELETE ON audit_events
BEGIN
  SELECT RAISE(ABORT, 'audit_events records are immutable (delete blocked)');
END;
CREATE TRIGGER IF NOT EXISTS content_recalls_no_update
BEFORE UPDATE ON content_recalls
BEGIN
  SELECT RAISE(ABORT, 'content_recalls records are immutable (update blocked)');
END;
CREATE TRIGGER IF NOT EXISTS content_recalls_no_delete
BEFORE DELETE ON content_recalls
BEGIN
  SELECT RAISE(ABORT, 'content_recalls records are immutable (delete blocked)');
END;
