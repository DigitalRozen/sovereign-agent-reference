"""Server-rendered UI and a small JSON API, all under /agent."""

import logging
import secrets
import time
from pathlib import Path
from urllib.parse import quote, urlsplit

import anyio
import httpx
import psycopg
from fastapi import APIRouter, Depends, FastAPI, Form, Header, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from psycopg.rows import dict_row
from pydantic import BaseModel

from .agent import Run, run_agent
from .config import settings
from .oidc import TokenVerifier, User, exchange_code, login_request, logout_url
from .openui import VerifiedDraft, draft_from_steps, split_answer

COOKIE = "agent_sid"
CSRF_FIELD = "csrf_token"
log = logging.getLogger(__name__)

app = FastAPI(title="agent-api", docs_url=None, redoc_url=None, openapi_url=None)
router = APIRouter(prefix="/agent")
templates = Jinja2Templates(directory=Path(__file__).parent / "templates")
STATIC_DIR = Path(__file__).parent / "static"
verifier = TokenVerifier(settings)

# In-memory state: fine for a single-replica demo, documented as a limitation.
sessions: dict[str, User] = {}
csrf_tokens: dict[str, str] = {}  # session id -> CSRF token for the session's forms
id_tokens: dict[str, str] = {}  # session id -> ID token, used as id_token_hint on logout
pending_logins: dict[str, str] = {}  # state -> PKCE verifier
runs: dict[str, Run] = {}


def session_user(request: Request) -> User | None:
    user = sessions.get(request.cookies.get(COOKIE, ""))
    if user and user.expires_at > time.time() + 5:
        return user
    return None


def require_user(request: Request) -> User:
    user = session_user(request)
    if user is None:
        raise HTTPException(303, headers={"Location": "/agent/login"})
    return user


def start_session(user: User, id_token: str | None = None) -> str:
    """A new session: random id, the user, and a CSRF token for its forms."""
    sid = secrets.token_urlsafe(32)
    sessions[sid] = user
    csrf_tokens[sid] = secrets.token_urlsafe(32)
    if id_token:
        id_tokens[sid] = id_token
    return sid


def end_session(sid: str) -> str | None:
    """Forget the session and its CSRF token. Returns the ID token, if any."""
    sessions.pop(sid, None)
    csrf_tokens.pop(sid, None)
    return id_tokens.pop(sid, None)


def app_origin() -> str:
    """The app's own public origin, taken from the OIDC redirect URI."""
    return _origin(settings.redirect_uri)


def check_csrf(request: Request, submitted: str) -> None:
    """Synchronizer-token check for a cookie-authenticated form POST. Raises 403.

    - Origin, when the browser sends it, must be the app's own origin. Without Origin,
      a Referer, when sent, must be from the app's own origin. Neither header is
      required: some clients and privacy settings omit both, and the token below is
      the real check.
    - The submitted csrf_token form field must equal the token stored for this
      session (constant-time compare). Missing, empty or other-session tokens fail.
    Nothing secret is logged: only the path and which check failed.
    """
    origin = request.headers.get("origin")
    referer = request.headers.get("referer")
    if origin is not None:
        if origin != app_origin():
            _csrf_reject(request, "cross-origin Origin header")
    elif referer and _origin(referer) != app_origin():
        _csrf_reject(request, "cross-origin Referer header")
    expected = csrf_tokens.get(request.cookies.get(COOKIE, ""), "")
    if not expected or not submitted:
        _csrf_reject(request, "missing token")
    if not secrets.compare_digest(submitted.encode(), expected.encode()):
        _csrf_reject(request, "token mismatch")


def _csrf_reject(request: Request, reason: str) -> None:
    log.warning("CSRF check failed on %s %s: %s", request.method, request.url.path, reason)
    raise HTTPException(403, "CSRF check failed")


def require_csrf(
    request: Request,
    csrf_token: str = Form(default=""),
    user: User = Depends(require_user),
) -> User:
    """For state-changing browser forms. No session: 303 to login (from require_user)."""
    check_csrf(request, csrf_token)
    return user


async def bearer_user(authorization: str | None = Header(default=None)) -> User:
    token = (authorization or "").removeprefix("Bearer ").strip()
    user = await anyio.to_thread.run_sync(verifier.user, token) if token else None
    if user is None:
        raise HTTPException(401, "invalid or missing token")
    return user


def _origin(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}"


# Every HTML page: scripts and styles only from this origin, no inline script, no
# network access from scripts, forms only to this app or to Keycloak (logout).
# The run page's OpenUI card (ADR-0011) relies on this: model text never runs.
CONTENT_SECURITY_POLICY = "; ".join(
    [
        "default-src 'none'",
        "script-src 'self'",
        "style-src 'self'",
        "img-src 'self'",
        "connect-src 'none'",
        f"form-action 'self' {_origin(settings.public_auth_url)}",
        "base-uri 'none'",
        "frame-ancestors 'none'",
    ]
)


def render(request: Request, name: str, user: User | None, **context) -> HTMLResponse:
    # Every form on the page that changes state carries the session's CSRF token.
    csrf_token = csrf_tokens.get(request.cookies.get(COOKIE, ""), "") if user else ""
    response = templates.TemplateResponse(
        request, name, {"user": user, "csrf_token": csrf_token, **context}
    )
    response.headers["Content-Security-Policy"] = CONTENT_SECURITY_POLICY
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


async def query(dsn: str, sql: str, params: tuple = ()) -> list[dict]:
    async with await psycopg.AsyncConnection.connect(dsn, row_factory=dict_row) as conn:
        return await (await conn.execute(sql, params)).fetchall()


@router.get("/healthz")
def healthz() -> dict:
    return {"status": "ok"}


@router.get("/", response_class=HTMLResponse)
def index(request: Request):
    user = session_user(request)
    mine = [r for r in runs.values() if user and r.username == user.username][-10:]
    return render(request, "index.html", user, runs=reversed(mine), model=settings.model)


@router.get("/login")
def login():
    login = login_request(settings)
    pending_logins[login.state] = login.verifier
    return RedirectResponse(login.url, status_code=303)


@router.get("/callback")
async def callback(code: str = "", state: str = ""):
    verifier_for_state = pending_logins.pop(state, None)
    if not code or verifier_for_state is None:
        raise HTTPException(400, "unknown or expired login attempt")
    token, id_token = await exchange_code(settings, code, verifier_for_state)
    user = await anyio.to_thread.run_sync(verifier.user, token)
    if user is None:
        raise HTTPException(401, "token verification failed")
    sid = start_session(user, id_token)
    response = RedirectResponse("/agent/", status_code=303)
    response.set_cookie(COOKIE, sid, httponly=True, samesite="lax", path="/agent")
    return response


@router.post("/logout")
def logout(request: Request, csrf_token: str = Form(default="")):
    sid = request.cookies.get(COOKIE, "")
    if sid in sessions:
        # Only a live session can be ended, and only from this app's own form.
        check_csrf(request, csrf_token)
    id_token = end_session(sid)
    # Without ending the Keycloak session, the next login would silently return the same user.
    target = logout_url(settings, id_token) if id_token else "/agent/"
    response = RedirectResponse(target, status_code=303)
    response.delete_cookie(COOKIE, path="/agent")
    return response


@router.post("/ask")
async def ask(question: str = Form(...), user: User = Depends(require_csrf)):
    run = await run_agent(settings, user, question)
    runs[run.id] = run
    return RedirectResponse(f"/agent/runs/{run.id}", status_code=303)


@router.get("/runs/{run_id}", response_class=HTMLResponse)
async def show_run(request: Request, run_id: str, user: User = Depends(require_user)):
    run = runs.get(run_id)
    if run is None or (run.username != user.username and "procurement_manager" not in user.roles):
        raise HTTPException(404, "run not found")
    answer = split_answer(run.answer)
    verified = await verified_draft(run)
    return render(request, "run.html", user, run=run, answer=answer, verified=verified)


async def verified_draft(run) -> VerifiedDraft | None:
    """What the server knows about the run's draft, independent of the model's card.

    The draft id comes from the tool server's response stored in the run (the model
    cannot edit it). The current status is then read from ai.po_drafts with the same
    read-only role as the drafts page. Without a database (unit tests) the status from
    the tool server's response is shown, labelled as such.
    """
    draft = draft_from_steps(run)
    if draft is None or not settings.reader_dsn:
        return draft
    try:
        rows = await query(
            settings.reader_dsn,
            "SELECT status FROM ai.po_drafts WHERE draft_id = %s",
            (draft.draft_id,),
        )
    except psycopg.Error:
        return draft
    if not rows:
        return VerifiedDraft(draft.draft_id, "not found", "ai.po_drafts")
    return VerifiedDraft(draft.draft_id, str(rows[0]["status"]), "ai.po_drafts, just now")


@router.get("/drafts", response_class=HTMLResponse)
async def drafts(request: Request, message: str = "", user: User = Depends(require_user)):
    rows = await query(
        settings.reader_dsn,
        "SELECT draft_id, material_id, supplier_id, quantity_kg, rationale, requested_by, status,"
        " created_at FROM ai.po_drafts ORDER BY draft_id DESC LIMIT 20",
    )
    return render(request, "drafts.html", user, drafts=rows, message=message)


@router.post("/drafts/{draft_id}/approve")
async def approve(draft_id: int, user: User = Depends(require_csrf)):
    # The manager's own token goes to the ERP server, which makes the decision.
    async with httpx.AsyncClient(timeout=15) as http:
        response = await http.post(
            f"{settings.mcp_url}/approvals/{draft_id}",
            headers={"Authorization": f"Bearer {user.access_token}"},
        )
    body = response.json()
    if response.status_code == 200:
        message = (
            f"Draft #{draft_id} approved: ERP order #{body['po_id']} ({body['total_eur']} EUR)."
        )
    else:
        message = f"Draft #{draft_id} not approved ({response.status_code}): {body.get('error')}"
    return RedirectResponse(f"/agent/drafts?message={quote(message)}", status_code=303)


@router.get("/audit", response_class=HTMLResponse)
async def audit(request: Request, user: User = Depends(require_user)):
    rows = await query(
        settings.audit_dsn,
        "SELECT event_id, occurred_at, actor, action, decision, detail FROM audit.events"
        " ORDER BY event_id DESC LIMIT 60",
    )
    return render(request, "audit.html", user, events=rows)


class AskBody(BaseModel):
    question: str


@router.post("/api/ask")
async def api_ask(body: AskBody, user: User = Depends(bearer_user)) -> JSONResponse:
    """Same agent, called with a bearer token. Used by tests and the CLI demo."""
    run = await run_agent(settings, user, body.question)
    runs[run.id] = run
    return JSONResponse(run.as_dict())


app.include_router(router)
# The run page's vendored OpenUI bundle and the shared stylesheet. Same /agent prefix,
# so the existing Ingress routes it here and the CSP's 'self' covers it.
app.mount("/agent/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/")
def root():
    return RedirectResponse("/agent/", status_code=303)
