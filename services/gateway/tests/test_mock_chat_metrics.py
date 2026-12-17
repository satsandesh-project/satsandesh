"""The mock of GET /admin/metrics."""

from typing import get_args

from contracts.chat.metrics import MetricKey, MetricsOut
from contracts.chat.mock import app as mock_app
from fastapi.testclient import TestClient


def test_an_admin_gets_every_metric_once():
    with TestClient(mock_app.app) as client:
        resp = client.get("/admin/metrics", headers={"X-Mock-Role": "admin"})
    assert resp.status_code == 200
    out = MetricsOut.model_validate(resp.json())
    assert [m.key for m in out.metrics] == list(get_args(MetricKey))
    assert out.healthy is False


def test_anyone_else_is_refused():
    with TestClient(mock_app.app) as client:
        assert client.get("/admin/metrics").status_code == 403
        moderator = client.get("/admin/metrics", headers={"X-Mock-Role": "moderator"})
        assert moderator.status_code == 403
