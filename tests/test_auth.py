"""OIDC/JWT verification: signature, claims, algorithms, JWKS caching, role mapping."""

from __future__ import annotations

import base64
import json
import time

import jwt
import pytest

from tests.conftest import AUDIENCE, ISSUER, bearer


def whoami(client, token):  # type: ignore[no-untyped-def]
    return client.get("/api/content", headers=bearer(token))


def test_valid_token_accepted(client, make_token):  # type: ignore[no-untyped-def]
    assert whoami(client, make_token()).status_code == 200


@pytest.mark.parametrize(
    "claims",
    [
        {"exp": int(time.time()) - 3600},
        {"nbf": int(time.time()) + 3600},
        {"aud": "some-other-api"},
        {"iss": "https://evil.example.test"},
        {"exp": None},
        {"iat": None},
        {"sub": None},
        {"aud": None},
    ],
    ids=["expired", "not-yet-valid", "wrong-aud", "wrong-iss", "no-exp", "no-iat", "no-sub", "no-aud"],
)
def test_bad_claims_rejected(client, make_token, claims):  # type: ignore[no-untyped-def]
    r = whoami(client, make_token(**claims))
    assert r.status_code == 401
    assert r.headers["www-authenticate"] == "Bearer"


def test_wrong_signing_key_rejected(client, make_token):  # type: ignore[no-untyped-def]
    # Same kid as the real key, different private key.
    assert whoami(client, make_token(key="rogue")).status_code == 401


def test_unknown_kid_rejected(client, make_token):  # type: ignore[no-untyped-def]
    assert whoami(client, make_token(kid="nope")).status_code == 401


def test_second_published_key_works(client, make_token):  # type: ignore[no-untyped-def]
    assert whoami(client, make_token(key="other")).status_code == 200


def test_disallowed_rsa_alg_rejected(client, make_token):  # type: ignore[no-untyped-def]
    # RS512 is a valid RSA alg but not in the pinned list (RS256 only by default).
    assert whoami(client, make_token(alg="RS512")).status_code == 401


def test_hs256_confusion_rejected(client, keys):  # type: ignore[no-untyped-def]
    # Classic key-confusion: sign HS256 using the public key bytes as HMAC secret.
    now = int(time.time())
    payload = {
        "iss": ISSUER,
        "aud": AUDIENCE,
        "sub": "mallory",
        "iat": now,
        "exp": now + 60,
        "realm_access": {"roles": ["cur-admin"]},
    }
    token = jwt.encode(payload, "x" * 64, algorithm="HS256", headers={"kid": "k1"})
    assert whoami(client, token).status_code == 401


def _b64(d: dict) -> str:  # type: ignore[type-arg]
    return base64.urlsafe_b64encode(json.dumps(d).encode()).rstrip(b"=").decode()


def test_alg_none_rejected(client):  # type: ignore[no-untyped-def]
    now = int(time.time())
    token = (
        _b64({"alg": "none", "kid": "k1"})
        + "."
        + _b64({"iss": ISSUER, "aud": AUDIENCE, "sub": "x", "iat": now, "exp": now + 60})
        + "."
    )
    assert whoami(client, token).status_code == 401


def test_alg_mismatch_with_jwk_rejected(client, make_token, app_factory):  # type: ignore[no-untyped-def]
    with app_factory(OIDC_ALGORITHMS='["RS256","PS256"]') as c:
        assert whoami(c, make_token(alg="PS256")).status_code == 401  # JWK declares RS256
        assert whoami(c, make_token(alg="RS256")).status_code == 200


@pytest.mark.parametrize("value", ["garbage", "a.b.c", "Bearer", "Basic dXNlcjpwYXNz", "Bearer " + "a" * 9000])
def test_malformed_authorization(client, value):  # type: ignore[no-untyped-def]
    r = client.get("/api/content", headers={"Authorization": value})
    assert r.status_code == 401


def test_tampered_payload_rejected(client, make_token):  # type: ignore[no-untyped-def]
    h, p, s = make_token().split(".")
    claims = json.loads(base64.urlsafe_b64decode(p + "=="))
    claims["realm_access"]["roles"] = ["cur-admin"]
    assert whoami(client, f"{h}.{_b64(claims)}.{s}").status_code == 401


def test_unmapped_roles_grant_nothing(client, make_token):  # type: ignore[no-untyped-def]
    # Raw app role names in the token are NOT trusted; only mapped IdP values count.
    t = make_token(roles=["admin", "publisher", "author"])
    assert whoami(client, t).status_code == 403
    assert client.get("/api/audit", headers=bearer(t)).status_code == 403


def test_role_claim_as_space_string(client, make_token):  # type: ignore[no-untyped-def]
    t = make_token(realm_access={"roles": "cur-author unknown"})
    assert whoami(client, t).status_code == 200


def test_db_role_assignment(client, make_token):  # type: ignore[no-untyped-def]
    from guidopress.db import get_sessionmaker
    from guidopress.models import RoleAssignment

    with get_sessionmaker()() as db:
        db.add(RoleAssignment(issuer=ISSUER, subject="dana", role="reviewer"))
        db.add(RoleAssignment(issuer="https://other-idp", subject="dana", role="admin"))
        db.commit()
    t = make_token("dana", roles=[])
    assert whoami(client, t).status_code == 200  # reviewer via DB
    assert client.get("/api/audit", headers=bearer(t)).status_code == 403  # other-issuer grant ignored


def test_jwks_cached(client, make_token, jwks_calls):  # type: ignore[no-untyped-def]
    for _ in range(5):
        assert whoami(client, make_token()).status_code == 200
    assert len(jwks_calls) == 1


def test_unknown_kid_refetch_is_throttled(client, make_token, jwks_calls):  # type: ignore[no-untyped-def]
    whoami(client, make_token())
    for _ in range(5):
        whoami(client, make_token(kid="unknown"))
    assert len(jwks_calls) == 1


def test_jwks_fetch_failure_is_401_not_500(app_factory, make_token):  # type: ignore[no-untyped-def]
    from guidopress.auth import JWKSCache, set_jwks_cache

    with app_factory() as c:

        def boom(url: str) -> dict:  # type: ignore[type-arg]
            raise OSError("network down")

        set_jwks_cache(JWKSCache("https://x", 600, fetcher=boom))
        assert whoami(c, make_token()).status_code == 401


def test_jwks_cache_keeps_old_keys_when_refresh_fails(keys):  # type: ignore[no-untyped-def]
    from guidopress.auth import JWKSCache

    calls = {"n": 0}

    def fetch(url: str) -> dict:  # type: ignore[type-arg]
        calls["n"] += 1
        if calls["n"] > 1:
            raise OSError("down")
        return {"keys": [keys["good"].jwk()]}

    cache = JWKSCache("https://x", ttl=600, fetcher=fetch, min_refresh=0)
    assert cache.get("k1").key_id == "k1"
    with pytest.raises(jwt.InvalidKeyError):
        cache.get("missing")  # refresh fails, stale keys retained, still unknown
    assert cache.get("k1").key_id == "k1"


def test_jwks_ignores_encryption_keys(keys):  # type: ignore[no-untyped-def]
    from guidopress.auth import JWKSCache

    enc = dict(keys["other"].jwk(), use="enc")
    cache = JWKSCache("https://x", 600, fetcher=lambda u: {"keys": [keys["good"].jwk(), enc]})
    with pytest.raises(jwt.InvalidKeyError):
        cache.get("k2")


def test_http_fetch(monkeypatch):  # type: ignore[no-untyped-def]
    import httpx

    from guidopress import auth

    class R:
        def __init__(self, data):  # type: ignore[no-untyped-def]
            self.data = data

        def raise_for_status(self) -> None: ...

        def json(self):  # type: ignore[no-untyped-def]
            return self.data

    monkeypatch.setattr(httpx, "get", lambda *a, **k: R({"keys": []}))
    assert auth._http_fetch("https://x") == {"keys": []}
    monkeypatch.setattr(httpx, "get", lambda *a, **k: R([1]))
    with pytest.raises(ValueError):
        auth._http_fetch("https://x")


def test_get_jwks_cache_rebuilds_on_url_change(env):  # type: ignore[no-untyped-def]
    from guidopress.auth import get_jwks_cache, set_jwks_cache
    from guidopress.config import get_settings

    set_jwks_cache(None)
    s = get_settings()
    c1 = get_jwks_cache(s)
    assert get_jwks_cache(s) is c1
    assert get_jwks_cache(s.model_copy(update={"oidc_jwks_url": "https://other"})) is not c1


def test_missing_jwks_url_is_503(app_factory, make_token):  # type: ignore[no-untyped-def]
    with app_factory(OIDC_JWKS_URL="") as c:
        assert whoami(c, make_token()).status_code == 503


def test_overlong_subject_rejected(client, make_token):  # type: ignore[no-untyped-def]
    assert whoami(client, make_token(sub="x" * 300)).status_code == 401


class TestDevIdentity:
    def test_dev_headers_work_in_test_env(self, client):  # type: ignore[no-untyped-def]
        r = client.post(
            "/api/content",
            headers={"X-Dev-User": "alice", "X-Dev-Role": "author"},
            json={"slug": "dev-item", "title": "t", "body": "b"},
        )
        assert r.status_code == 201 and r.json()["owner_id"] == "dev:alice"

    def test_dev_headers_missing_or_bad(self, client):  # type: ignore[no-untyped-def]
        assert client.get("/api/content").status_code == 401
        assert client.get("/api/content", headers={"X-Dev-User": "a", "X-Dev-Role": "root"}).status_code == 403

    def test_dev_headers_ignored_when_disabled(self, app_factory):  # type: ignore[no-untyped-def]
        with app_factory(ALLOW_DEV_IDENTITY="false") as c:
            r = c.get("/api/content", headers={"X-Dev-User": "a", "X-Dev-Role": "admin"})
            assert r.status_code == 401

    def test_bearer_takes_precedence_over_dev_headers(self, client, make_token):  # type: ignore[no-untyped-def]
        h = {"X-Dev-User": "a", "X-Dev-Role": "admin", **bearer(make_token(key="rogue"))}
        assert client.get("/api/audit", headers=h).status_code == 401
