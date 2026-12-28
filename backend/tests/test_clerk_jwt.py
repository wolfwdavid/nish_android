"""Identity must come from a verified Clerk token, never from the client.

No network and no database: the JWKS fetch is replaced with a throwaway RSA
key generated here, and the service functions behind the routes are stubbed.
"""

import os
import time
import uuid

# Never connected to: the engine is lazy and the app lifespan is not run.
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://test:test@localhost/test")

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from app.core import clerk_jwt
from app.core.config import settings
from app.core.database import get_db
from app.main import app as api
from app.router import follow as follow_router
from app.router import user as user_router

ISSUER = "https://clerk.test"
KID = "test-key"
FOLLOW = "/users/bob/follow"


@pytest.fixture(scope="module")
def signing_key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def make_token(key, kid=KID, **claims):
    payload = {
        "sub": "user_alice",
        "iss": ISSUER,
        "exp": int(time.time()) + 300,
        **claims,
    }
    return jwt.encode(payload, key, algorithm="RS256", headers={"kid": kid})


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def client(monkeypatch, signing_key):
    fetches = []

    async def fake_refresh_keys(self):
        fetches.append(1)
        self._keys = {KID: signing_key.public_key()}
        self._fetched_at = time.monotonic()

    monkeypatch.setattr(clerk_jwt.ClerkJWTMiddleware, "_refresh_keys", fake_refresh_keys)
    monkeypatch.setattr(settings, "CLERK_JWT_ISSUER", ISSUER)
    monkeypatch.setattr(settings, "CLERK_AUTHORIZED_PARTIES", "")
    monkeypatch.setattr(settings, "CLERK_DEV_TRUST_CLIENT_IDENTITY", False)
    monkeypatch.setattr(settings, "ADMIN_CLERK_USER_IDS", "user_admin")

    actors = []

    async def fake_follow_user(db, clerk_user_id, username):
        actors.append(clerk_user_id)
        return {"is_following": True, "followers_count": 1, "following_count": 0}

    async def fake_sync_user(db, data):
        actors.append(data.clerk_user_id)
        return {
            "clerk_user_id": data.clerk_user_id,
            "username": "alice",
            "display_name": None,
            "email": data.email,
            "bio": None,
            "avatar_url": None,
            "banner_url": None,
            "github_url": None,
            "linkedin_url": None,
            "portfolio_url": None,
            "instagram_url": None,
            "location": None,
            "current_build": None,
            "reputation_score": 0,
            "followers_count": 0,
            "following_count": 0,
            "posts_count": 0,
            "project_count": 0,
            "onboarding_completed": False,
        }

    monkeypatch.setattr(follow_router, "follow_user", fake_follow_user)
    monkeypatch.setattr(user_router, "sync_user", fake_sync_user)

    api.dependency_overrides[get_db] = lambda: None
    api.middleware_stack = None  # fresh middleware instance, empty JWKS cache

    test_client = TestClient(api)  # no `with`: the DB lifespan never runs
    test_client.fetches = fetches
    test_client.actors = actors
    yield test_client

    api.dependency_overrides.clear()
    api.middleware_stack = None


def test_query_parameter_alone_is_rejected(client):
    response = client.post(FOLLOW, params={"clerk_user_id": "user_victim"})

    assert response.status_code == 401
    assert client.actors == []


def test_header_alone_is_rejected(client):
    response = client.post(FOLLOW, headers={"clerk-user-id": "user_victim"})

    assert response.status_code == 401
    assert client.actors == []


def test_write_without_any_identity_is_rejected(client):
    assert client.post("/projects/analyze-repo", json={"github_url": "x"}).status_code == 401


def test_private_read_with_only_query_parameter_is_rejected(client):
    response = client.get("/profile/me", params={"clerk_user_id": "user_victim"})

    assert response.status_code == 401


def test_public_read_needs_no_token(client):
    assert client.get("/health").status_code == 200


def test_token_subject_is_used(client, signing_key):
    response = client.post(FOLLOW, headers=bearer(make_token(signing_key)))

    assert response.status_code == 200
    assert client.actors == ["user_alice"]


def test_query_parameter_and_header_cannot_override_token_subject(client, signing_key):
    response = client.post(
        FOLLOW,
        params=[("clerk_user_id", "user_victim"), ("clerk_user_id", "user_victim2")],
        headers={**bearer(make_token(signing_key)), "clerk-user-id": "user_victim"},
    )

    assert response.status_code == 200
    assert client.actors == ["user_alice"]


def test_body_cannot_override_token_subject(client, signing_key):
    response = client.post(
        "/sync_user/",
        json={"clerk_user_id": "user_victim", "email": "alice@example.com"},
        headers=bearer(make_token(signing_key)),
    )

    assert response.status_code == 200
    assert client.actors == ["user_alice"]


def test_wrong_authorized_party_is_rejected(client, signing_key, monkeypatch):
    monkeypatch.setattr(settings, "CLERK_AUTHORIZED_PARTIES", "https://app.test, https://www.app.test")

    wrong = client.post(FOLLOW, headers=bearer(make_token(signing_key, azp="https://evil.test")))
    assert wrong.status_code == 401
    assert client.actors == []

    right = client.post(FOLLOW, headers=bearer(make_token(signing_key, azp="https://www.app.test")))
    assert right.status_code == 200

    # Native-app tokens carry no azp; Clerk's SDKs accept those too.
    absent = client.post(FOLLOW, headers=bearer(make_token(signing_key)))
    assert absent.status_code == 200


def test_unexpected_audience_is_rejected(client, signing_key):
    response = client.post(FOLLOW, headers=bearer(make_token(signing_key, aud="another-api")))

    assert response.status_code == 401
    assert client.actors == []


@pytest.mark.parametrize(
    "claims",
    [
        {"iss": "https://other-instance.test"},
        {"exp": int(time.time()) - 600},
    ],
)
def test_wrong_issuer_or_expired_token_is_rejected(client, signing_key, claims):
    response = client.post(FOLLOW, headers=bearer(make_token(signing_key, **claims)))

    assert response.status_code == 401
    assert client.actors == []


def test_token_signed_with_another_key_is_rejected(client):
    other_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    response = client.post(FOLLOW, headers=bearer(make_token(other_key)))

    assert response.status_code == 401
    assert client.actors == []


def test_unset_issuer_fails_closed(client, signing_key, monkeypatch):
    monkeypatch.setattr(settings, "CLERK_JWT_ISSUER", None)

    with_param = client.post(FOLLOW, params={"clerk_user_id": "user_victim"})
    with_token = client.post(FOLLOW, headers=bearer(make_token(signing_key)))
    private_read = client.get("/profile/me", params={"clerk_user_id": "user_victim"})

    assert with_param.status_code == 503
    assert with_token.status_code == 503
    assert private_read.status_code == 503
    assert client.actors == []
    assert client.fetches == []
    assert client.get("/health").status_code == 200


def test_dev_flag_trusts_client_only_without_issuer(client, monkeypatch):
    monkeypatch.setattr(settings, "CLERK_DEV_TRUST_CLIENT_IDENTITY", True)

    # Issuer still set: the flag changes nothing.
    assert client.post(FOLLOW, params={"clerk_user_id": "user_dev"}).status_code == 401

    monkeypatch.setattr(settings, "CLERK_JWT_ISSUER", None)
    response = client.post(FOLLOW, params={"clerk_user_id": "user_dev"})

    assert response.status_code == 200
    assert client.actors == ["user_dev"]


def test_jwks_refetch_is_throttled(client, signing_key, monkeypatch):
    for n in range(5):
        response = client.post(FOLLOW, headers=bearer(make_token(signing_key, kid=f"unknown-{n}")))
        assert response.status_code == 401

    # One initial load; the forced refetches for unknown kids are throttled.
    assert len(client.fetches) == 1

    # Known keys keep working while throttled.
    assert client.post(FOLLOW, headers=bearer(make_token(signing_key))).status_code == 200
    assert len(client.fetches) == 1

    # Once the interval has passed, an unknown kid triggers a refetch again.
    monkeypatch.setattr(clerk_jwt, "JWKS_MIN_REFRESH_INTERVAL_SECONDS", 0.0)
    client.post(FOLLOW, headers=bearer(make_token(signing_key, kid="rotated")))
    assert len(client.fetches) == 2


@pytest.mark.parametrize(
    "method, path",
    [
        ("GET", "/feedback/admin"),
        ("GET", f"/feedback/admin/{uuid.uuid4()}"),
        ("PATCH", f"/feedback/admin/{uuid.uuid4()}/archive"),
        ("GET", "/support/admin/tickets"),
        ("GET", "/changelog/admin/all"),
        ("DELETE", f"/changelog/{uuid.uuid4()}"),
    ],
)
def test_admin_routes_reject_non_admin(client, signing_key, method, path):
    anonymous = client.request(method, path)
    non_admin = client.request(method, path, headers=bearer(make_token(signing_key)))

    assert anonymous.status_code in (401, 422)
    assert non_admin.status_code == 403
