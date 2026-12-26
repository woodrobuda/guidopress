#!/bin/sh
# Generates random local secrets for docker compose. Never commit ./secrets.
set -eu
umask 077
mkdir -p secrets
gen() { python3 -c 'import secrets; print(secrets.token_urlsafe(32), end="")'; }
[ -f secrets/postgres_password ] || gen > secrets/postgres_password
[ -f secrets/migrator_db_password ] || gen > secrets/migrator_db_password
[ -f secrets/app_db_password ] || gen > secrets/app_db_password
printf 'postgresql+psycopg://guidopress_migrator:%s@db:5432/guidopress' "$(cat secrets/migrator_db_password)" > secrets/migrator_database_url
printf 'postgresql+psycopg://guidopress_app:%s@db:5432/guidopress' "$(cat secrets/app_db_password)" > secrets/app_database_url
echo "Secrets written to ./secrets (mode 600)."
