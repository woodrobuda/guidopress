# Deployment

## Container image
```bash
docker build -t guidopress:1.0.0 .
```
The image defaults to `APP_ENV=production` and runs `uvicorn --factory guidopress.main:create_app` as UID 10001.
Run with a read-only root filesystem (`--read-only --tmpfs /tmp`), `--cap-drop ALL`,
`--security-opt no-new-privileges`.

## Configuration
Environment variables (or files in `/run/secrets/<lowercase_name>`, e.g. `/run/secrets/database_url`):

| Variable | Default | Notes |
|---|---|---|
| `APP_ENV` | `production` | `development`, `test`, `staging`, `production` |
| `DATABASE_URL` | sqlite (dev only) | Use a secret. `postgresql+psycopg://guidopress_app:…@host/guidopress?sslmode=verify-full` |
| `OIDC_ISSUER` / `OIDC_AUDIENCE` / `OIDC_JWKS_URL` | — | Required in production; JWKS must be https |
| `OIDC_ALGORITHMS` | `["RS256"]` | JSON list; asymmetric only |
| `OIDC_ROLES_CLAIM` | `roles` | Dotted path, e.g. `realm_access.roles` (Keycloak), `groups` |
| `ROLE_MAPPING` | `{}` | JSON object IdP value → `author`/`reviewer`/`publisher`/`admin` |
| `OIDC_SUBJECT_CLAIM` | `sub` | |
| `OIDC_LEEWAY_SECONDS` | 30 | ≤ 120 |
| `OIDC_JWKS_CACHE_SECONDS` | 600 | |
| `SOD_REVIEWER_CANNOT_PUBLISH` / `SOD_AUTHOR_CANNOT_PUBLISH` | true | |
| `CORS_ALLOW_ORIGINS` | `[]` | JSON list of exact origins |
| `TRUSTED_HOSTS` | `["*"]` | Set to your API hostnames |
| `MAX_REQUEST_BYTES` | 524288 | |
| `RATE_LIMIT_PER_MINUTE` / `RATE_LIMIT_PUBLIC_PER_MINUTE` | 120 / 300 | per process, per client IP |
| `ALLOW_DEV_IDENTITY` | false | Startup fails if true outside development/test |
| `LOG_LEVEL` | INFO | |

## Database & migrations
1. Create roles (see `deploy/postgres/init/01-roles.sh` and SECURITY_HARDENING.md → least privilege).
2. Run migrations **as the migrator role** before starting/upgrading the API:
   `docker run --rm -e APP_ENV=production … guidopress:1.0.0 alembic upgrade head`
3. Run the API with the `guidopress_app` credentials.

Migration `0001` installs append-only triggers and grants the runtime role only the privileges it needs.

## Local stack with docker compose
```bash
./scripts/make-local-secrets.sh           # random secrets into ./secrets (git-ignored, mode 600)
export OIDC_ISSUER=https://idp.example.test/realms/guidopress \
       OIDC_AUDIENCE=guidopress-api \
       OIDC_JWKS_URL=https://idp.example.test/realms/guidopress/protocol/openid-connect/certs \
       ROLE_MAPPING='{"guidopress-authors":"author","guidopress-reviewers":"reviewer","guidopress-publishers":"publisher","guidopress-admins":"admin"}'
docker compose up --build
```
The DB lives on an internal network; the API binds to `127.0.0.1:8000`.

## Reverse proxy
Terminate TLS at a proxy/gateway, forward `X-Forwarded-*` from a trusted address only (adjust
`--forwarded-allow-ips`), apply gateway rate limits and request timeouts, and keep HSTS on.

## Kubernetes notes
`securityContext: {runAsNonRoot: true, runAsUser: 10001, readOnlyRootFilesystem: true, allowPrivilegeEscalation: false, capabilities: {drop: [ALL]}}`, `seccompProfile: RuntimeDefault`; secrets via a secret store CSI driver mounted at `/run/secrets`; run migrations as a pre-upgrade Job; readiness probe `/ready`, liveness `/health`; NetworkPolicy allowing egress only to the DB and IdP.

## Monitoring
- Alert on 5xx rate, 401/403 spikes, 429s, `/ready` failures.
- Periodically call `/api/audit/verify` with an admin service identity and alert on `valid: false`.
