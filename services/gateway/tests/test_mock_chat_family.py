"""Setting an elder up from a family member's phone, in the mock chat gateway: what the family flow
and the people list are built against. The real routes follow these rules and status codes, so an app
written against the mock works there.

Not checked here, because the mock cannot show it: that the photo is really re-encoded (the mock
stores the bytes it is given), that the QR really encodes the claim URL (the mock's QR is a fixed
placeholder image), and the gateway's own database rules.
"""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from contracts.chat.admin_org import AdminUserCreated
from contracts.chat.circles import CircleKind
from contracts.chat.claims import ClaimRedeemedOut
from contracts.chat.family import FamilySetupOut
from contracts.chat.mock import admin_org as mock_admin
from contracts.chat.mock import app as mock_app
from contracts.chat.mock import claims as mock_claims
from contracts.chat.mock import family as mock_family
from contracts.chat.mock import people as mock_people
from contracts.chat.people import (
    MAX_PHOTO_UPLOAD_BYTES,
    PHOTO_LINK_MAX_AGE,
    PeopleList,
    PhotoOut,
)
from fastapi.testclient import TestClient

ADMIN = {"X-Mock-Role": "admin", "X-Mock-User-Id": "admin-1"}
MOD = {"X-Mock-Role": "moderator", "X-Mock-User-Id": "mod-1"}
MOD2 = {"X-Mock-Role": "moderator", "X-Mock-User-Id": "mod-2"}
PLAIN = {"X-Mock-User-Id": "elder-9"}  # signed in, no site role: an elder

JPEG = b"\xff\xd8\xff\xe0" + b"0" * 64
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64
WEBP = b"RIFF\x24\x00\x00\x00WEBPVP8 " + b"0" * 64


class _Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 25, 10, 0, tzinfo=UTC)

    def advance(self, **kwargs) -> None:
        self.now += timedelta(**kwargs)


@pytest.fixture
def clock(monkeypatch):
    clk = _Clock()
    monkeypatch.setattr(mock_family, "_now", lambda: clk.now)
    monkeypatch.setattr(mock_people, "_now", lambda: clk.now)
    return clk


@pytest.fixture
def client(clock):
    with TestClient(mock_app.app) as test_client:
        yield test_client
    mock_admin._users.clear()
    mock_admin._actions.clear()
    mock_claims.reset()
    mock_family.reset()
    mock_people.reset()
    mock_app._circles.clear()
    mock_app._memberships.clear()


def _circle(client, name="Evening group", kind=CircleKind.GROUP, members=("mod-1",)) -> str:
    circle_id = client.post("/circles", json={"name": name}).json()["id"]
    if kind is not CircleKind.GROUP:  # the mock's POST /circles does not read `kind`
        mock_app._circles[circle_id] = mock_app._circles[circle_id].model_copy(
            update={"kind": kind}
        )
    for user_id in members:
        client.post(f"/circles/{circle_id}/members", json={"user_id": user_id, "role": "member"})
    return circle_id


def _body(circle_ids, **over) -> dict:
    body = {
        "client_request_id": str(uuid.uuid4()),
        "name": "Lakshmi",
        "preferred_language": "te",
        "circle_ids": list(circle_ids),
        "photo_consent": True,
    }
    return {**body, **over}


def _setup(client, circle_ids, headers=MOD, **over):
    return client.post("/onboarding/family", headers=headers, json=_body(circle_ids, **over))


def _made(client, circle_ids, headers=MOD, **over) -> FamilySetupOut:
    resp = _setup(client, circle_ids, headers, **over)
    assert resp.status_code == 201, resp.text
    return FamilySetupOut.model_validate(resp.json())


def _elder_ids(client) -> set[str]:
    return {u["id"] for u in client.get("/admin/users", headers=ADMIN).json()["items"]}


# --- who may set someone up ----------------------------------------------------------------------


@pytest.mark.parametrize("headers", [MOD, ADMIN])
def test_a_moderator_or_an_admin_sets_an_elder_up_in_their_own_circle(client, headers) -> None:
    circle = _circle(client, members=("mod-1", "admin-1"))
    out = _made(client, [circle], headers)
    assert out.name == "Lakshmi" and out.circle_ids_joined == [circle]
    assert out.qr_png.startswith("data:image/png;base64,")
    member_ids = {m.user_id for m in mock_app._memberships[circle]}
    assert out.user_id in member_ids
    person = mock_admin._users[out.user_id]
    assert person.role.value == "elder" and person.preferred_language == "te"
    assert {m.role for m in mock_app._memberships[circle] if m.user_id == out.user_id} == {"member"}


@pytest.mark.parametrize("headers", [PLAIN, {}, {"X-Mock-Role": "elder", "X-Mock-User-Id": "e1"}])
def test_an_ordinary_signed_in_person_may_not(client, headers) -> None:
    """D3, as decided: circle membership is open to anyone (POST /circles/{id}/join), so it cannot be
    the test; the account's own role, which only an admin sets, is."""
    circle = _circle(client, members=("mod-1", "elder-9", "e1"))
    before = _elder_ids(client)
    assert _setup(client, [circle], headers).status_code == 403
    assert _elder_ids(client) == before


def test_a_circle_the_caller_is_not_in_is_refused_and_nothing_is_made(client) -> None:
    mine = _circle(client, members=("mod-1",))
    theirs = _circle(client, name="Someone else's", members=("mod-2",))
    resp = _setup(client, [mine, theirs])
    assert resp.status_code == 403
    assert _elder_ids(client) == set()
    assert all(m.user_id == "mod-1" for m in mock_app._memberships[mine])


def test_an_unknown_circle_is_the_same_403_as_one_that_is_not_yours(client) -> None:
    assert _setup(client, [str(uuid.uuid4())]).status_code == 403


def test_at_least_one_circle_must_be_a_group_circle(client) -> None:
    news = _circle(client, name="News", kind=CircleKind.ANNOUNCEMENT)
    assert _setup(client, [news]).status_code == 422
    group = _circle(client)
    assert _setup(client, [news, group]).status_code == 201


def test_a_bad_request_is_a_422_and_makes_nobody(client) -> None:
    circle = _circle(client)
    for bad in (
        _body([circle], name="   "),
        _body([circle], preferred_language="Telugu"),
        _body([]),
        _body([circle, circle]),
        _body([circle], photo_consent="yes"),
    ):
        assert client.post("/onboarding/family", headers=MOD, json=bad).status_code == 422
    assert _elder_ids(client) == set()


def test_five_setups_a_day_per_person_and_then_a_429(client, clock) -> None:
    circle = _circle(client, members=("mod-1", "mod-2"))
    assert mock_family.SETUPS_PER_DAY == 5
    for i in range(5):
        _made(client, [circle], name=f"Elder {i}")
    assert _setup(client, [circle], name="One too many").status_code == 429
    assert _setup(client, [circle], MOD2, name="A different person").status_code == 201
    clock.advance(days=1, minutes=1)
    assert _setup(client, [circle], name="Tomorrow").status_code == 201


# --- a retry is the same elder -------------------------------------------------------------------


def test_the_same_request_id_from_the_same_person_is_the_same_elder_with_a_fresh_code(
    client,
) -> None:
    circle = _circle(client)
    body = _body([circle])
    first = client.post("/onboarding/family", headers=MOD, json=body)
    again = client.post("/onboarding/family", headers=MOD, json=body)
    assert first.status_code == 201 and again.status_code == 200
    one, two = (
        FamilySetupOut.model_validate(first.json()),
        FamilySetupOut.model_validate(again.json()),
    )
    assert one.user_id == two.user_id and len(_elder_ids(client)) == 1
    assert one.claim_code != two.claim_code
    assert one.expires_at == two.expires_at  # a retry never gives more time
    assert client.post("/onboarding/claim", json={"claim_code": one.claim_code}).status_code == 410
    assert client.post("/onboarding/claim", json={"claim_code": two.claim_code}).status_code == 200


def test_the_same_request_id_from_another_person_is_a_new_elder(client) -> None:
    circle = _circle(client, members=("mod-1", "mod-2"))
    body = _body([circle])
    assert client.post("/onboarding/family", headers=MOD, json=body).status_code == 201
    assert client.post("/onboarding/family", headers=MOD2, json=body).status_code == 201
    assert len(_elder_ids(client)) == 2


# --- the claim: the elder's phone signs in with it ------------------------------------------------


def test_the_elders_phone_signs_in_with_the_code_end_to_end(client) -> None:
    out = _made(client, [_circle(client)], name="Kamala Devi", preferred_language="hi")
    resp = client.post("/onboarding/claim", json={"claim_code": out.claim_code})
    assert resp.status_code == 200
    signed_in = ClaimRedeemedOut.model_validate(resp.json())
    assert signed_in.user_id == out.user_id
    assert signed_in.display_name == "Kamala Devi" and signed_in.language == "hi"
    assert client.post("/onboarding/claim", json={"claim_code": out.claim_code}).status_code == 410


def test_a_new_qr_while_the_code_is_unused_replaces_it_and_never_extends_it(client) -> None:
    out = _made(client, [_circle(client)])
    resp = client.post(f"/onboarding/family/{out.user_id}/claim", headers=MOD)
    assert resp.status_code == 200
    fresh = FamilySetupOut.model_validate(resp.json())
    assert fresh.user_id == out.user_id and fresh.claim_code != out.claim_code
    assert fresh.expires_at == out.expires_at
    assert client.post("/onboarding/claim", json={"claim_code": out.claim_code}).status_code == 410


def test_once_the_elder_has_signed_in_nobody_can_mint_a_way_in(client) -> None:
    body = _body([_circle(client)])
    out = FamilySetupOut.model_validate(
        client.post("/onboarding/family", headers=MOD, json=body).json()
    )
    client.post("/onboarding/claim", json={"claim_code": out.claim_code})
    renew = client.post(f"/onboarding/family/{out.user_id}/claim", headers=MOD)
    assert renew.status_code == 409 and "admin" in renew.json()["detail"].lower()
    retry = client.post("/onboarding/family", headers=MOD, json=body)
    assert retry.status_code == 409  # the same request id after sign-in: no fresh code either
    assert mock_claims._claims and all(c.used for c in mock_claims._claims.values())


def test_an_expired_code_cannot_be_renewed_either(client, clock) -> None:
    out = _made(client, [_circle(client)])
    clock.advance(days=8)
    mock_claims._claims[out.claim_code].expires_at = clock.now - timedelta(seconds=1)
    assert client.post(f"/onboarding/family/{out.user_id}/claim", headers=MOD).status_code == 409


@pytest.mark.parametrize("signed_in_first", [True, False])
def test_once_an_admin_issues_a_new_code_the_family_can_do_nothing_with_it(
    client, signed_in_first
) -> None:
    circle_id = _circle(client)
    body = _body([circle_id])
    first = client.post("/onboarding/family", headers=MOD, json=body).json()
    if signed_in_first:
        client.post("/onboarding/claim", json={"claim_code": first["claim_code"]})
    issued = client.post(f"/admin/users/{first['user_id']}/claim", headers=ADMIN)
    assert issued.status_code == 201, issued.text

    base = f"/onboarding/family/{first['user_id']}"
    assert client.post(f"{base}/claim", headers=MOD).status_code == 409
    assert client.post("/onboarding/family", headers=MOD, json=body).status_code == 409
    assert client.put(f"{base}/photo", headers=MOD, content=JPEG).status_code == 409
    admins_code = {"claim_code": issued.json()["claim_code"]}
    assert client.post("/onboarding/claim", json=admins_code).status_code == 200


def test_a_demoted_moderator_can_no_longer_renew_the_code(client) -> None:
    out = _made(client, [_circle(client)])
    demoted = {"X-Mock-User-Id": MOD["X-Mock-User-Id"]}  # the same person, no site role now
    assert (
        client.post(f"/onboarding/family/{out.user_id}/claim", headers=demoted).status_code == 403
    )
    assert client.post("/onboarding/claim", json={"claim_code": out.claim_code}).status_code == 200


def test_a_demoted_moderator_can_no_longer_add_the_elders_photo(client) -> None:
    out = _made(client, [_circle(client)])
    demoted = {"X-Mock-User-Id": MOD["X-Mock-User-Id"]}  # the same person, no site role now
    resp = client.put(f"/onboarding/family/{out.user_id}/photo", headers=demoted, content=JPEG)
    assert resp.status_code == 403


def test_no_photo_once_the_elder_has_signed_in(client) -> None:
    """The real route has always refused this; the mock let it through."""
    first = _made(client, [_circle(client)])
    client.post("/onboarding/claim", json={"claim_code": first.claim_code})
    resp = client.put(f"/onboarding/family/{first.user_id}/photo", headers=MOD, content=JPEG)
    assert resp.status_code == 409


def test_only_the_person_who_set_the_elder_up_may_renew_or_add_a_photo(client) -> None:
    circle = _circle(client, members=("mod-1", "mod-2"))
    out = _made(client, [circle])
    for headers in (MOD2, ADMIN, PLAIN):
        assert (
            client.post(f"/onboarding/family/{out.user_id}/claim", headers=headers).status_code
            == 404
        )
        photo = client.put(f"/onboarding/family/{out.user_id}/photo", headers=headers, content=JPEG)
        assert photo.status_code == 404
    assert client.post(f"/onboarding/family/{uuid.uuid4()}/claim", headers=MOD).status_code == 404


# --- the photo ------------------------------------------------------------------------------------


def test_a_photo_is_added_after_the_account_exists(client) -> None:
    out = _made(client, [_circle(client)])
    resp = client.put(f"/onboarding/family/{out.user_id}/photo", headers=MOD, content=JPEG)
    assert resp.status_code == 200
    photo = PhotoOut.model_validate(resp.json())
    assert photo.photo_url.startswith("/people/photo/") and "?key=" in photo.photo_url
    got = client.get(photo.photo_url)
    assert got.status_code == 200 and got.headers["content-type"] == "image/jpeg"


@pytest.mark.parametrize("data", [JPEG, PNG, WEBP])
def test_jpeg_png_and_webp_are_accepted(client, data) -> None:
    out = _made(client, [_circle(client)])
    assert (
        client.put(f"/onboarding/family/{out.user_id}/photo", headers=MOD, content=data).status_code
        == 200
    )


def test_no_photo_without_the_consent_that_was_asked_for_at_setup(client) -> None:
    out = _made(client, [_circle(client)], photo_consent=False)
    resp = client.put(f"/onboarding/family/{out.user_id}/photo", headers=MOD, content=JPEG)
    assert resp.status_code == 409


def test_a_file_that_is_not_an_image_is_a_422_and_a_huge_one_a_413(client) -> None:
    out = _made(client, [_circle(client)])
    url = f"/onboarding/family/{out.user_id}/photo"
    assert client.put(url, headers=MOD, content=b"hello, this is not a picture").status_code == 422
    assert client.put(url, headers=MOD, content=b"").status_code == 422
    big = JPEG + b"0" * MAX_PHOTO_UPLOAD_BYTES
    assert client.put(url, headers=MOD, content=big).status_code == 413


def test_a_failed_photo_does_not_undo_the_setup(client) -> None:
    out = _made(client, [_circle(client)])
    client.put(f"/onboarding/family/{out.user_id}/photo", headers=MOD, content=b"nope")
    assert out.user_id in _elder_ids(client)
    assert client.post("/onboarding/claim", json={"claim_code": out.claim_code}).status_code == 200


def test_a_photo_link_stays_the_same_all_day_and_stops_working_within_48_hours(
    client, clock
) -> None:
    out = _made(client, [_circle(client)])
    url = f"/onboarding/family/{out.user_id}/photo"
    first = PhotoOut.model_validate(client.put(url, headers=MOD, content=JPEG).json())
    assert clock.now + timedelta(hours=24) <= first.expires_at <= clock.now + PHOTO_LINK_MAX_AGE
    clock.advance(hours=1)
    assert client.get(first.photo_url).status_code == 200
    clock.advance(hours=48)
    assert client.get(first.photo_url).status_code == 404


def test_a_wrong_missing_or_unknown_key_all_answer_the_same_404(client) -> None:
    out = _made(client, [_circle(client)])
    photo = PhotoOut.model_validate(
        client.put(f"/onboarding/family/{out.user_id}/photo", headers=MOD, content=JPEG).json()
    )
    path = photo.photo_url.split("?")[0]
    bad = [
        client.get(path),
        client.get(path, params={"key": "nope"}),
        client.get(f"/people/photo/{uuid.uuid4()}", params={"key": "x"}),
        client.get(path, params={"key": "1" * 5000 + ".x"}),
    ]
    assert [r.status_code for r in bad] == [404, 404, 404, 404]
    assert len({r.text for r in bad}) == 1, "the refusals read the same"


def test_my_own_photo_can_be_read_back(client) -> None:
    assert client.get("/me/photo", headers=PLAIN).status_code == 404
    put = PhotoOut.model_validate(client.put("/me/photo", headers=PLAIN, content=JPEG).json())
    got = client.get("/me/photo", headers=PLAIN)
    assert got.status_code == 200
    again = PhotoOut.model_validate(got.json())
    assert again.photo_url == put.photo_url and client.get(again.photo_url).status_code == 200
    assert client.get("/me/photo", headers={"X-Mock-User-Id": "someone-else"}).status_code == 404
    client.delete("/me/photo", headers=PLAIN)
    assert client.get("/me/photo", headers=PLAIN).status_code == 404


def test_my_own_photo_can_be_set_replaced_and_removed(client) -> None:
    first = PhotoOut.model_validate(client.put("/me/photo", headers=PLAIN, content=JPEG).json())
    second = PhotoOut.model_validate(client.put("/me/photo", headers=PLAIN, content=PNG).json())
    assert first.photo_url != second.photo_url
    assert client.get(first.photo_url).status_code == 404  # the replaced one is gone
    assert client.get(second.photo_url).status_code == 200
    assert client.delete("/me/photo", headers=PLAIN).status_code == 204
    assert client.get(second.photo_url).status_code == 404
    assert client.delete("/me/photo", headers=PLAIN).status_code == 204  # removing none is fine
    assert client.put("/me/photo", headers=PLAIN, content=b"text").status_code == 422


# --- who sees whom --------------------------------------------------------------------------------


def _person(client, name, circle_ids) -> str:
    resp = client.post(
        "/admin/users",
        headers=ADMIN,
        json={"name": name, "preferred_language": "te", "circle_ids": circle_ids},
    )
    return AdminUserCreated.model_validate(resp.json()).user.id


def test_you_see_yourself_and_people_who_share_a_group_circle_and_nobody_else(client) -> None:
    group = _circle(client, members=("mod-1",))
    news = _circle(client, name="News", kind=CircleKind.ANNOUNCEMENT, members=("mod-1",))
    sunita = _person(client, "Sunita", [group])
    ravi = _person(client, "Ravi", [news])  # shares only an announcement circle
    stranger = _person(client, "Stranger", [])
    resp = client.get("/people", headers=MOD)
    assert resp.status_code == 200
    people = PeopleList.model_validate(resp.json())
    ids = {p.id for p in people.items}
    assert "mod-1" in ids and sunita in ids
    assert ravi not in ids and stranger not in ids
    assert {p.name for p in people.items if p.id == sunita} == {"Sunita"}
    assert all(set(p.model_dump()) == {"id", "name", "photo_url"} for p in people.items)


def test_the_two_people_in_one_family_setup_see_each_other_with_no_circle_in_common(client) -> None:
    group = _circle(client, members=("mod-1",))
    out = _made(client, [group])
    mock_app._memberships[group] = [
        m for m in mock_app._memberships[group] if m.user_id != out.user_id
    ]
    assert out.user_id in {
        p.id for p in PeopleList.model_validate(client.get("/people", headers=MOD).json()).items
    }
    elder = {"X-Mock-User-Id": out.user_id}
    assert "mod-1" in {
        p.id for p in PeopleList.model_validate(client.get("/people", headers=elder).json()).items
    }


def test_the_list_carries_a_photo_link_only_for_people_who_have_a_photo(client) -> None:
    group = _circle(client, members=("mod-1",))
    with_photo = _made(client, [group])
    without = _made(client, [group], name="No photo")
    client.put(f"/onboarding/family/{with_photo.user_id}/photo", headers=MOD, content=JPEG)
    items = {
        p.id: p for p in PeopleList.model_validate(client.get("/people", headers=MOD).json()).items
    }
    assert (
        items[with_photo.user_id].photo_url
        and "/people/photo/" in items[with_photo.user_id].photo_url
    )
    assert items[without.user_id].photo_url is None
    assert client.get(items[with_photo.user_id].photo_url).status_code == 200


def test_an_unsigned_in_caller_is_refused_the_list_only_if_the_mock_says_so(client) -> None:
    """The mock has no sign-in of its own: every caller is somebody (X-Mock-User-Id, default
    mock-user-1). The real gateway answers 401 without a token; its routes' tests say so."""
    assert client.get("/people").status_code == 200


# --- the routes -----------------------------------------------------------------------------------


def test_the_mock_has_exactly_the_routes_the_contract_names(client) -> None:
    schema = mock_app.app.openapi()["paths"]  # routers are nested inside the app, so ask the schema
    paths = {(method.upper(), path) for path, item in schema.items() for method in item}
    for route in (
        ("POST", "/onboarding/family"),
        ("PUT", "/onboarding/family/{elder_id}/photo"),
        ("POST", "/onboarding/family/{elder_id}/claim"),
        ("GET", "/people"),
        ("GET", "/people/photo/{photo_id}"),
        ("GET", "/me/photo"),
        ("PUT", "/me/photo"),
        ("DELETE", "/me/photo"),
    ):
        assert route in paths, route
    # the older invite routes are not the mock's business and are untouched
    assert ("POST", "/onboarding/claim") in paths
