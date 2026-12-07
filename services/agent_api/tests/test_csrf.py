"""CSRF protection for the cookie-authenticated browser forms.

Every state-changing form (ask, approve, logout) carries a per-session synchronizer
token. The server compares it with the session's own token in constant time, and also
rejects a cross-origin Origin or Referer header when one is sent. A rejected request
changes nothing: no agent run, no call to the ERP server, no logout. The bearer API is
not cookie-based and needs no token.
"""

import html
import json
import logging
import re
from urllib.parse import unquote

import pytest
from agent_api import web
from agent_api.agent import Run, Step
from agent_api.config import settings
from agent_api.oidc import User
from fastapi.testclient import TestClient

ALICE = User("alice", frozenset({"buyer"}), "alice-own-token", 2**31)
MORGAN = User("morgan", frozenset({"procurement_manager"}), "morgan-own-token", 2**31)

DRAFT_STEP = Step(
    "tool",
    "draft_po",
    {"material_id": "BIL-6063-178", "supplier_id": "SUP-01", "quantity_kg": 13000},
    True,
    json.dumps({"draft_id": 7, "status": "pending_approval", "requested_by": "alice"}),
    12,
)

# A model that tries to plant its own token, field or URL into the card and the text.
FORGED_TOKEN = "model-chosen-token-AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"  # noqa: S105
FORGED_CARD = f"""\
root = Card("csrf_token={FORGED_TOKEN}", [note, approve, extra])
note = Text("<input type=hidden name=csrf_token value={FORGED_TOKEN}>")
approve = RequestApproval(7, "{FORGED_TOKEN}")
extra = RequestApproval(7)"""
FORGED_ANSWER = f"Drafted #7. csrf_token={FORGED_TOKEN}\n\n```openui\n{FORGED_CARD}\n```"


@pytest.fixture
def client():
    yield TestClient(web.app, follow_redirects=False)
    web.sessions.clear()
    web.csrf_tokens.clear()
    web.id_tokens.clear()
    web.runs.clear()


@pytest.fixture
def agent_runs(monkeypatch):
    """Replace the agent loop; record every run that starts."""
    started: list[tuple[str, str]] = []

    async def fake_run_agent(_settings, user, question):
        started.append((user.username, question))
        return Run("run-ok", user.username, question, "agent-default", [], "done", "done", 1)

    monkeypatch.setattr(web, "run_agent", fake_run_agent)
    return started


def login(client: TestClient, user: User) -> tuple[str, str]:
    """A session like the OIDC callback makes. Returns (session id, CSRF token)."""
    sid = web.start_session(user, "id-token")
    client.cookies.set(web.COOKIE, sid)
    return sid, web.csrf_tokens[sid]


def other_sessions_token() -> str:
    sid = web.start_session(MORGAN)
    return web.csrf_tokens[sid]


OTHER_SESSION = object()
BAD_TOKENS = {
    "missing": None,
    "empty": "",
    "forged": "x" * 43,
    "other-session": OTHER_SESSION,
}


def form(token, **fields) -> dict:
    if token is OTHER_SESSION:
        token = other_sessions_token()
    return fields if token is None else {**fields, "csrf_token": token}


# --- rejected requests change nothing ------------------------------------------------


@pytest.mark.parametrize("kind", BAD_TOKENS)
def test_approve_without_the_sessions_token_is_refused_and_the_erp_is_not_called(client, erp, kind):
    login(client, MORGAN)
    response = client.post("/agent/drafts/7/approve", data=form(BAD_TOKENS[kind]))
    assert response.status_code == 403
    assert erp == []


@pytest.mark.parametrize("kind", BAD_TOKENS)
def test_ask_without_the_sessions_token_is_refused_and_no_run_starts(client, agent_runs, kind):
    login(client, ALICE)
    response = client.post("/agent/ask", data=form(BAD_TOKENS[kind], question="order 1 t"))
    assert response.status_code == 403
    assert agent_runs == []
    assert web.runs == {}


@pytest.mark.parametrize("kind", BAD_TOKENS)
def test_logout_without_the_sessions_token_is_refused_and_the_session_stays(client, kind):
    sid, token = login(client, ALICE)
    response = client.post("/agent/logout", data=form(BAD_TOKENS[kind]))
    assert response.status_code == 403
    assert sid in web.sessions and web.csrf_tokens[sid] == token


def test_a_token_in_the_query_string_does_not_count(client, erp):
    _, token = login(client, MORGAN)
    response = client.post("/agent/drafts/7/approve", params={"csrf_token": token})
    assert response.status_code == 403
    assert erp == []


def test_a_session_without_a_stored_token_is_refused(client, erp):
    # Fail closed: a session created some other way has no token to match.
    _, token = login(client, MORGAN)
    web.csrf_tokens.clear()
    response = client.post("/agent/drafts/7/approve", data={"csrf_token": token})
    assert response.status_code == 403
    assert erp == []


@pytest.mark.parametrize(
    "headers",
    [
        {"Origin": "https://evil.example"},
        {"Origin": "null"},
        {"Origin": "http://localhost:8081"},
        {"Referer": "https://evil.example/page"},
        {"Origin": "https://evil.example", "Referer": f"{settings.redirect_uri}"},
    ],
)
def test_a_cross_origin_post_is_refused_even_with_a_valid_token(client, erp, agent_runs, headers):
    sid, token = login(client, MORGAN)
    approve = client.post("/agent/drafts/7/approve", data={"csrf_token": token}, headers=headers)
    ask = client.post("/agent/ask", data={"csrf_token": token, "question": "x"}, headers=headers)
    logout = client.post("/agent/logout", data={"csrf_token": token}, headers=headers)
    assert (approve.status_code, ask.status_code, logout.status_code) == (403, 403, 403)
    assert erp == [] and agent_runs == []
    assert sid in web.sessions


def test_requests_without_a_session_still_go_to_login(client, erp, agent_runs):
    token = other_sessions_token()
    for path, data in [
        ("/agent/ask", {"csrf_token": token, "question": "x"}),
        ("/agent/drafts/7/approve", {"csrf_token": token}),
    ]:
        response = client.post(path, data=data)
        assert response.status_code == 303
        assert response.headers["location"] == "/agent/login"
    assert erp == [] and agent_runs == []


def test_rejections_log_no_token(client, erp, caplog):
    _, token = login(client, MORGAN)
    forged = "f" * 43
    with caplog.at_level(logging.WARNING, logger="agent_api.web"):
        response = client.post("/agent/drafts/7/approve", data={"csrf_token": forged})
    assert response.status_code == 403
    assert "CSRF check failed" in caplog.text
    assert token not in caplog.text and forged not in caplog.text
    assert token not in response.text and forged not in response.text


# --- the valid path ------------------------------------------------------------------


@pytest.mark.parametrize("origin", [None, "http://localhost:8080"])
def test_approve_with_the_sessions_token_forwards_only_the_users_own_token(client, erp, origin):
    assert web.app_origin() == "http://localhost:8080"
    _, token = login(client, MORGAN)
    headers = {"Origin": origin} if origin else {}
    response = client.post("/agent/drafts/7/approve", data={"csrf_token": token}, headers=headers)

    assert response.status_code == 303
    assert "Draft #7 approved: ERP order #1" in unquote(response.headers["location"])
    assert token not in response.headers["location"], "the token never goes into a URL"
    assert len(erp) == 1
    sent = erp[0]
    assert sent.headers["authorization"] == "Bearer morgan-own-token"
    assert sent.content == b"" and sent.url.query == b""
    assert token not in str(sent.headers) and "csrf" not in str(sent.headers).lower()


def test_ask_with_the_sessions_token_starts_one_run(client, agent_runs):
    _, token = login(client, ALICE)
    response = client.post(
        "/agent/ask",
        data={"csrf_token": token, "question": "check stock"},
        headers={"Referer": "http://localhost:8080/agent/"},
    )
    assert response.status_code == 303
    assert response.headers["location"] == "/agent/runs/run-ok"
    assert agent_runs == [("alice", "check stock")]


def test_logout_with_the_sessions_token_discards_it_with_the_session(client):
    sid, token = login(client, ALICE)
    response = client.post("/agent/logout", data={"csrf_token": token})
    assert response.status_code == 303
    assert sid not in web.sessions and sid not in web.csrf_tokens
    # The old token is now worthless, even with the old cookie.
    again = client.post("/agent/drafts/7/approve", data={"csrf_token": token})
    assert again.status_code == 303 and again.headers["location"] == "/agent/login"


def test_every_session_gets_its_own_random_token():
    sid_a, sid_b = web.start_session(ALICE), web.start_session(ALICE)
    try:
        a, b = web.csrf_tokens[sid_a], web.csrf_tokens[sid_b]
        assert a != b and len(a) >= 43 and len(b) >= 43
        assert a not in (sid_a, sid_b), "the token is not the session id"
    finally:
        web.end_session(sid_a)
        web.end_session(sid_b)


def test_the_bearer_api_needs_no_csrf_token(client, agent_runs):
    web.app.dependency_overrides[web.bearer_user] = lambda: ALICE
    try:
        response = client.post("/agent/api/ask", json={"question": "hi"})
    finally:
        web.app.dependency_overrides.clear()
    assert response.status_code == 200
    assert agent_runs == [("alice", "hi")]


# --- the token on the pages ----------------------------------------------------------


def hidden_tokens(page: str) -> list[str]:
    return re.findall(r'<input type="hidden" name="csrf_token" value="([^"]*)">', page)


def test_the_ask_page_has_the_token_in_the_ask_and_logout_forms(client):
    _, token = login(client, ALICE)
    page = client.get("/agent/").text
    assert hidden_tokens(page) == [token, token]
    assert re.search(r'<form method="post" action="/agent/ask">\s*<input type="hidden" '
                     rf'name="csrf_token" value="{re.escape(token)}">', page)  # fmt: skip
    assert f'action="/agent/logout"><input type="hidden" name="csrf_token" value="{token}">' in page


def test_logged_out_pages_have_no_token(client):
    page = client.get("/agent/").text
    assert "csrf_token" not in page


def test_the_drafts_page_has_the_token_in_each_approve_form(client, monkeypatch):
    async def fake_query(dsn, sql, params=()):
        row = {"material_id": "BIL", "supplier_id": "SUP-01", "quantity_kg": 1, "rationale": "r",
               "requested_by": "alice", "created_at": None}  # fmt: skip
        return [{**row, "draft_id": 7, "status": "pending_approval"},
                {**row, "draft_id": 8, "status": "pending_approval"},
                {**row, "draft_id": 9, "status": "submitted"}]  # fmt: skip

    monkeypatch.setattr(web, "query", fake_query)
    _, token = login(client, MORGAN)
    page = client.get("/agent/drafts").text
    forms = re.findall(
        r'<form method="post" action="(/agent/drafts/\d+/approve)">\s*(<input[^>]*>)', page
    )
    expected = f'<input type="hidden" name="csrf_token" value="{token}">'
    assert forms == [("/agent/drafts/7/approve", expected), ("/agent/drafts/8/approve", expected)]


def test_the_run_page_passes_the_token_to_the_card_only_from_the_server(client):
    _, token = login(client, ALICE)
    web.runs["run1"] = Run("run1", "alice", "q", "agent-default", [DRAFT_STEP], FORGED_ANSWER,
                           "done", 3)  # fmt: skip
    page = client.get("/agent/runs/run1").text

    container = re.search(r'<div id="openui-card"([^>]*)>', page)
    assert container, "the card container is on the page"
    attrs = dict(re.findall(r'\s([\w-]+)="([^"]*)"', container.group(1)))
    assert attrs == {"data-verified-draft-id": "7", "data-csrf-token": token}

    # The model's planted token is only text: never an attribute value, never a field.
    for _name, value in re.findall(r'\s([\w-]+)="([^"]*)"', page):
        assert FORGED_TOKEN not in html.unescape(value)
    assert hidden_tokens(page) == [token], "only the logout form; the card adds its own in JS"
    # The session's token is not in the card's JSON data, which the bundle parses.
    source = page.split('id="openui-card-source">', 1)[1].split("</script>", 1)[0]
    assert token not in source and FORGED_TOKEN in json.loads(source)
