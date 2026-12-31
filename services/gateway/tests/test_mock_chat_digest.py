"""The mock of GET /admin/digest."""

import pytest
from contracts.chat.mock import app as mock_app
from fastapi.testclient import TestClient

ADMIN = {"X-Mock-Role": "admin"}


@pytest.fixture
def client():
    with TestClient(mock_app.app) as test_client:
        yield test_client


def test_an_admin_downloads_a_pdf_named_for_the_week_and_language(client):
    resp = client.get("/admin/digest?week=2026-W51&language=hi", headers=ADMIN)

    assert resp.status_code == 200
    assert resp.headers["content-type"] == "application/pdf"
    assert "satsandesh-digest-2026-W51-hi.pdf" in resp.headers["content-disposition"]
    assert resp.content.startswith(b"%PDF-") and resp.content.rstrip().endswith(b"%%EOF")


def test_the_week_and_language_are_optional(client):
    resp = client.get("/admin/digest", headers=ADMIN)

    assert resp.status_code == 200
    assert "-te.pdf" in resp.headers["content-disposition"]


@pytest.mark.parametrize("query", ["week=2026-51", "week=2026-W54", "week=nonsense", "language=fr"])
def test_a_malformed_query_is_refused(client, query):
    assert client.get(f"/admin/digest?{query}", headers=ADMIN).status_code == 422


def test_anyone_but_an_admin_is_refused(client):
    assert client.get("/admin/digest").status_code == 403
    assert client.get("/admin/digest", headers={"X-Mock-Role": "moderator"}).status_code == 403
