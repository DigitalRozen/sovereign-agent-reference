"""Shared fixtures for agent-api unit tests."""

import httpx
import pytest
from agent_api import web


@pytest.fixture
def erp(monkeypatch):
    """Capture what the agent sends to the ERP server; answer like mcp_erp would."""
    sent: list[httpx.Request] = []
    refused = {"error": "approving requires the procurement_manager role"}
    replies = {"alice-own-token": (403, refused)}

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        token = request.headers.get("authorization", "").removeprefix("Bearer ")
        status, body = replies.get(token, (200, {"po_id": 1, "total_eur": "37050.00"}))
        return httpx.Response(status, json=body)

    real = httpx.AsyncClient
    monkeypatch.setattr(
        web.httpx,
        "AsyncClient",
        lambda *a, **kw: real(*a, transport=httpx.MockTransport(handler), **kw),
    )
    return sent
