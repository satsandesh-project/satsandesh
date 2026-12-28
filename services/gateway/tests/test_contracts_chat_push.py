"""contracts/chat/push.py: the VAPID public key a page needs to subscribe for push.

A golden fixture (fails if a field drifts without a version bump) and the shape rule the model
enforces: what a browser accepts as `applicationServerKey` is an uncompressed P-256 point, 65 bytes,
which is 87 characters of URL-safe base64 without padding and always starts with `B` (byte 0x04).
"""

import base64
import json
from pathlib import Path

import pytest
from contracts.chat.common import CONTRACTS_VERSION
from contracts.chat.push import VAPID_PUBLIC_KEY_PATTERN, VapidPublicKeyOut
from pydantic import ValidationError

FIXTURES_DIR = Path(__file__).parent / "fixtures" / "chat"


def test_golden_fixture_parses_and_round_trips() -> None:
    raw = json.loads((FIXTURES_DIR / "push_vapid_key_out.json").read_text(encoding="utf-8"))
    assert VapidPublicKeyOut.model_validate(raw).model_dump(mode="json") == raw
    assert raw["contract_version"] == CONTRACTS_VERSION


def test_the_fixture_key_is_a_65_byte_uncompressed_point() -> None:
    key = VapidPublicKeyOut.model_validate(
        json.loads((FIXTURES_DIR / "push_vapid_key_out.json").read_text(encoding="utf-8"))
    ).public_key
    raw = base64.urlsafe_b64decode(key + "=")
    assert len(raw) == 65 and raw[0] == 0x04


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "B" + "A" * 85,  # one short
        "B" + "A" * 87,  # one long
        "C" + "A" * 86,  # right length, not an uncompressed point
        "B" + "A" * 85 + "=",  # padding is not part of the form a browser is given
        "B" + "A" * 85 + "+",  # standard base64, not URL-safe
    ],
)
def test_a_key_of_the_wrong_shape_is_refused(bad: str) -> None:
    with pytest.raises(ValidationError):
        VapidPublicKeyOut(public_key=bad)


def test_the_pattern_accepts_the_fixture_key() -> None:
    import re

    assert re.fullmatch(VAPID_PUBLIC_KEY_PATTERN, "B" + "A" * 86)
