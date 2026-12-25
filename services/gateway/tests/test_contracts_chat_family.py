"""contracts/chat/family.py and contracts/chat/people.py: setting an elder up from a family
member's phone, and the photos and names of the people you can see (Week 13).

Golden fixtures (one canonical example each; they fail if a field drifts without a version bump) and
the rules the models enforce on their own. The routes' status codes are in the mock's tests
(test_mock_chat_family.py); the real gateway's come with its routes.
"""

import json
import uuid
from datetime import timedelta
from pathlib import Path

import pytest
from contracts.chat.claims import CLAIM_CODE_PATTERN
from contracts.chat.common import CONTRACTS_VERSION
from contracts.chat.family import MAX_CIRCLES, NAME_MAX_LENGTH, FamilySetupIn, FamilySetupOut
from contracts.chat.people import (
    MAX_PHOTO_UPLOAD_BYTES,
    PHOTO_LINK_MAX_AGE,
    PeopleList,
    Person,
    PhotoOut,
)
from pydantic import BaseModel, ValidationError

FIXTURES_DIR = Path(__file__).parent / "fixtures" / "chat"

MODELS_BY_FIXTURE: dict[str, type[BaseModel]] = {
    "family_setup_in.json": FamilySetupIn,
    "family_setup_out.json": FamilySetupOut,
    "photo_out.json": PhotoOut,
    "people_list.json": PeopleList,
}

REQUEST_ID = "6f1d2a40-7b1c-4e0a-9c53-0d2f4a9b1e77"
CIRCLE = "0190f0f0-0000-7000-8000-0000000000c1"
A_CODE = "q7Xk2mVn9RtYb4LwPzC8sHdJfG3aEu5oIxN1vBcT6yA"
A_PNG = "data:image/png;base64,iVBORw0KGgo="


def setup_in(**over):
    body = {
        "client_request_id": REQUEST_ID,
        "name": "Lakshmi",
        "preferred_language": "te",
        "circle_ids": [CIRCLE],
        "photo_consent": True,
    }
    return {**body, **over}


def setup_out(**over):
    body = {
        "user_id": "0190f0f0-0000-7000-8000-0000000000e1",
        "name": "Lakshmi",
        "claim_code": A_CODE,
        "expires_at": "2026-12-31T10:00:00Z",
        "qr_png": A_PNG,
        "circle_ids_joined": [CIRCLE],
    }
    return {**body, **over}


@pytest.mark.parametrize("filename,model_cls", MODELS_BY_FIXTURE.items())
def test_golden_fixture_parses_and_round_trips(filename, model_cls) -> None:
    raw = json.loads((FIXTURES_DIR / filename).read_text(encoding="utf-8"))
    assert model_cls.model_validate(raw).model_dump(mode="json") == raw
    assert raw["contract_version"] == CONTRACTS_VERSION


# --- the request ----------------------------------------------------------------------------


def test_a_good_request_parses_and_the_elders_name_is_trimmed() -> None:
    body = FamilySetupIn.model_validate(setup_in(name="  Lakshmi Devi \n"))
    assert body.name == "Lakshmi Devi"
    assert body.my_name is None and body.photo_consent is True


@pytest.mark.parametrize("name", ["", "   ", "\t\n", "x" * (NAME_MAX_LENGTH + 1)])
def test_a_name_must_be_one_to_eighty_characters_after_trimming(name) -> None:
    with pytest.raises(ValidationError):
        FamilySetupIn.model_validate(setup_in(name=name))


def test_eighty_characters_are_fine() -> None:
    assert FamilySetupIn.model_validate(setup_in(name="x" * NAME_MAX_LENGTH)).name


def test_the_family_members_own_name_is_optional_and_a_blank_one_means_none() -> None:
    assert FamilySetupIn.model_validate(setup_in(my_name="  Ramesh ")).my_name == "Ramesh"
    assert FamilySetupIn.model_validate(setup_in(my_name="   ")).my_name is None
    assert FamilySetupIn.model_validate(setup_in(my_name=None)).my_name is None
    with pytest.raises(ValidationError):
        FamilySetupIn.model_validate(setup_in(my_name="y" * (NAME_MAX_LENGTH + 1)))


@pytest.mark.parametrize("language", ["", "T", "telugu", "te-IN", "te_IN", "1x"])
def test_the_language_is_a_bare_lowercase_subtag(language) -> None:
    with pytest.raises(ValidationError):
        FamilySetupIn.model_validate(setup_in(preferred_language=language))


def test_the_request_id_must_be_a_uuid() -> None:
    for bad in ("", "abc", "6f1d2a40"):
        with pytest.raises(ValidationError):
            FamilySetupIn.model_validate(setup_in(client_request_id=bad))
    assert FamilySetupIn.model_validate(setup_in(client_request_id=str(uuid.uuid4())))


def test_one_to_twenty_circles_none_repeated_none_blank() -> None:
    many = [str(uuid.uuid4()) for _ in range(MAX_CIRCLES)]
    assert len(FamilySetupIn.model_validate(setup_in(circle_ids=many)).circle_ids) == MAX_CIRCLES
    for bad in ([], [*many, str(uuid.uuid4())], [CIRCLE, CIRCLE], [""], ["  "]):
        with pytest.raises(ValidationError):
            FamilySetupIn.model_validate(setup_in(circle_ids=bad))


def test_the_photo_consent_must_be_said_either_way_and_only_as_true_or_false() -> None:
    body = setup_in()
    del body["photo_consent"]
    with pytest.raises(ValidationError):
        FamilySetupIn.model_validate(body)
    for bad in ("yes", "true", 1, 0, None):
        with pytest.raises(ValidationError):
            FamilySetupIn.model_validate(setup_in(photo_consent=bad))
    assert FamilySetupIn.model_validate(setup_in(photo_consent=False)).photo_consent is False


def test_the_request_carries_no_role_and_no_token() -> None:
    """The new account is always an elder, and nothing in the request can say otherwise."""
    fields = set(FamilySetupIn.model_fields)
    assert fields == {
        "contract_version",
        "client_request_id",
        "name",
        "preferred_language",
        "circle_ids",
        "photo_consent",
        "my_name",
    }


# --- the response ---------------------------------------------------------------------------


def test_a_good_response_parses() -> None:
    out = FamilySetupOut.model_validate(setup_out())
    assert out.claim_code == A_CODE and out.circle_ids_joined == [CIRCLE]


@pytest.mark.parametrize("code", ["", "short", "has space in it 0123456789", "x" * 200])
def test_the_claim_code_has_the_shape_the_claim_route_takes(code) -> None:
    import re

    assert not re.match(CLAIM_CODE_PATTERN, code)
    with pytest.raises(ValidationError):
        FamilySetupOut.model_validate(setup_out(claim_code=code))


@pytest.mark.parametrize(
    "qr", ["", "iVBORw0KGgo=", "data:image/jpeg;base64,AAAA", "https://x.example/qr.png"]
)
def test_the_qr_is_a_png_data_url_and_nothing_else(qr) -> None:
    with pytest.raises(ValidationError):
        FamilySetupOut.model_validate(setup_out(qr_png=qr))


def test_the_expiry_says_which_time_zone() -> None:
    with pytest.raises(ValidationError):
        FamilySetupOut.model_validate(setup_out(expires_at="2026-12-31T10:00:00"))


def test_the_response_has_the_claim_code_and_no_session_token() -> None:
    """The code is worth nothing after one use; a session token would be a 30-day password."""
    assert not [f for f in FamilySetupOut.model_fields if "token" in f]
    assert "claim_code" in FamilySetupOut.model_fields


# --- photos and people ----------------------------------------------------------------------


def test_a_photo_answer_is_a_link_and_when_it_stops_working() -> None:
    out = PhotoOut.model_validate(
        {"photo_url": "/people/photo/p1?key=abc", "expires_at": "2026-12-31T00:00:00Z"}
    )
    assert out.photo_url.startswith("/people/photo/")
    with pytest.raises(ValidationError):
        PhotoOut.model_validate({"photo_url": "/x", "expires_at": "2026-12-31T00:00:00"})


def test_a_photo_link_lives_for_less_than_48_hours() -> None:
    assert PHOTO_LINK_MAX_AGE == timedelta(hours=48)


def test_an_uploaded_photo_may_be_ten_megabytes() -> None:
    assert MAX_PHOTO_UPLOAD_BYTES == 10 * 1024 * 1024


def test_a_person_in_the_list_is_an_id_a_name_and_maybe_a_photo_and_nothing_more() -> None:
    assert set(Person.model_fields) == {"id", "name", "photo_url"}
    assert Person(id="u1", name="Sunita", photo_url=None).photo_url is None


def test_the_list_is_versioned_and_can_be_empty() -> None:
    assert PeopleList(items=[]).contract_version == CONTRACTS_VERSION
