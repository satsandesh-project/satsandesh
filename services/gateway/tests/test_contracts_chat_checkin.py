"""contracts/chat/checkin.py and its mock: the well-being check-in and the japa counter."""

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from contracts.chat import checkin
from contracts.chat.common import CONTRACTS_VERSION
from contracts.chat.mock import checkin as mock_checkin
from contracts.chat.mock.app import app
from fastapi.testclient import TestClient
from pydantic import ValidationError

FIXTURES_DIR = Path(__file__).parent / "fixtures" / "chat"
ADMIN = {"X-Mock-Role": "admin", "X-Mock-User-Id": "site-admin"}
NO_YES = (409, "Choose a person who has said yes first")

MODELS = {
    "checkin_settings": checkin.CheckinSettings,
    "checkin_settings_patch": checkin.CheckinSettingsPatch,
    "checkin_day": checkin.CheckinDay,
    "checkin_contact_create": checkin.CheckinContactCreate,
    "checkin_contact_saved": checkin.CheckinContactSaved,
    "checkin_contact_list": checkin.CheckinContactList,
    "checkin_alert_saved": checkin.CheckinAlertSaved,
    "checkin_alert_list": checkin.CheckinAlertList,
    "japa_add": checkin.JapaAdd,
    "japa_day": checkin.JapaDay,
    "japa_summary": checkin.JapaSummary,
}


@pytest.mark.parametrize("name", MODELS)
def test_golden_fixture_round_trips(name) -> None:
    raw = json.loads((FIXTURES_DIR / f"{name}.json").read_text(encoding="utf-8"))
    assert MODELS[name].model_validate(raw).model_dump(mode="json") == raw
    assert raw["contract_version"] == CONTRACTS_VERSION


def test_the_check_in_is_off_by_default_with_an_eleven_o_clock_deadline() -> None:
    settings = checkin.CheckinSettings()
    assert (settings.enabled, settings.deadline_local_time) == (False, "11:00")


@pytest.mark.parametrize("bad", ["24:00", "9:00", "11:60", "11", "11:00:00"])
def test_a_bad_deadline_is_refused(bad) -> None:
    with pytest.raises(ValidationError):
        checkin.CheckinSettingsPatch(deadline_local_time=bad)


@pytest.mark.parametrize("count", [0, -1, checkin.MAX_JAPA_PER_REQUEST + 1, 1.5, "108", True])
def test_a_bad_japa_count_is_refused(count) -> None:
    with pytest.raises(ValidationError):
        checkin.JapaAdd(count=count)


def test_the_largest_japa_count_is_taken() -> None:
    assert checkin.JapaAdd(count=checkin.MAX_JAPA_PER_REQUEST).count == 1080


def test_no_payload_compares_one_person_with_another() -> None:
    models = [
        value
        for name, value in vars(checkin).items()
        if name.startswith(("Checkin", "Japa")) and hasattr(value, "model_json_schema")
    ]
    assert len(models) > 10
    schemas = json.dumps([m.model_json_schema() for m in models]).lower()
    for word in ("streak", "rank", "leaderboard", "compar"):
        assert word not in schemas


class Clock:
    def __init__(self) -> None:
        self.at = datetime(2027, 1, 6, 5, 0, tzinfo=UTC)  # a Wednesday

    def __call__(self) -> datetime:
        return self.at

    def set(self, day: int, hour: int = 5) -> None:
        self.at = datetime(2027, 1, day, hour, 0, tzinfo=UTC)


@pytest.fixture
def clock(monkeypatch):
    fake = Clock()
    monkeypatch.setattr(mock_checkin, "_now", fake)
    return fake


@pytest.fixture
def client(clock):
    mock_checkin.reset()
    with TestClient(app) as test_client:
        yield test_client


def _as(user_id: str) -> dict[str, str]:
    return {"Authorization": "Bearer token", "X-Mock-User-Id": user_id}


def _person(client, name: str) -> str:
    body = {"name": name, "preferred_language": "te"}
    made = client.post("/admin/users", json=body, headers=ADMIN)
    assert made.status_code in (200, 201), made.text
    body = made.json()
    return body.get("id") or body["user"]["id"]


def _name(client, elder: str, who: str):
    body = {"user_id": who}
    return client.post("/checkin/contacts", json=body, headers=_as(elder))


def _answer(client, contact_id: str, who: str, word: str = "accept"):
    return client.post(f"/checkin/contacts/{contact_id}/{word}", headers=_as(who))


def _chosen(client, elder: str, who: str) -> str:
    """`who` named by `elder`, and has said yes."""
    contact = _name(client, elder, who).json()["contact"]["id"]
    assert _answer(client, contact, who).status_code == 200
    return contact


def _patch(client, who: str, **body):
    return client.patch("/checkin/settings", json=body, headers=_as(who))


def _alerts(client, who: str) -> list[dict]:
    return client.get("/checkin/alerts", headers=_as(who)).json()["items"]


def _refused(response) -> tuple[int, str]:
    return response.status_code, response.json()["detail"]


def test_enabling_needs_a_contact_who_said_yes_and_disabling_always_works(client) -> None:
    elder, son = _person(client, "Lakshmi"), _person(client, "Ravi")
    assert _refused(_patch(client, elder, enabled=True)) == NO_YES
    contact = _name(client, elder, son).json()["contact"]["id"]
    assert _refused(_patch(client, elder, enabled=True)) == NO_YES
    _answer(client, contact, son, "decline")
    assert _refused(_patch(client, elder, enabled=True)) == NO_YES
    _answer(client, contact, son)
    assert _patch(client, elder, enabled=True).json()["enabled"] is True
    client.delete(f"/checkin/contacts/{contact}", headers=_as(son))
    assert _patch(client, elder, enabled=False).json()["enabled"] is False


def test_one_tap_counts_once_for_each_local_date(client, clock) -> None:
    elder = _as(_person(client, "Lakshmi"))
    empty = client.get("/checkin/today", headers=elder).json()
    assert (empty["checked_in"], empty["at"]) == (False, None)
    first = client.post("/checkin", headers=elder).json()
    clock.set(6, hour=20)
    assert client.post("/checkin", headers=elder).json() == first
    assert client.get("/checkin/today", headers=elder).json() == first
    clock.set(7)
    assert client.get("/checkin/today", headers=elder).json()["checked_in"] is False


def test_contacts_are_at_most_three_existing_other_people(client) -> None:
    elder = _person(client, "Lakshmi")
    others = [_person(client, f"Person {n}") for n in range(4)]
    assert _name(client, elder, elder).status_code == 422
    assert _name(client, elder, "nobody").status_code == 404
    made = [_name(client, elder, who) for who in others[:3]]
    assert [m.status_code for m in made] == [201, 201, 201]
    again = _name(client, elder, others[0])
    assert (again.status_code, again.json()) == (200, made[0].json())
    full = (409, "You can name at most 3 people")
    assert _refused(_name(client, elder, others[3])) == full
    first = made[0].json()["contact"]["id"]
    _answer(client, first, others[0], "decline")
    assert _name(client, elder, others[3]).status_code == 201
    assert _refused(_answer(client, first, others[0])) == full


def test_only_the_named_person_answers_and_either_side_removes(client) -> None:
    elder, son, other = (_person(client, n) for n in ("Lakshmi", "Ravi", "Sita"))
    contact = _name(client, elder, son).json()["contact"]
    assert contact["status"] == "pending"
    for who in (elder, other):
        for word in ("accept", "decline"):
            assert _answer(client, contact["id"], who, word).status_code == 403
    assert _answer(client, "no-such-id", son).status_code == 404
    url = f"/checkin/contacts/{contact['id']}"
    assert client.delete(url, headers=_as(other)).status_code == 403
    assert client.delete(url, headers=ADMIN).status_code == 403
    assert client.delete(url, headers=_as(elder)).status_code == 204
    assert client.delete(url, headers=_as(elder)).status_code == 404
    second = _chosen(client, elder, son)
    assert client.delete(f"/checkin/contacts/{second}", headers=_as(son)).status_code == 204
    listed = client.get("/checkin/contacts", headers=_as(son)).json()
    assert (listed["mine"], listed["naming_me"]) == ([], [])


def _watched(client):
    """An elder with the check-in on, one contact who said yes, one who has not answered."""
    elder, son, quiet = (_person(client, n) for n in ("Lakshmi", "Ravi", "Sita"))
    contact = _chosen(client, elder, son)
    _name(client, elder, quiet)
    _patch(client, elder, enabled=True)
    return elder, son, quiet, contact


def test_a_missed_check_in_alerts_accepted_contacts_once(client, clock) -> None:
    elder, son, quiet, _ = _watched(client)
    assert _alerts(client, son) == []  # before the deadline
    clock.set(6, hour=11)
    (alert,) = _alerts(client, son)
    assert (alert["elder_id"], alert["local_date"]) == (elder, "2027-01-06")
    assert alert["contact_ids"] == [son]
    clock.set(6, hour=23)
    assert _alerts(client, son) == [alert]
    assert _alerts(client, quiet) == _alerts(client, elder) == []
    clock.set(7, hour=12)
    assert [a["local_date"] for a in _alerts(client, son)] == ["2027-01-07", "2027-01-06"]


def test_no_alert_after_a_tap_or_while_disabled(client, clock) -> None:
    elder, son, _, _ = _watched(client)
    client.post("/checkin", headers=_as(elder))
    clock.set(6, hour=12)
    assert _alerts(client, son) == []
    clock.set(7, hour=12)
    _patch(client, elder, enabled=False)
    assert _alerts(client, son) == []


def test_only_a_notified_contact_acknowledges(client, clock) -> None:
    elder, son, quiet, _ = _watched(client)
    clock.set(6, hour=12)
    alert = _alerts(client, son)[0]["id"]
    url = f"/checkin/alerts/{alert}/acknowledge"
    for headers in (_as(elder), _as(quiet), ADMIN):
        assert client.post(url, headers=headers).status_code == 403
    done = client.post(url, headers=_as(son)).json()
    assert done["alert"]["acknowledged_by"] == [son]
    assert client.post(url, headers=_as(son)).json() == done
    missing = "/checkin/alerts/no-such-id/acknowledge"
    assert client.post(missing, headers=_as(son)).status_code == 404


@pytest.mark.parametrize("how", ["removed", "declined"])
def test_a_contact_who_left_sees_no_alert(client, clock, how) -> None:
    _, son, _, contact = _watched(client)
    clock.set(6, hour=12)
    alert = _alerts(client, son)[0]["id"]
    if how == "removed":
        client.delete(f"/checkin/contacts/{contact}", headers=_as(son))
    else:
        _answer(client, contact, son, "decline")
    assert _alerts(client, son) == []
    url = f"/checkin/alerts/{alert}/acknowledge"
    assert client.post(url, headers=_as(son)).status_code == 403
    clock.set(7, hour=12)
    assert _alerts(client, son) == []


def test_japa_adds_up_by_day_week_and_all_time(client, clock) -> None:
    me = _as(_person(client, "Lakshmi"))

    def add(count):
        return client.post("/japa", json={"count": count}, headers=me)

    clock.set(3)  # Sunday, the week before
    add(1000)
    clock.set(4)  # Monday
    add(100)
    clock.set(6)
    add(8)
    assert add(100).json() == {
        "contract_version": CONTRACTS_VERSION,
        "local_date": "2027-01-06",
        "count": 108,
    }
    assert client.get("/japa/today", headers=me).json()["count"] == 108
    summary = client.get("/japa/summary", headers=me).json()
    assert (summary["today"], summary["this_week"], summary["all_time"]) == (108, 208, 1208)
    assert add(0).status_code == 422


def test_nobody_else_reads_a_count_or_a_check_in(client) -> None:
    elder, son, _, _ = _watched(client)
    client.post("/japa", json={"count": 108}, headers=_as(elder))
    client.post("/checkin", headers=_as(elder))
    for headers in (_as(son), ADMIN):
        assert client.get("/japa/today", headers=headers).json()["count"] == 0
        assert client.get("/japa/summary", headers=headers).json()["all_time"] == 0
        assert client.get("/checkin/today", headers=headers).json()["checked_in"] is False


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("get", "/checkin/settings"),
        ("post", "/checkin"),
        ("get", "/checkin/today"),
        ("get", "/checkin/contacts"),
        ("get", "/checkin/alerts"),
        ("get", "/japa/today"),
        ("get", "/japa/summary"),
    ],
)
def test_every_route_needs_a_sign_in(client, method, path) -> None:
    assert getattr(client, method)(path).status_code == 401
