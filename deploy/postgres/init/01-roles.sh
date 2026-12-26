#!/bin/sh
# Creates least-privilege roles on first database initialisation.
#   guidopress_migrator: owns the schema, used only by the one-shot `migrate` job.
#   guidopress_app:      runtime role; DML only, no DDL, append-only on immutable tables
#                    (grants applied by migration 0001).
set -eu
MIGRATOR_PW="$(cat /run/secrets/migrator_db_password)"
APP_PW="$(cat /run/secrets/app_db_password)"
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
  -v migrator_pw="$MIGRATOR_PW" -v app_pw="$APP_PW" <<'SQL'
CREATE ROLE guidopress_migrator LOGIN PASSWORD :'migrator_pw';
CREATE ROLE guidopress_app LOGIN PASSWORD :'app_pw' NOSUPERUSER NOCREATEDB NOCREATEROLE;
REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT USAGE, CREATE ON SCHEMA public TO guidopress_migrator;
GRANT USAGE ON SCHEMA public TO guidopress_app;
SELECT format('REVOKE ALL ON DATABASE %I FROM PUBLIC', current_database()) \gexec
SELECT format('GRANT CONNECT ON DATABASE %I TO guidopress_migrator, guidopress_app', current_database()) \gexec
SQL
