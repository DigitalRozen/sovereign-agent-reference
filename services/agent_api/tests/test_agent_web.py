import base64
import hashlib
from urllib.parse import parse_qs, urlparse

import pytest
from agent_api import web
from agent_api.config import settings
from agent_api.oidc import User, login_request, pkce_pair
from fastapi.testclient import TestClient


@pytest.fixture
def client():
    return TestClient(web.app, follow_redirects=False)


def test_pkce_challenge_is_s256_of_verifier():
    verifier, challenge = pkce_pair()
    expected = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=")
    assert challenge == expected.decode()
    assert len(verifier) >= 43


def test_login_redirect_uses_code_flow_with_pkce_and_state():
    login = login_request(settings)
    url = urlparse(login.url)
    params = {k: v[0] for k, v in parse_qs(url.query).items()}
    assert url.path.endswith("/realms/tarnwick/protocol/openid-connect/auth")
    assert params["response_type"] == "code"
    assert params["code_challenge_method"] == "S256"
    assert params["state"] == login.state
    assert params["client_id"] == "agent-ui"
    assert "client_secret" not in params


def test_login_route_remembers_state_for_the_callback(client):
    response = client.get("/agent/login")
    assert response.status_code == 303
    state = parse_qs(urlparse(response.headers["location"]).query)["state"][0]
    assert state in web.pending_logins


def test_callback_with_unknown_state_is_rejected(client):
    assert client.get("/agent/callback?code=abc&state=forged").status_code == 400


@pytest.mark.parametrize("path", ["/agent/drafts", "/agent/audit", "/agent/runs/x"])
def test_pages_require_a_session(client, path):
    response = client.get(path)
    assert response.status_code == 303
    assert response.headers["location"] == "/agent/login"


def test_actions_require_a_session(client):
    assert client.post("/agent/ask", data={"question": "hi"}).status_code == 303
    assert client.post("/agent/drafts/1/approve").status_code == 303


def test_api_requires_a_valid_bearer_token(client):
    assert client.post("/agent/api/ask", json={"question": "hi"}).status_code == 401
    headers = {"Authorization": "Bearer junk"}
    assert (
        client.post("/agent/api/ask", json={"question": "hi"}, headers=headers).status_code == 401
    )


def test_logout_ends_the_keycloak_session_too(client):
    id_token = "id-token-1"  # noqa: S105 - a fake token for the test
    sid = web.start_session(User("alice", frozenset({"buyer"}), "access", 2**31), id_token)
    client.cookies.set(web.COOKIE, sid)
    response = client.post("/agent/logout", data={"csrf_token": web.csrf_tokens[sid]})
    assert response.status_code == 303
    url = urlparse(response.headers["location"])
    params = {k: v[0] for k, v in parse_qs(url.query).items()}
    assert url.path.endswith("/realms/tarnwick/protocol/openid-connect/logout")
    assert params["id_token_hint"] == id_token
    assert params["post_logout_redirect_uri"] == settings.post_logout_redirect_uri
    assert sid not in web.sessions and sid not in web.id_tokens
    assert sid not in web.csrf_tokens, "the CSRF token is discarded with the session"


def test_logout_without_a_session_just_returns_home(client):
    response = client.post("/agent/logout")
    assert response.status_code == 303
    assert response.headers["location"] == "/agent/"
