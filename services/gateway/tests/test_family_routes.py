"""The family routes (app/family.py): `POST /onboarding/family` and its photo and claim routes,
`PUT/DELETE /me/photo`, `GET /people`, `GET /people/photo/{id}?key=`.

What must hold, each a test below:
- only a moderator or admin sets someone up, only in circles they are in, and a refused request stores
  NOTHING (403 for any circle that is not theirs, however it is not theirs; 422 for a language the
  pipeline cannot render, no group circle, or an Origin the gateway does not trust; 429 over the limit);
- the QR encodes `<origin>/claim#claim=<code>` where the origin is the request's own Origin header and
  only if it is one of CORS_ORIGINS: a link is never built from an unchecked header;
- the code is in the response body only: `Cache-Control: no-store`, and in no log line;
- a retry is the same elder (200), including at the daily limit; once the elder has signed in it is a 409;
- the photo routes answer 404 to anyone but the person who set the elder up;
- `/people` lists people who share a GROUP circle with me, plus my family-setup partner, never me, no
  duplicates, sorted by name, in a constant number of queries, never anyone still called "Test Elder";
- a photo link's key is the whole permission: bad, expired and unknown all answer the same 404.
End to end at the bottom: family setup -> photo -> /onboarding/claim -> /people as the elder.
"""

import asyncio
import io
import logging
import re
import time
import uuid
from datetime import UTC, datetime, timedelta

import pytest
import qrcode
from contracts.chat.claims import ClaimRedeemedOut
from contracts.chat.family import FamilySetupOut
from contracts.chat.people import PeopleList, PhotoOut
from PIL import Image
from sqlalchemy import event, func, select

from app import photos
from app.config import get_settings
from app.db.claims import MemberClaim
from app.db.family import FamilySetup
from app.db.models import Circle, Membership
from app.db.models import User as DbUser
from app.tokens import issue_token

ORIGIN = "https://elders.example"


@pytest.fixture(autouse=True)
def _settings(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "CORS_ORIGINS", [ORIGIN, "https://other.example/"])
    monkeypatch.setattr(settings, "FAMILY_SETUPS_PER_DAY", 5)
    monkeypatch.setattr(settings, "PHOTO_MAX_UPLOAD_BYTES", 2 * 1024 * 1024)
    yield


def _user(db_session, name="Ravi", role="moderator", language="en"):
    user = DbUser(name=name, preferred_language=language, role=role)
    db_session.add(user)
    db_session.commit()
    return user


def _circle(db_session, creator, members=(), name="Evening group", kind="group"):
    circle = Circle(name=name, kind=kind, created_by=creator.id)
    db_session.add(circle)
    db_session.flush()
    for user in members:
        db_session.add(Membership(circle_id=circle.id, user_id=user.id, role="member"))
    db_session.commit()
    return circle


def _as(user, origin=ORIGIN):
    headers = {"Authorization": f"Bearer {issue_token(user.id)}"}
    if origin is not None:
        headers["Origin"] = origin
    return headers


def _body(circles, **over):
    body = {
        "client_request_id": str(uuid.uuid4()),
        "name": "Lakshmi",
        "preferred_language": "te",
        "circle_ids": [str(c.id) if hasattr(c, "id") else str(c) for c in circles],
        "photo_consent": True,
    }
    return {**body, **over}


def _setup(client, user, circles, origin=ORIGIN, **over):
    return client.post("/onboarding/family", headers=_as(user, origin), json=_body(circles, **over))


def _made(client, user, circles, **over) -> FamilySetupOut:
    resp = _setup(client, user, circles, **over)
    assert resp.status_code == 201, resp.text
    return FamilySetupOut.model_validate(resp.json())


def _jpeg(color=(200, 30, 30), size=(640, 480)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="JPEG")
    return buf.getvalue()


def _counts(db_session):
    return tuple(
        db_session.scalar(select(func.count()).select_from(model))
        for model in (DbUser, Membership, FamilySetup, MemberClaim)
    )


@pytest.fixture
def mod(db_session):
    return _user(db_session, "Ravi", "moderator")


@pytest.fixture
def group(db_session, mod):
    return _circle(db_session, mod, [mod])


def test_the_two_new_settings_have_their_defaults():
    from app.config import Settings

    assert Settings.model_fields["FAMILY_SETUPS_PER_DAY"].default == 5
    assert Settings.model_fields["PHOTO_MAX_UPLOAD_BYTES"].default == 2 * 1024 * 1024


# --- who may, and nothing stored when refused ---------------------------------------------------


@pytest.mark.parametrize("role", ["moderator", "admin"])
def test_a_moderator_or_admin_sets_an_elder_up_in_their_own_circles(
    client, db_session, group, role
):
    person = _user(db_session, f"Person {role}", role)
    db_session.add(Membership(circle_id=group.id, user_id=person.id, role="member"))
    news = _circle(db_session, person, [person], "News", kind="announcement")
    db_session.commit()

    resp = _setup(client, person, [group, news])

    assert resp.status_code == 201, resp.text
    out = FamilySetupOut.model_validate(resp.json())
    assert out.name == "Lakshmi" and out.circle_ids_joined == [str(group.id), str(news.id)]
    elder = db_session.get(DbUser, uuid.UUID(out.user_id))
    assert (elder.role, elder.preferred_language, elder.photo) == ("elder", "te", None)
    joined = db_session.execute(
        select(Membership.circle_id, Membership.role).where(Membership.user_id == elder.id)
    ).all()
    assert sorted(joined) == sorted([(group.id, "member"), (news.id, "member")])
    row = db_session.get(FamilySetup, elder.id)
    assert row.set_up_by == person.id and row.photo_consent_at is not None


@pytest.mark.parametrize("role", ["elder"])
def test_an_ordinary_signed_in_person_may_not_even_in_their_own_circle(
    client, db_session, mod, group, role
):
    plain = _user(db_session, "Plain", role)
    db_session.add(Membership(circle_id=group.id, user_id=plain.id, role="member"))
    db_session.commit()
    before = _counts(db_session)
    assert _setup(client, plain, [group]).status_code == 403
    assert _counts(db_session) == before


def _as_the_elder_app_does(user, origin=ORIGIN):
    """The elder app's own sign-in: the person's id IS its token (no signed token), the legacy mode."""
    return {"Authorization": f"Bearer {user.id}", "Origin": origin}


def test_the_elder_app_signs_in_with_its_own_id_and_the_database_role_decides(
    client, db_session, mod, group
):
    """In legacy sign-in mode app/auth.py builds the caller as role "elder" whatever the row says. A
    moderator using the elder app must still pass: the role is read from `users.role`."""
    resp = client.post(
        "/onboarding/family", headers=_as_the_elder_app_does(mod), json=_body([group])
    )
    assert resp.status_code == 201, resp.text
    assert db_session.get(FamilySetup, uuid.UUID(resp.json()["user_id"])).set_up_by == mod.id


def test_the_elder_app_with_an_elders_id_is_still_a_403_and_stores_nothing(
    client, db_session, group
):
    plain = _user(db_session, "Plain", "elder")
    db_session.add(Membership(circle_id=group.id, user_id=plain.id, role="member"))
    db_session.commit()
    before = _counts(db_session)
    resp = client.post(
        "/onboarding/family", headers=_as_the_elder_app_does(plain), json=_body([group])
    )
    assert resp.status_code == 403
    assert _counts(db_session) == before


def test_no_sign_in_is_a_401(client, group):
    resp = client.post("/onboarding/family", headers={"Origin": ORIGIN}, json=_body([group]))
    assert resp.status_code in (401, 403)


def test_a_circle_that_is_not_mine_is_a_403_and_nothing_is_stored(client, db_session, mod, group):
    other = _user(db_session, "Other", "moderator")
    theirs = _circle(db_session, other, [other], "Theirs")
    before = _counts(db_session)
    assert _setup(client, mod, [group, theirs]).status_code == 403
    assert _counts(db_session) == before


def test_a_circle_that_does_not_exist_is_the_same_403(client, db_session, mod, group):
    before = _counts(db_session)
    resp = _setup(client, mod, [group, uuid.uuid4()])
    assert resp.status_code == 403
    assert _counts(db_session) == before


def test_a_moderator_who_is_in_no_circle_is_a_403(client, db_session, mod):
    other = _user(db_session, "Other", "moderator")
    theirs = _circle(db_session, other, [other])
    before = _counts(db_session)
    assert _setup(client, mod, [theirs]).status_code == 403
    assert _counts(db_session) == before


def test_a_language_the_pipeline_cannot_render_is_a_422(client, db_session, mod, group):
    before = _counts(db_session)
    resp = _setup(client, mod, [group], preferred_language="ta")  # well-formed, not rendered
    assert resp.status_code == 422
    assert _counts(db_session) == before


def test_only_announcement_circles_is_a_422(client, db_session, mod):
    news = _circle(db_session, mod, [mod], "News", kind="announcement")
    before = _counts(db_session)
    assert _setup(client, mod, [news]).status_code == 422
    assert _counts(db_session) == before


def test_over_the_daily_limit_is_a_429_and_a_retry_still_gets_through(
    client, db_session, mod, group, monkeypatch
):
    monkeypatch.setattr(get_settings(), "FAMILY_SETUPS_PER_DAY", 2)
    first = _body([group], name="One")
    assert client.post("/onboarding/family", headers=_as(mod), json=first).status_code == 201
    assert _setup(client, mod, [group], name="Two").status_code == 201
    before = _counts(db_session)
    assert _setup(client, mod, [group], name="Three").status_code == 429
    assert _counts(db_session) == before

    again = client.post("/onboarding/family", headers=_as(mod), json=first)
    assert again.status_code == 200, "a double tap is not a third person"


def test_the_limit_counts_per_person_and_per_rolling_day(
    client, db_session, mod, group, monkeypatch
):
    monkeypatch.setattr(get_settings(), "FAMILY_SETUPS_PER_DAY", 1)
    other = _user(db_session, "Other", "moderator")
    db_session.add(Membership(circle_id=group.id, user_id=other.id, role="member"))
    db_session.commit()
    _made(client, mod, [group], name="One")
    assert _setup(client, mod, [group], name="Two").status_code == 429
    assert _setup(client, other, [group], name="Another person's").status_code == 201
    old = datetime.now(UTC) - timedelta(days=1, minutes=1)
    for row in db_session.scalars(select(FamilySetup).where(FamilySetup.set_up_by == mod.id)):
        row.created_at = old
    db_session.commit()
    assert _setup(client, mod, [group], name="Tomorrow").status_code == 201


# --- the origin, the QR, the code ----------------------------------------------------------------


def test_the_qr_encodes_the_claim_link_built_from_the_checked_origin(
    client, mod, group, monkeypatch
):
    seen = []
    real = qrcode.make

    def spy(data, *args, **kwargs):
        seen.append(data)
        return real(data, *args, **kwargs)

    monkeypatch.setattr(qrcode, "make", spy)
    out = _made(client, mod, [group])

    assert seen == [f"{ORIGIN}/claim#claim={out.claim_code}"]
    assert out.qr_png.startswith("data:image/png;base64,")
    import base64

    png = base64.b64decode(out.qr_png.split(",", 1)[1])
    assert png[:8] == b"\x89PNG\r\n\x1a\n" and Image.open(io.BytesIO(png)).size[0] > 100


def test_an_origin_with_a_trailing_slash_in_the_list_matches_without_one(
    client, mod, group, monkeypatch
):
    seen = []
    real = qrcode.make
    monkeypatch.setattr(qrcode, "make", lambda d, *a, **k: (seen.append(d), real(d, *a, **k))[1])
    out = client.post(
        "/onboarding/family", headers=_as(mod, "https://other.example"), json=_body([group])
    )
    assert out.status_code == 201
    assert seen[0].startswith("https://other.example/claim#claim=")


@pytest.mark.parametrize(
    "origin",
    [
        None,
        "",
        "null",
        "https://evil.example",
        "http://elders.example",  # the scheme matters
        "https://elders.example.evil.example",
        "https://elders.example@evil.example",
        "https://ELDERS.example:8443",
        "https://elders.example/claim",  # an Origin never has a path
    ],
)
def test_an_origin_the_gateway_does_not_trust_is_a_422_and_nothing_is_stored(
    client, db_session, mod, group, origin
):
    before = _counts(db_session)
    assert _setup(client, mod, [group], origin=origin).status_code == 422
    assert _counts(db_session) == before


def test_the_response_is_no_store_and_the_code_is_in_no_log_line(client, mod, group, caplog):
    with caplog.at_level(logging.DEBUG):
        resp = _setup(client, mod, [group])
    assert resp.status_code == 201
    assert resp.headers["Cache-Control"] == "no-store"
    code = resp.json()["claim_code"]
    assert code not in caplog.text
    assert code not in str(dict(resp.headers))
    with caplog.at_level(logging.DEBUG):
        again = client.post(
            "/onboarding/family",
            headers=_as(mod),
            json=_body([group], client_request_id=str(uuid.uuid4())),
        )
    assert again.headers["Cache-Control"] == "no-store"
    assert again.json()["claim_code"] not in caplog.text


# --- "Test Elder" --------------------------------------------------------------------------------


def test_my_name_replaces_the_placeholder_name_on_my_own_row(client, db_session, group):
    me = _user(db_session, "Test Elder", "moderator")
    db_session.add(Membership(circle_id=group.id, user_id=me.id, role="member"))
    db_session.commit()
    _made(client, me, [group], my_name="Ravi Kumar")
    db_session.expire_all()
    assert db_session.get(DbUser, me.id).name == "Ravi Kumar"


def test_a_real_name_is_never_overwritten(client, db_session, mod, group):
    _made(client, mod, [group], my_name="Someone Else")
    db_session.expire_all()
    assert db_session.get(DbUser, mod.id).name == "Ravi"


def test_the_placeholder_stays_when_no_name_was_sent(client, db_session, group):
    me = _user(db_session, "Test Elder", "moderator")
    db_session.add(Membership(circle_id=group.id, user_id=me.id, role="member"))
    db_session.commit()
    _made(client, me, [group])
    db_session.expire_all()
    assert db_session.get(DbUser, me.id).name == "Test Elder"


# --- a retry, and what the claim does ------------------------------------------------------------


def test_a_retry_is_the_same_elder_with_a_fresh_code_and_the_old_one_stops_working(
    client, db_session, mod, group
):
    body = _body([group])
    first = client.post("/onboarding/family", headers=_as(mod), json=body)
    again = client.post("/onboarding/family", headers=_as(mod), json=body)
    assert (first.status_code, again.status_code) == (201, 200)
    one, two = first.json(), again.json()
    assert one["user_id"] == two["user_id"] and one["claim_code"] != two["claim_code"]
    # the same moment, however the database's time zone writes it
    assert datetime.fromisoformat(one["expires_at"]) == datetime.fromisoformat(two["expires_at"])
    assert (
        client.post("/onboarding/claim", json={"claim_code": one["claim_code"]}).status_code == 410
    )
    assert (
        client.post("/onboarding/claim", json={"claim_code": two["claim_code"]}).status_code == 200
    )


def test_after_the_elder_has_signed_in_a_retry_is_a_409_ask_an_admin(
    client, db_session, mod, group
):
    body = _body([group])
    first = client.post("/onboarding/family", headers=_as(mod), json=body).json()
    client.post("/onboarding/claim", json={"claim_code": first["claim_code"]})
    before = _counts(db_session)
    resp = client.post("/onboarding/family", headers=_as(mod), json=body)
    assert resp.status_code == 409 and "admin" in resp.json()["detail"].lower()
    assert _counts(db_session) == before


def test_a_new_qr_replaces_the_code_and_never_extends_it(client, mod, group):
    out = _made(client, mod, [group])
    resp = client.post(f"/onboarding/family/{out.user_id}/claim", headers=_as(mod))
    assert resp.status_code == 200 and resp.headers["Cache-Control"] == "no-store"
    fresh = FamilySetupOut.model_validate(resp.json())
    assert fresh.claim_code != out.claim_code and fresh.expires_at == out.expires_at
    assert fresh.qr_png != out.qr_png
    assert client.post("/onboarding/claim", json={"claim_code": out.claim_code}).status_code == 410
    assert (
        client.post("/onboarding/claim", json={"claim_code": fresh.claim_code}).status_code == 200
    )


def test_a_new_qr_needs_a_trusted_origin_too(client, mod, group):
    out = _made(client, mod, [group])
    resp = client.post(
        f"/onboarding/family/{out.user_id}/claim", headers=_as(mod, "https://evil.example")
    )
    assert resp.status_code == 422
    assert client.post("/onboarding/claim", json={"claim_code": out.claim_code}).status_code == 200


def test_a_new_qr_after_sign_in_is_a_409(client, mod, group):
    out = _made(client, mod, [group])
    client.post("/onboarding/claim", json={"claim_code": out.claim_code})
    resp = client.post(f"/onboarding/family/{out.user_id}/claim", headers=_as(mod))
    assert resp.status_code == 409 and "admin" in resp.json()["detail"].lower()


def test_only_the_person_who_set_the_elder_up_may_renew_or_add_a_photo(
    client, db_session, mod, group
):
    out = _made(client, mod, [group])
    stranger = _user(db_session, "Stranger", "admin")
    elder = db_session.get(DbUser, uuid.UUID(out.user_id))
    for who in (stranger, elder):
        assert (
            client.post(f"/onboarding/family/{out.user_id}/claim", headers=_as(who)).status_code
            == 404
        )
        resp = client.put(
            f"/onboarding/family/{out.user_id}/photo", headers=_as(who), content=_jpeg()
        )
        assert resp.status_code == 404
    for unknown in (uuid.uuid4(), "not-a-uuid"):
        assert (
            client.post(f"/onboarding/family/{unknown}/claim", headers=_as(mod)).status_code == 404
        )
        assert (
            client.put(
                f"/onboarding/family/{unknown}/photo", headers=_as(mod), content=_jpeg()
            ).status_code
            == 404
        )


@pytest.mark.parametrize("signed_in_first", [True, False])
def test_once_an_admin_issues_a_new_code_the_family_can_do_nothing_with_it(
    client, db_session, mod, group, signed_in_first
):
    """The elder's new phone: the admin's code is for them, not for whoever set them up."""
    body = _body([group])
    first = client.post("/onboarding/family", headers=_as(mod), json=body).json()
    if signed_in_first:
        client.post("/onboarding/claim", json={"claim_code": first["claim_code"]})
    admin = _user(db_session, "Admin", "admin")
    issued = client.post(f"/admin/users/{first['user_id']}/claim", headers=_as(admin))
    assert issued.status_code == 201, issued.text

    base = f"/onboarding/family/{first['user_id']}"
    assert client.post(f"{base}/claim", headers=_as(mod)).status_code == 409
    assert client.post("/onboarding/family", headers=_as(mod), json=body).status_code == 409
    assert client.put(f"{base}/photo", headers=_as(mod), content=_jpeg()).status_code == 409
    db_session.expire_all()
    assert db_session.get(DbUser, uuid.UUID(first["user_id"])).photo is None
    admins_code = {"claim_code": issued.json()["claim_code"]}
    assert client.post("/onboarding/claim", json=admins_code).status_code == 200


# --- the elder's photo ---------------------------------------------------------------------------


def test_the_setter_adds_the_elders_photo_and_anyone_with_the_link_can_fetch_it(
    client, db_session, mod, group
):
    out = _made(client, mod, [group])
    resp = client.put(f"/onboarding/family/{out.user_id}/photo", headers=_as(mod), content=_jpeg())
    assert resp.status_code == 200, resp.text
    photo = PhotoOut.model_validate(resp.json())
    db_session.expire_all()
    stored_id = db_session.get(DbUser, uuid.UUID(out.user_id)).photo
    assert re.fullmatch(r"[0-9a-f-]{36}", stored_id) and stored_id in photo.photo_url

    got = client.get(photo.photo_url)  # no Authorization at all
    assert got.status_code == 200 and got.headers["Content-Type"] == "image/jpeg"
    assert got.headers["Cache-Control"].startswith("private")
    assert got.headers["X-Content-Type-Options"] == "nosniff"
    assert Image.open(io.BytesIO(got.content)).size == (512, 512)


def test_no_photo_without_the_consent_given_at_setup(client, mod, group):
    out = _made(client, mod, [group], photo_consent=False)
    resp = client.put(f"/onboarding/family/{out.user_id}/photo", headers=_as(mod), content=_jpeg())
    assert resp.status_code == 409


def test_no_photo_once_the_elder_has_signed_in(client, mod, group):
    out = _made(client, mod, [group])
    client.post("/onboarding/claim", json={"claim_code": out.claim_code})
    resp = client.put(f"/onboarding/family/{out.user_id}/photo", headers=_as(mod), content=_jpeg())
    assert resp.status_code == 409


def test_a_bad_upload_is_a_422_or_413_and_the_setup_survives(client, db_session, mod, group):
    out = _made(client, mod, [group])
    url = f"/onboarding/family/{out.user_id}/photo"
    assert client.put(url, headers=_as(mod), content=b"a text file renamed .jpg").status_code == 422
    assert client.put(url, headers=_as(mod), content=b"").status_code == 422
    big = b"\xff\xd8\xff" + b"0" * (2 * 1024 * 1024)
    assert client.put(url, headers=_as(mod), content=big).status_code == 413
    db_session.expire_all()
    assert db_session.get(DbUser, uuid.UUID(out.user_id)).photo is None
    assert client.post("/onboarding/claim", json={"claim_code": out.claim_code}).status_code == 200


def test_the_upload_cap_is_its_own_setting(client, mod, group, monkeypatch):
    out = _made(client, mod, [group])
    monkeypatch.setattr(get_settings(), "PHOTO_MAX_UPLOAD_BYTES", 1000)
    resp = client.put(f"/onboarding/family/{out.user_id}/photo", headers=_as(mod), content=_jpeg())
    assert resp.status_code == 413


# --- my own photo --------------------------------------------------------------------------------


def test_my_own_photo_can_be_set_replaced_and_removed_at_any_time(client, db_session, mod):
    first = client.put("/me/photo", headers=_as(mod), content=_jpeg((255, 0, 0)))
    assert first.status_code == 200
    one = PhotoOut.model_validate(first.json())
    assert client.get(one.photo_url).status_code == 200

    second = PhotoOut.model_validate(
        client.put("/me/photo", headers=_as(mod), content=_jpeg((0, 0, 255))).json()
    )
    assert second.photo_url != one.photo_url
    assert client.get(one.photo_url).status_code == 404, "the replaced picture is gone"
    assert client.get(second.photo_url).status_code == 200

    assert client.delete("/me/photo", headers=_as(mod)).status_code == 204
    assert client.get(second.photo_url).status_code == 404
    db_session.expire_all()
    assert db_session.get(DbUser, mod.id).photo is None
    assert client.delete("/me/photo", headers=_as(mod)).status_code == 204


def test_my_own_photo_can_be_read_back_and_is_404_when_there_is_none(client, mod):
    assert client.get("/me/photo", headers=_as(mod)).status_code == 404
    put = PhotoOut.model_validate(client.put("/me/photo", headers=_as(mod), content=_jpeg()).json())
    got = client.get("/me/photo", headers=_as(mod))
    assert got.status_code == 200
    assert PhotoOut.model_validate(got.json()).photo_url == put.photo_url
    assert client.get(put.photo_url).status_code == 200
    assert client.get("/me/photo").status_code in (401, 403)
    client.delete("/me/photo", headers=_as(mod))
    assert client.get("/me/photo", headers=_as(mod)).status_code == 404


def test_my_photo_needs_sign_in_and_a_real_picture_within_the_cap(client, mod):
    assert client.put("/me/photo", content=_jpeg()).status_code in (401, 403)
    assert client.delete("/me/photo").status_code in (401, 403)
    assert client.put("/me/photo", headers=_as(mod), content=b"nope").status_code == 422
    big = b"\xff\xd8\xff" + b"0" * (2 * 1024 * 1024)
    assert client.put("/me/photo", headers=_as(mod), content=big).status_code == 413


# --- GET /people ---------------------------------------------------------------------------------


def _people(client, user) -> PeopleList:
    resp = client.get("/people", headers=_as(user))
    assert resp.status_code == 200, resp.text
    return PeopleList.model_validate(resp.json())


def test_people_who_share_a_group_circle_sorted_by_name_without_me_or_duplicates(
    client, db_session, mod
):
    asha, bina, charu = (_user(db_session, n, "elder") for n in ("Asha", "bina", "charu"))
    first = _circle(db_session, mod, [mod, charu, asha], "First")
    second = _circle(db_session, mod, [mod, asha, bina], "Second")  # Asha twice
    stranger = _user(db_session, "Stranger", "elder")
    _circle(db_session, stranger, [stranger], "Not mine")

    people = _people(client, mod)

    assert [p.name for p in people.items] == ["Asha", "bina", "charu"]
    assert str(mod.id) not in [p.id for p in people.items]
    assert str(stranger.id) not in [p.id for p in people.items]
    assert first.id != second.id


def test_a_shared_announcement_circle_does_not_make_someone_visible(client, db_session, mod):
    ravi = _user(db_session, "Only in news", "elder")
    _circle(db_session, mod, [mod, ravi], "News", kind="announcement")
    assert _people(client, mod).items == []


def test_anyone_still_called_test_elder_is_left_out(client, db_session, mod):
    ghost = _user(db_session, "Test Elder", "elder")
    real = _user(db_session, "Real Person", "elder")
    _circle(db_session, mod, [mod, ghost, real])
    assert [p.name for p in _people(client, mod).items] == ["Real Person"]


def test_the_family_partner_is_listed_both_ways_with_no_circle_in_common(
    client, db_session, mod, group
):
    out = _made(client, mod, [group])
    elder = db_session.get(DbUser, uuid.UUID(out.user_id))
    db_session.query(Membership).filter(Membership.user_id == elder.id).delete()
    db_session.commit()

    assert [p.id for p in _people(client, mod).items] == [out.user_id]
    assert [p.id for p in _people(client, elder).items] == [str(mod.id)]


def test_photo_url_is_null_without_a_photo_and_a_working_link_with_one(client, db_session, mod):
    with_photo = _user(db_session, "With photo", "elder")
    without = _user(db_session, "Without", "elder")
    _circle(db_session, mod, [mod, with_photo, without])
    photos.store_photo(db_session, with_photo.id, _jpeg())

    items = {p.name: p for p in _people(client, mod).items}

    assert items["Without"].photo_url is None
    assert items["With photo"].photo_url.startswith("/people/photo/")
    assert client.get(items["With photo"].photo_url).status_code == 200
    assert set(client.get("/people", headers=_as(mod)).json()["items"][0]) == {
        "id",
        "name",
        "photo_url",
    }


def test_the_list_is_the_same_number_of_queries_for_three_people_or_thirty(
    client, db_session, engine, mod
):
    def count_queries() -> int:
        seen = []

        def on_execute(conn, cursor, statement, *args):
            seen.append(statement)

        event.listen(engine, "before_cursor_execute", on_execute)
        try:
            assert client.get("/people", headers=_as(mod)).status_code == 200
        finally:
            event.remove(engine, "before_cursor_execute", on_execute)
        return len(seen)

    few = [_user(db_session, f"A{i}", "elder") for i in range(3)]
    circle = _circle(db_session, mod, [mod, *few])
    count_queries()  # warm: the first call may do one-off work
    small = count_queries()

    many = [_user(db_session, f"B{i}", "elder") for i in range(27)]
    for user in many:
        db_session.add(Membership(circle_id=circle.id, user_id=user.id, role="member"))
    db_session.commit()
    assert len(_people(client, mod).items) == 30
    assert count_queries() == small


def test_people_needs_sign_in(client):
    assert client.get("/people").status_code in (401, 403)


# --- GET /people/photo/{id}?key= -----------------------------------------------------------------


def _my_photo(client, db_session, user):
    resp = client.put("/me/photo", headers=_as(user), content=_jpeg())
    return PhotoOut.model_validate(resp.json())


def test_a_bad_expired_or_unknown_key_all_answer_the_same_404(client, db_session, mod):
    photo = _my_photo(client, db_session, mod)
    path, _, query = photo.photo_url.partition("?")
    photo_id = path.rsplit("/", 1)[1]
    past = int(time.time()) - 60
    expired = f"{past}.{photos._sign(photo_id, past)}"
    ghost = str(uuid.uuid4())
    future = int(time.time()) + 3600
    refused = [
        client.get(path),
        client.get(path, params={"key": "nope"}),
        client.get(path, params={"key": expired}),
        client.get(
            f"/people/photo/{ghost}", params={"key": f"{future}.{photos._sign(ghost, future)}"}
        ),
        client.get("/people/photo/not-a-uuid", params={"key": "x"}),
    ]
    assert [r.status_code for r in refused] == [404] * 5
    assert len({r.text for r in refused}) == 1, "the five refusals read the same"
    assert client.get(photo.photo_url).status_code == 200
    assert query.startswith("key=")


def test_a_key_with_an_absurdly_long_stamp_is_the_same_404(client, db_session, mod):
    """int() refuses more than a few thousand digits with a ValueError, which was a 500."""
    path = _my_photo(client, db_session, mod).photo_url.partition("?")[0]
    assert client.get(path, params={"key": "1" * 5000 + ".x"}).status_code == 404


@pytest.mark.parametrize("who", ["elder", "me"])
def test_a_photo_is_resized_off_the_event_loop(client, mod, group, monkeypatch, who):
    """Decoding and resizing on the loop holds up every other request the gateway is serving."""
    real = photos.store_photo
    on_the_loop = []

    def watched(*args):
        try:
            asyncio.get_running_loop()
            on_the_loop.append(True)
        except RuntimeError:
            on_the_loop.append(False)
        return real(*args)

    monkeypatch.setattr(photos, "store_photo", watched)
    path = "/me/photo"
    if who == "elder":
        path = f"/onboarding/family/{_made(client, mod, [group]).user_id}/photo"
    assert client.put(path, headers=_as(mod), content=_jpeg()).status_code == 200
    assert on_the_loop == [False]


def test_a_demoted_moderator_can_no_longer_renew_the_code(client, db_session, mod, group):
    out = _made(client, mod, [group])
    mod.role = "elder"
    db_session.commit()
    resp = client.post(f"/onboarding/family/{out.user_id}/claim", headers=_as(mod))
    assert resp.status_code == 403
    assert client.post("/onboarding/claim", json={"claim_code": out.claim_code}).status_code == 200


def test_a_demoted_moderator_can_no_longer_add_the_elders_photo(client, db_session, mod, group):
    out = _made(client, mod, [group])
    mod.role = "elder"
    db_session.commit()
    resp = client.put(f"/onboarding/family/{out.user_id}/photo", headers=_as(mod), content=_jpeg())
    assert resp.status_code == 403
    db_session.expire_all()
    assert db_session.get(DbUser, uuid.UUID(out.user_id)).photo is None


def test_a_key_for_one_photo_does_not_open_another(client, db_session, mod):
    other = _user(db_session, "Other", "elder")
    one = _my_photo(client, db_session, mod)
    two = _my_photo(client, db_session, other)
    key_one = one.photo_url.split("key=")[1]
    id_two = two.photo_url.split("?")[0].rsplit("/", 1)[1]
    assert client.get(f"/people/photo/{id_two}", params={"key": key_one}).status_code == 404


# --- end to end ----------------------------------------------------------------------------------


def test_family_setup_then_photo_then_claim_then_the_elder_sees_the_family_member(
    client, db_session, mod, group
):
    # the family member, on their own phone
    out = _made(client, mod, [group], name="Kamala Devi", preferred_language="hi")
    photo = client.put(f"/onboarding/family/{out.user_id}/photo", headers=_as(mod), content=_jpeg())
    assert photo.status_code == 200

    # the elder's phone scans the QR and signs in with one tap
    redeemed = client.post("/onboarding/claim", json={"claim_code": out.claim_code})
    assert redeemed.status_code == 200
    signed_in = ClaimRedeemedOut.model_validate(redeemed.json())
    assert (signed_in.user_id, signed_in.display_name, signed_in.language) == (
        out.user_id,
        "Kamala Devi",
        "hi",
    )
    assert client.post("/onboarding/claim", json={"claim_code": out.claim_code}).status_code == 410

    # the elder sees the family member, by name
    elder_headers = {"Authorization": f"Bearer {signed_in.access_token}"}
    seen_by_elder = PeopleList.model_validate(client.get("/people", headers=elder_headers).json())
    assert [(p.id, p.name) for p in seen_by_elder.items] == [(str(mod.id), "Ravi")]
    assert seen_by_elder.items[0].photo_url is None

    # and the family member sees the elder with a photo that loads
    seen_by_family = _people(client, mod)
    assert [p.name for p in seen_by_family.items] == ["Kamala Devi"]
    shown = client.get(seen_by_family.items[0].photo_url)
    assert shown.status_code == 200 and shown.headers["Content-Type"] == "image/jpeg"

    # and the claim cannot be brought back for the family member to use again
    assert (
        client.post(f"/onboarding/family/{out.user_id}/claim", headers=_as(mod)).status_code == 409
    )
