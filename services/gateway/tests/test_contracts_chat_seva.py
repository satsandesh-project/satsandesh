"""contracts/chat/seva.py and its mock: the Seva Board."""

import json
from pathlib import Path

import pytest
from contracts.chat import seva
from contracts.chat.common import CONTRACTS_VERSION
from contracts.chat.mock import seva as mock_seva
from contracts.chat.mock.app import app
from fastapi.testclient import TestClient
from pydantic import ValidationError

FIXTURES_DIR = Path(__file__).parent / "fixtures" / "chat"
ADMIN = {"X-Mock-Role": "admin", "X-Mock-User-Id": "site-admin"}
TIMES = {"starts_at": "2099-01-03T05:30:00Z", "ends_at": "2099-01-03T08:30:00Z"}
SHIFT = {**TIMES, "place": "Main hall", "capacity": 2}
TITLES = {"en": "Serving lunch"}

MODELS = {
    "sheet_create": seva.SevaSheetCreate,
    "sheet_patch": seva.SevaSheetPatch,
    "sheet_saved": seva.SevaSheetSaved,
    "sheet_list": seva.SevaSheetList,
    "shift_create": seva.SevaShiftCreate,
    "shift_patch": seva.SevaShiftPatch,
    "shift_saved": seva.SevaShiftSaved,
    "shift_list": seva.SevaShiftList,
    "cancel": seva.SevaCancel,
    "signup_create": seva.SevaSignupCreate,
    "signup_saved": seva.SevaSignupSaved,
    "attendee_list": seva.SevaAttendeeList,
    "elder_list": seva.SevaElderList,
}


def _as(user_id: str) -> dict[str, str]:
    return {"Authorization": "Bearer token", "X-Mock-User-Id": user_id}


@pytest.mark.parametrize("name", MODELS)
def test_golden_fixture_round_trips(name) -> None:
    raw = json.loads((FIXTURES_DIR / f"seva_{name}.json").read_text(encoding="utf-8"))
    assert MODELS[name].model_validate(raw).model_dump(mode="json") == raw
    assert raw["contract_version"] == CONTRACTS_VERSION


@pytest.mark.parametrize(
    "bad",
    [
        {"starts_at": "2099-01-03T05:30:00"},
        {"ends_at": TIMES["starts_at"]},
        {"place": "  "},
        {"capacity": 0},
        {"capacity": seva.MAX_SHIFT_CAPACITY + 1},
    ],
)
def test_a_bad_shift_is_refused(bad) -> None:
    with pytest.raises(ValidationError):
        seva.SevaShiftCreate.model_validate({**SHIFT, **bad})


def test_the_reminder_defaults_to_an_hour() -> None:
    assert seva.SevaShiftCreate.model_validate(SHIFT).reminder_minutes_before == 60


@pytest.mark.parametrize("titles", [{}, {"en": " "}, {"en-IN": "x"}])
def test_bad_titles_are_refused(titles) -> None:
    with pytest.raises(ValidationError):
        seva.SevaSheetCreate(titles=titles)


@pytest.mark.parametrize("model", [seva.SevaSheetPatch, seva.SevaShiftPatch])
@pytest.mark.parametrize("name", ["sheet_id", "circle_id"])
def test_what_is_fixed_cannot_be_patched(model, name) -> None:
    with pytest.raises(ValidationError, match="cannot be changed"):
        model.model_validate({name: "other"})


@pytest.fixture
def client():
    mock_seva.reset()
    with TestClient(app) as test_client:
        yield test_client


def _circle(client) -> str:
    """A circle with a coordinator ("lead", moderator) and a plain member ("meena")."""
    circle = client.post("/circles", json={"name": "Seva team"}).json()["id"]
    for user_id, role in (("lead", "moderator"), ("meena", "member")):
        body = {"user_id": user_id, "role": role}
        assert client.post(f"/circles/{circle}/members", json=body).status_code == 200
    return circle


def _sheet(client, circle_id=None, headers=ADMIN):
    body = {"titles": TITLES, "circle_id": circle_id}
    return client.post("/seva/sheets", json=body, headers=headers)


def _shift(client, circle_id=None, **changes) -> str:
    sheet = _sheet(client, circle_id).json()["sheet"]["id"]
    body = {**SHIFT, **changes}
    added = client.post(f"/seva/sheets/{sheet}/shifts", json=body, headers=ADMIN)
    assert added.status_code == 201
    return added.json()["shift"]["id"]


def _join(client, shift_id, user_id):
    return client.post(f"/seva/shifts/{shift_id}/signup", headers=_as(user_id))


def _coming(client, shift_id) -> list[str]:
    listed = client.get(f"/seva/shifts/{shift_id}/signups", headers=ADMIN)
    return [item["user_id"] for item in listed.json()["items"]]


def test_who_may_make_a_sheet(client) -> None:
    circle = _circle(client)
    assert _sheet(client, circle, _as("lead")).status_code == 201
    assert _sheet(client, circle, _as("meena")).status_code == 403
    assert _sheet(client, None, _as("lead")).status_code == 403
    assert _sheet(client, None, ADMIN).status_code == 201
    assert _sheet(client, "no-such-circle", ADMIN).status_code == 404
    assert _sheet(client, circle, {}).status_code == 401


def test_a_circle_sheet_is_hidden_from_outsiders(client) -> None:
    shift = _shift(client, _circle(client))
    assert _join(client, shift, "stranger").status_code == 404
    assert client.get("/seva/shifts", headers=_as("stranger")).json()["items"] == []
    assert len(client.get("/seva/shifts", headers=_as("meena")).json()["items"]) == 1
    signups = f"/seva/shifts/{shift}/signups"
    assert client.get(signups, headers=_as("meena")).status_code == 403
    assert client.get(signups, headers=_as("lead")).status_code == 200


def test_signing_up_twice_is_once_and_a_full_shift_refuses(client) -> None:
    shift = _shift(client)
    first = _join(client, shift, "asha").json()
    assert _join(client, shift, "ravi").status_code == 200
    assert _join(client, shift, "asha").json() == first
    full = _join(client, shift, "meena")
    assert (full.status_code, full.json()["detail"]) == (409, "The shift is full")
    assert _coming(client, shift) == ["asha", "ravi"]
    mine = client.get("/seva/shifts", headers=_as("asha")).json()["items"][0]
    assert (mine["places_left"], mine["signed_up"]) == (0, True)


def test_a_person_cancels_only_their_own_and_a_coordinator_any(client) -> None:
    shift = _shift(client, _circle(client))
    assert _join(client, shift, "meena").status_code == 200
    assert _join(client, shift, "lead").status_code == 200
    other = f"/seva/shifts/{shift}/signups/lead"
    assert client.delete(other, headers=_as("meena")).status_code == 403
    own = f"/seva/shifts/{shift}/signup"
    assert client.delete(own, headers=_as("meena")).status_code == 204
    assert client.delete(own, headers=_as("meena")).status_code == 204
    assert client.delete(other, headers=_as("lead")).status_code == 204
    assert _coming(client, shift) == []


def test_a_patch_keeps_the_shift_sound(client) -> None:
    shift = _shift(client)
    for user_id in ("asha", "ravi"):
        _join(client, shift, user_id)

    def patch(body):
        return client.patch(f"/seva/shifts/{shift}", json=body, headers=ADMIN)

    moved = patch({"starts_at": "2099-01-03T06:00:00Z", "capacity": 3})
    assert moved.json()["shift"]["capacity"] == 3
    assert patch({"capacity": 1}).status_code == 409
    assert patch({"starts_at": "2099-01-03T09:00:00Z"}).status_code == 422
    assert patch({"sheet_id": "other"}).status_code == 422
    assert patch({"circle_id": None}).status_code == 422


def test_a_started_shift_is_not_listed_as_upcoming(client) -> None:
    _shift(client, starts_at="2020-01-03T05:30:00Z", ends_at="2020-01-03T08:30:00Z")
    assert client.get("/seva/shifts", headers=_as("asha")).json()["items"] == []


PAST = {"starts_at": "2020-01-03T05:30:00Z", "ends_at": "2020-01-03T08:30:00Z"}


def _add(client, shift_id, user_id, by):
    body = {"user_id": user_id}
    return client.post(f"/seva/shifts/{shift_id}/signup", json=body, headers=by)


def _listed(client) -> list[str]:
    items = client.get("/seva/shifts", headers=_as("meena")).json()["items"]
    return [item["id"] for item in items]


def _refused(response) -> tuple[int, str]:
    return response.status_code, response.json()["detail"]


def test_a_started_shift_takes_no_new_signup_but_can_be_left(client) -> None:
    shift = _shift(client)
    first = _join(client, shift, "asha").json()
    assert client.patch(f"/seva/shifts/{shift}", json=PAST, headers=ADMIN).status_code == 200
    started = (409, "The shift has started")
    assert _refused(_join(client, shift, "ravi")) == started
    assert _refused(_add(client, shift, "ravi", ADMIN)) == started
    assert _join(client, shift, "asha").json() == first
    own = f"/seva/shifts/{shift}/signup"
    assert client.delete(own, headers=_as("asha")).status_code == 204
    assert _coming(client, shift) == []


def test_a_cancelled_shift_keeps_its_signups_and_takes_no_new_one(client) -> None:
    circle = _circle(client)
    shift = _shift(client, circle)
    first = _join(client, shift, "meena").json()
    cancel = f"/seva/shifts/{shift}/cancel"
    assert client.post(cancel, headers=_as("meena")).status_code == 403
    done = client.post(cancel, json={"reason": "Hall closed"}, headers=_as("lead"))
    assert done.json()["shift"]["cancelled"] is True
    assert client.post(cancel, headers=_as("lead")).json() == done.json()
    assert _listed(client) == []
    assert _refused(_join(client, shift, "lead")) == (409, "The shift is cancelled")
    assert _join(client, shift, "meena").json() == first
    sheet = done.json()["shift"]["sheet_id"]
    kept = client.get(f"/seva/sheets/{sheet}/shifts", headers=ADMIN).json()["items"]
    assert [(s["id"], s["cancelled"]) for s in kept] == [(shift, True)]
    assert _coming(client, shift) == ["meena"]
    own = f"/seva/shifts/{shift}/signup"
    assert client.delete(own, headers=_as("meena")).status_code == 204
    assert _coming(client, shift) == []


def test_a_cancelled_sheet_covers_its_shifts(client) -> None:
    circle = _circle(client)
    shift = _shift(client, circle)
    assert _join(client, shift, "meena").status_code == 200
    sheet = client.get("/seva/sheets", headers=ADMIN).json()["items"][0]["id"]
    cancel = f"/seva/sheets/{sheet}/cancel"
    assert client.post(cancel, headers=_as("meena")).status_code == 403
    assert client.post(cancel, headers=_as("lead")).json()["sheet"]["cancelled"] is True
    assert _listed(client) == []
    assert _refused(_join(client, shift, "lead")) == (409, "The shift is cancelled")
    kept = client.get("/seva/sheets", headers=_as("lead")).json()["items"]
    assert [(s["id"], s["cancelled"]) for s in kept] == [(sheet, True)]
    shifts = client.get(f"/seva/sheets/{sheet}/shifts", headers=ADMIN).json()["items"]
    assert [s["cancelled"] for s in shifts] == [False]
    assert _coming(client, shift) == ["meena"]


def test_only_a_coordinator_may_send_a_user_id(client) -> None:
    circle = _circle(client)
    shift = _shift(client, circle, capacity=1)
    assert _add(client, shift, "lead", _as("meena")).status_code == 403
    assert _add(client, shift, "meena", _as("meena")).status_code == 403
    assert _coming(client, shift) == []
    added = _add(client, shift, "meena", _as("lead"))
    assert added.json()["signup"]["user_id"] == "meena"
    assert _add(client, shift, "meena", ADMIN).json() == added.json()
    assert _refused(_add(client, shift, "lead", _as("lead"))) == (409, "The shift is full")
    assert _coming(client, shift) == ["meena"]


def test_capacity_counts_people_a_coordinator_added(client) -> None:
    shift = _shift(client)
    for user_id in ("asha", "ravi"):
        assert _add(client, shift, user_id, ADMIN).status_code == 200
    patched = client.patch(f"/seva/shifts/{shift}", json={"capacity": 1}, headers=ADMIN)
    assert patched.status_code == 409


def test_the_audit_names() -> None:
    assert seva.SEVA_AUDIT_ACTIONS == (
        "seva.sheet.create",
        "seva.sheet.patch",
        "seva.sheet.cancel",
        "seva.shift.create",
        "seva.shift.patch",
        "seva.shift.cancel",
        "seva.signup.coordinator_add",
        "seva.signup.coordinator_remove",
    )
