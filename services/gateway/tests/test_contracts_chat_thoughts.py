"""contracts/chat/thoughts.py and its mock: Thought for the Day."""

import json
from pathlib import Path

import pytest
from contracts.chat.common import CONTRACTS_VERSION
from contracts.chat.mock import thoughts as mock_thoughts
from contracts.chat.mock.app import app
from contracts.chat.thoughts import (
    ThoughtCreate,
    ThoughtList,
    ThoughtSaved,
    ThoughtSettings,
    TodayThoughtOut,
)
from fastapi.testclient import TestClient
from pydantic import ValidationError

FIXTURES_DIR = Path(__file__).parent / "fixtures" / "chat"
ADMIN = {"X-Mock-Role": "admin"}


@pytest.mark.parametrize(
    "name,model",
    [
        ("thought_create", ThoughtCreate),
        ("thought_saved", ThoughtSaved),
        ("thought_list", ThoughtList),
        ("thought_today_out", TodayThoughtOut),
        ("thought_settings", ThoughtSettings),
    ],
)
def test_golden_fixture_round_trips(name, model) -> None:
    raw = json.loads((FIXTURES_DIR / f"{name}.json").read_text(encoding="utf-8"))
    assert model.model_validate(raw).model_dump(mode="json") == raw
    assert raw["contract_version"] == CONTRACTS_VERSION


@pytest.mark.parametrize("bad", [{"text": "   "}, {"text": "x" * 501}, {"source_language": "te"}])
def test_a_thought_is_english_non_blank_and_short(bad) -> None:
    with pytest.raises(ValidationError):
        ThoughtCreate.model_validate({"date": "2026-12-18", "text": "Be kind.", **bad})


@pytest.mark.parametrize("hour", [-1, 24, "7"])
def test_the_delivery_hour_is_a_real_hour(hour) -> None:
    with pytest.raises(ValidationError):
        ThoughtSettings.model_validate({"delivery_hour": hour})


@pytest.fixture
def client():
    mock_thoughts.reset()
    with TestClient(app) as test_client:
        yield test_client


def _save(client, text="Be kind."):
    body = {"date": mock_thoughts.today_date().isoformat(), "text": text}
    return client.post("/admin/thoughts", json=body, headers=ADMIN)


def _publish(client, thought_id):
    return client.post(f"/admin/thoughts/{thought_id}/publish", headers=ADMIN)


def test_an_elder_sees_nothing_until_the_thought_is_published(client) -> None:
    thought_id = _save(client).json()["thought"]["id"]
    assert client.get("/thoughts/today").json()["thought"] is None
    assert _publish(client, thought_id).status_code == 200
    today = client.get("/thoughts/today").json()["thought"]
    assert today["rendering"]["language"] == "te" and today["translated"] is True


def test_an_unavailable_language_gets_the_source_and_says_so(client) -> None:
    _publish(client, _save(client).json()["thought"]["id"])
    today = client.get("/thoughts/today", headers={"X-Mock-Language": "ta"}).json()["thought"]
    assert today["rendering"]["text"] == "Be kind." and today["translated"] is False


def test_saving_again_replaces_a_draft_but_never_a_published_thought(client) -> None:
    _save(client, "First.")
    second = _save(client, "Second.").json()["thought"]
    day = mock_thoughts.today_date().isoformat()
    listed = client.get(f"/admin/thoughts?from={day}&to={day}", headers=ADMIN).json()["items"]
    assert [t["text"] for t in listed] == ["Second."]
    first_publish = _publish(client, second["id"]).json()
    assert _publish(client, second["id"]).json() == first_publish
    assert _save(client, "Third.").status_code == 409


def test_the_delivery_hour_defaults_to_seven_and_is_per_person(client) -> None:
    assert client.get("/me/thought-settings").json()["delivery_hour"] == 7
    client.put("/me/thought-settings", json={"delivery_hour": 6})
    other = client.get("/me/thought-settings", headers={"X-Mock-User-Id": "ravi"})
    assert client.get("/me/thought-settings").json()["delivery_hour"] == 6
    assert other.json()["delivery_hour"] == 7


def test_only_an_admin_writes_or_publishes(client) -> None:
    assert (
        client.post("/admin/thoughts", json={"date": "2026-12-18", "text": "x"}).status_code == 403
    )
    assert client.post("/admin/thoughts/anything/publish").status_code == 403
