"""contracts/chat/invites.py and its mock: circle invite codes (issue #198)."""

import json
from datetime import timedelta
from pathlib import Path

import pytest
from contracts.chat.common import CONTRACTS_VERSION
from contracts.chat.invites import (
    CircleInviteCreate,
    CircleInviteCreated,
    CircleInviteList,
    CircleInviteRedeemIn,
)
from contracts.chat.mock import admin_org as mock_admin
from contracts.chat.mock import app as mock_app
from contracts.chat.mock import invites as mock_invites
from fastapi.testclient import TestClient
from pydantic import ValidationError

FIXTURES_DIR = Path(__file__).parent / "fixtures" / "chat"
ADMIN = {"X-Mock-Role": "admin"}


@pytest.mark.parametrize(
    "name,model",
    [
        ("circle_invite_create", CircleInviteCreate),
        ("circle_invite_created", CircleInviteCreated),
        ("circle_invite_list", CircleInviteList),
        ("circle_invite_redeem_in", CircleInviteRedeemIn),
    ],
)
def test_golden_fixture_round_trips(name, model) -> None:
    raw = json.loads((FIXTURES_DIR / f"{name}.json").read_text(encoding="utf-8"))
    assert model.model_validate(raw).model_dump(mode="json") == raw
    assert raw["contract_version"] == CONTRACTS_VERSION


@pytest.mark.parametrize(
    "bad", [{"expires_in_days": 0}, {"expires_in_days": 31}, {"max_uses": 0}, {"max_uses": 101}]
)
def test_limits_are_enforced(bad) -> None:
    with pytest.raises(ValidationError):
        CircleInviteCreate.model_validate(bad)


@pytest.fixture
def client():
    mock_invites.reset()
    with TestClient(mock_app.app) as test_client:
        yield test_client
    # the mock's stores are shared by every test in the run
    mock_admin._actions.clear()
    mock_app._circles.clear()
    mock_app._memberships.clear()


def _circle(client) -> str:
    made = client.post("/admin/circles", json={"name": "Invite test"}, headers=ADMIN)
    return made.json()["id"]


def _issue(client, circle_id, **body) -> dict:
    made = client.post(f"/admin/circles/{circle_id}/invites", json=body, headers=ADMIN)
    assert made.status_code == 201
    return made.json()


def _redeem(client, code, user):
    return client.post(
        "/circles/invites/redeem", json={"invite_code": code}, headers={"X-Mock-User-Id": user}
    )


def test_a_single_use_code_admits_one_person_as_a_member(client) -> None:
    code = _issue(client, _circle(client))["invite_code"]
    first = _redeem(client, code, "asha")
    assert first.status_code == 200 and first.json()["role"] == "member"
    assert _redeem(client, code, "ravi").status_code == 410


def test_a_member_redeeming_again_keeps_the_membership_and_spends_nothing(client) -> None:
    circle_id = _circle(client)
    code = _issue(client, circle_id, max_uses=2)["invite_code"]
    first = _redeem(client, code, "asha").json()
    assert _redeem(client, code, "asha").json() == first
    assert _redeem(client, code, "ravi").status_code == 200


def test_revoked_expired_and_unknown_codes_answer_alike(client) -> None:
    circle_id = _circle(client)
    revoked = _issue(client, circle_id)
    url = f"/admin/circles/{circle_id}/invites/{revoked['invite']['id']}"
    assert client.delete(url, headers=ADMIN).status_code == 204
    expired = _issue(client, circle_id)["invite_code"]
    mock_invites._by_code[expired].expires_at -= timedelta(days=8)
    answers = [_redeem(client, c, "asha") for c in (revoked["invite_code"], expired, "x" * 43)]
    assert {(a.status_code, a.json()["detail"]) for a in answers} == {(410, mock_invites.GONE)}


def test_the_list_is_newest_first_and_never_shows_a_code(client) -> None:
    circle_id = _circle(client)
    ids = [_issue(client, circle_id)["invite"]["id"] for _ in range(2)]
    listed = client.get(f"/admin/circles/{circle_id}/invites", headers=ADMIN)
    assert [i["id"] for i in listed.json()["items"]] == ids[::-1]
    assert "invite_code" not in listed.text


def test_only_an_admin_issues_lists_or_revokes(client) -> None:
    url = f"/admin/circles/{_circle(client)}/invites"
    assert client.post(url, json={}).status_code == 403
    assert client.get(url).status_code == 403
    assert client.delete(f"{url}/anything").status_code == 403
