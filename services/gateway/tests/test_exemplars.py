"""Exemplars: the matching rule, the effect on the pipeline, the routes and the tile."""

# pytest fixtures imported from test_pipeline look like redefinitions to ruff.
# ruff: noqa: F811

import uuid

import pytest
from contracts.ai.moderation import ModerationAction, ModerationLabel

from app.db.exemplars import Exemplar, matches
from app.db.moderation import list_moderation_events, record_moderation_event
from app.tokens import issue_token
from tests.test_pipeline import _dm, _msg, _run, _user, fake, outbox  # noqa: F401

PHRASE = "Kill the ego and surrender completely"


def _moderator(db_session):
    person = _user(db_session, "Mod", role="moderator")
    db_session.commit()
    return person, {"Authorization": f"Bearer {issue_token(person.id)}"}


def _checked(db_session, fake, text, action=ModerationAction.HOLD, label=None, degraded=False):
    """A message run through the real pipeline with a scripted classifier."""
    fake.pivot_text = text
    fake.action = action
    fake.label = label or ModerationLabel.D_DISPUTATIONAL
    fake.degraded_verdict = degraded
    message_id = _dm(db_session)
    _run(db_session, message_id)
    return message_id


def _add(client, headers, message_id):
    return client.post("/console/exemplars", json={"message_id": str(message_id)}, headers=headers)


@pytest.mark.parametrize(
    "text",
    [PHRASE, "kill the ego, and surrender completely!", "Please kill ego and surrender completely"],
)
def test_the_same_phrase_matches(text):
    assert matches(PHRASE, text)


@pytest.mark.parametrize(
    "text",
    [
        "Kill the dog and surrender completely",
        "Do not kill the ego and surrender completely",
        "Kill the ego and surrender completely or I will hurt your family",
        "",
    ],
)
def test_a_different_message_does_not_match(text):
    assert not matches(PHRASE, text)


ANNOUNCEMENT = (
    "the satsang hall will be closed this sunday for cleaning so we will all meet at the "
    "community garden near the temple at six in the evening"
)
INVITE = "please come to the satsang on sunday evening"


@pytest.mark.parametrize(
    "exemplar,text",
    [
        (ANNOUNCEMENT, f"{ANNOUNCEMENT} send money now"),
        (ANNOUNCEMENT, f"{ANNOUNCEMENT} vote for Ravi"),
        (ANNOUNCEMENT, f"{ANNOUNCEMENT} idiots"),
        (ANNOUNCEMENT, f"{ANNOUNCEMENT} \U0001f595"),
        (INVITE, f"{INVITE} idiot"),
        (INVITE, f"nobody {INVITE}"),
        (INVITE, "please come to the satsang on sunday"),
    ],
)
def test_an_added_or_missing_word_does_not_match(exemplar, text):
    assert not matches(exemplar, text)


def test_a_held_phrase_stops_being_held_until_the_exemplar_is_deactivated(
    client, db_session, fake, outbox
):
    _, headers = _moderator(db_session)
    first = _checked(db_session, fake, PHRASE)
    assert _msg(db_session, first).status == "held"

    created = _add(client, headers, first)
    assert created.status_code == 201, created.text

    again = _checked(db_session, fake, "kill the ego and surrender completely.")
    assert _msg(db_session, again).status != "held"
    (event,) = list_moderation_events(db_session, again)
    assert event.action == "ALLOW" and created.json()["id"] in event.rationale

    off = client.post(f"/console/exemplars/{created.json()['id']}/deactivate", headers=headers)
    assert off.json()["active"] is False
    assert _msg(db_session, _checked(db_session, fake, PHRASE)).status == "held"


@pytest.mark.parametrize(
    "verdict",
    [{"label": ModerationLabel.E_HARMFUL}, {"degraded": True}],
)
def test_an_exemplar_never_releases_a_harmful_or_failure_hold(
    client, db_session, fake, outbox, verdict
):
    moderator, headers = _moderator(db_session)
    db_session.add(Exemplar(text=PHRASE, label="A_DEVOTIONAL", added_by=moderator.id))
    db_session.commit()

    message_id = _checked(db_session, fake, PHRASE, **verdict)

    assert _msg(db_session, message_id).status == "held"
    assert _add(client, headers, message_id).status_code == 409


def test_only_a_moderator_may_use_the_routes(client, db_session):
    elder = _user(db_session, "Elder")
    db_session.commit()
    headers = {"Authorization": f"Bearer {issue_token(elder.id)}"}
    for method, path in [
        ("get", "/console/exemplars"),
        ("get", "/console/exemplars/false-hold-rate"),
        ("post", f"/console/exemplars/{uuid.uuid4()}/deactivate"),
    ]:
        assert getattr(client, method)(path, headers=headers).status_code == 403
    assert _add(client, headers, uuid.uuid4()).status_code == 403


def test_the_false_hold_rate(client, db_session, fake, outbox):
    moderator, headers = _moderator(db_session)

    def rate():
        return client.get("/console/exemplars/false-hold-rate", headers=headers).json()

    assert (rate()["reviewed"], rate()["rate"]) == (0, None)

    released, blocked, _waiting = (_checked(db_session, fake, f"text {i}") for i in range(3))
    failure = _checked(db_session, fake, "no verdict", degraded=True)
    for message_id, action in [(released, "ALLOW"), (blocked, "BLOCK"), (failure, "ALLOW")]:
        record_moderation_event(
            db_session,
            message_id=message_id,
            actor_kind="moderator",
            actor_id=moderator.id,
            label="D_DISPUTATIONAL",
            action=action,
            rationale="reviewed",
            policy_version="policy@fake",
        )
    db_session.commit()

    body = rate()
    assert (body["reviewed"], body["released"], body["rate"]) == (2, 1, 0.5)
