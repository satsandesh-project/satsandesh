"""
The optional second factor (admin_console/signin/totp.py): a six-digit code from an
authenticator app, asked for at sign-in by those who turned it on.
"""

from __future__ import annotations

import base64

import pytest
from admin_console.signin import security, totp, vault

PASSPHRASE = "river lamp seven"
FAST = {"n": 2**4, "r": 8, "p": 1}
# RFC 6238, appendix B: the SHA-1 secret, and the last six digits of its codes.
RFC_SECRET = base64.b32encode(b"12345678901234567890").decode()


class Clock:
    def __init__(self) -> None:
        self.now = 1_111_111_109.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def store(tmp_path, clock):
    made = vault.Vault(tmp_path / "accounts.json", clock=clock, wall=clock, cost=FAST)
    made.enrol("u1", "Asha", PASSPHRASE, "secret-token")
    return made


def _turn_on(store, clock) -> str:
    secret = totp.new_secret()
    store.set_totp("u1", PASSPHRASE, secret, totp.code_at(secret, clock()))
    clock.now += 60  # the code used to turn it on cannot be used again
    return secret


@pytest.mark.parametrize(
    "when,code",
    [(59, "287082"), (1111111109, "081804"), (1234567890, "005924"), (2000000000, "279037")],
)
def test_the_codes_match_the_published_standard(when, code) -> None:
    assert totp.code_at(RFC_SECRET, when) == code


def test_a_code_is_good_for_half_a_minute_either_side() -> None:
    for drift in (-30, 0, 30):
        assert totp.matching_step(RFC_SECRET, totp.code_at(RFC_SECRET, 1000 + drift), 1000)
    assert totp.matching_step(RFC_SECRET, totp.code_at(RFC_SECRET, 1090), 1000) is None
    assert totp.matching_step(RFC_SECRET, "abcdef", 1000) is None
    assert totp.matching_step(RFC_SECRET, "", 1000) is None


def test_the_app_is_given_the_secret_and_whose_it_is() -> None:
    uri = totp.uri(RFC_SECRET, "Asha Rao")
    assert uri.startswith("otpauth://totp/SatSandesh%20console:Asha%20Rao?")
    assert f"secret={RFC_SECRET}" in uri and "issuer=SatSandesh%20console" in uri


def test_without_it_the_passphrase_is_enough(store) -> None:
    assert store.has_totp("u1") is False
    assert store.sign_in("u1", PASSPHRASE, "") == "secret-token"


def test_once_on_sign_in_needs_the_code(store, clock, tmp_path) -> None:
    secret = _turn_on(store, clock)

    assert store.has_totp("u1")
    assert secret not in (tmp_path / "accounts.json").read_text(encoding="utf-8")
    with pytest.raises(vault.VaultError, match="did not match"):
        store.sign_in("u1", PASSPHRASE, "")
    typed = totp.code_at(secret, clock())
    assert store.sign_in("u1", PASSPHRASE, f" {typed[:3]} {typed[3:]} ") == "secret-token"


def test_a_code_works_once(store, clock) -> None:
    secret = _turn_on(store, clock)
    code = totp.code_at(secret, clock())
    store.sign_in("u1", PASSPHRASE, code)
    with pytest.raises(vault.VaultError):
        store.sign_in("u1", PASSPHRASE, code)


def test_guessing_the_code_is_locked_out_even_with_the_passphrase(store, clock) -> None:
    secret = _turn_on(store, clock)
    for _ in range(vault.MAX_TRIES):
        with pytest.raises(vault.VaultError):
            store.sign_in(
                "u1",
                PASSPHRASE,
                "000000" if totp.code_at(secret, clock()) != "000000" else "111111",
            )
    with pytest.raises(vault.VaultError, match="Too many"):
        store.sign_in("u1", PASSPHRASE, totp.code_at(secret, clock()))


def test_turning_it_on_needs_a_working_code_and_the_passphrase(store, clock) -> None:
    secret = totp.new_secret()
    with pytest.raises(vault.VaultError, match="code"):
        store.set_totp("u1", PASSPHRASE, secret, "000000")
    with pytest.raises(vault.VaultError, match="passphrase"):
        store.set_totp("u1", "not the passphrase", secret, totp.code_at(secret, clock()))
    assert store.has_totp("u1") is False


def test_turning_it_off_needs_both(store, clock) -> None:
    secret = _turn_on(store, clock)
    with pytest.raises(vault.VaultError):
        store.remove_totp("u1", PASSPHRASE, "")
    assert store.has_totp("u1")
    store.remove_totp("u1", PASSPHRASE, totp.code_at(secret, clock()))
    assert not store.has_totp("u1")
    assert store.sign_in("u1", PASSPHRASE, "") == "secret-token"


def test_a_new_sign_in_code_is_the_way_back_from_a_lost_phone(store, clock) -> None:
    _turn_on(store, clock)
    store.enrol("u1", "Asha", PASSPHRASE, "fresh-token")
    assert not store.has_totp("u1")


def test_the_set_up_page_can_be_built() -> None:
    shown = str(security.security_page().render())
    assert "authenticator" in shown and "Turn on" in shown
