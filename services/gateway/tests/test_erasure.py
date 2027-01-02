"""My data (contracts/chat/mydata.py): asking to be erased, the admin's decision, and the export.

Written to the contract's rules. Erasing a person deletes what they wrote or said (text, transcript,
voice notes and their files, renderings, questions, suggestions, appeal words), closes the account
so its token stops working, leaves the bare message rows and everyone else's messages alone, and
keeps the audit log with the person's name replaced. It is one transaction: it all happens or none
of it does.
"""

import io
import threading
import uuid
import zipfile
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from contracts.chat.common import AudioFormat
from contracts.chat.consent import CONSENT_VERSION
from contracts.chat.mydata import (
    ACCOUNT_REMOVED_DETAIL,
    ERASED_DISPLAY_NAME,
    EXPORT_ARCHIVE_NAME,
    EXPORT_DATA_FILE,
    NEEDS_SIGN_IN_DETAIL,
    ErasureDecideOut,
    ErasureQueueOut,
    ErasureRequestOut,
    MyDataExport,
    recording_name,
)
from PIL import Image
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from starlette.websockets import WebSocketDisconnect

import app.erasure as erasure_module
from app import photos
from app.config import get_settings
from app.db.admin_actions import AdminAction, record_admin_action
from app.db.base import Base
from app.db.family import FamilySetup
from app.db.karaoke import KaraokeSuggestion
from app.db.models import (
    Appeal,
    Circle,
    Consent,
    ConsentText,
    ErasureRequest,
    Invite,
    MediaObject,
    Membership,
    Message,
    MessageRendering,
    PushSubscription,
)
from app.db.models import User as DbUser
from app.db.moderation import record_moderation_event
from app.db.renderings import set_message_pivot_text, set_message_transcript, upsert_rendering
from app.db.repository import (
    create_media_object,
    create_message,
    get_visible_messages_since,
    set_message_status,
)
from app.db.satsang import SatsangSession
from app.db.satsang_questions import Question
from app.media_storage import get_media_storage
from app.pipeline import _ingest_rendering_audio
from app.tokens import issue_token
from app.ws import manager

NOW = datetime.now(UTC)


def _user(db_session, name="Lakshmi", role="elder", language="te"):
    user = DbUser(name=name, preferred_language=language, role=role)
    db_session.add(user)
    db_session.commit()
    return user


def _as(user):
    return {"Authorization": f"Bearer {issue_token(user.id)}"}


@pytest.fixture
def admin(db_session):
    return _user(db_session, "Asha", role="admin")


def _ask(client, user, reason=None):
    return client.post("/me/erasure-request", json={"reason": reason}, headers=_as(user))


def _decide(client, admin, request_id, decision="approve", note=None):
    return client.post(
        f"/admin/erasure-requests/{request_id}/decide",
        json={"decision": decision, "note": note},
        headers=_as(admin),
    )


def _voice(db_session, author, *, payload=b"voice"):
    media, _ = create_media_object(
        db_session,
        media_id=uuid.uuid4(),
        author_id=author.id,
        format="webm_opus",
        sha256_hex=uuid.uuid4().hex,
        size_bytes=len(payload),
        duration_ms=4200,
    )
    get_media_storage().put(str(media.id), payload)
    return media


class World:
    """One person with something in every table the erasure touches, and a neighbour whose own
    messages must come through untouched."""


@pytest.fixture
def world(db_session):
    w = World()
    w.person = _user(db_session, "Lakshmi")
    w.other = _user(db_session, "Ravi", language="hi")
    circle = Circle(name="Evening Satsang", kind="group", created_by=w.other.id)
    db_session.add(circle)
    db_session.flush()
    db_session.add_all(
        [
            Membership(circle_id=circle.id, user_id=w.person.id, role="member"),
            Membership(circle_id=circle.id, user_id=w.other.id, role="member"),
        ]
    )
    w.circle = circle

    # a typed message with a rendering that has its own voice
    w.text_message = create_message(
        db_session,
        author_id=w.person.id,
        target_type="circle",
        target_circle_id=circle.id,
        kind="text",
        text="ఈ రోజు సత్సంగం ఎప్పుడు?",
        source_lang="te",
        client_msg_id=uuid.uuid4(),
    )
    w.rendering_audio = _voice(db_session, w.person, payload=b"rendering voice")
    db_session.add(
        MessageRendering(
            message_id=w.text_message.id,
            language="hi",
            text="आज सत्संग कब है?",
            audio_media_object_id=w.rendering_audio.id,
        )
    )
    # a voice note with its transcript
    w.voice = _voice(db_session, w.person, payload=b"the voice note")
    w.voice_message = create_message(
        db_session,
        author_id=w.person.id,
        target_type="circle",
        target_circle_id=circle.id,
        kind="voice",
        original_media_ref=f"media:{w.voice.id}",
        media_object_id=w.voice.id,
        media_format="webm_opus",
        media_duration_ms=4200,
        source_lang="te",
        client_msg_id=uuid.uuid4(),
    )
    w.voice_message.transcript = "హరే కృష్ణ"
    w.voice_message.transcript_language = "te"
    w.voice_message.pivot_text_en = "Hare Krishna"
    # something the neighbour wrote, to the person and to the circle
    w.to_person = create_message(
        db_session,
        author_id=w.other.id,
        target_type="user",
        target_user_id=w.person.id,
        kind="text",
        text="Namaste, are you coming?",
        client_msg_id=uuid.uuid4(),
    )
    w.to_circle = create_message(
        db_session,
        author_id=w.other.id,
        target_type="circle",
        target_circle_id=circle.id,
        kind="text",
        text="Satsang at six",
        client_msg_id=uuid.uuid4(),
    )
    # an appeal, a question, a suggestion, a push subscription, an invite, an agreement
    blocked = create_message(
        db_session,
        author_id=w.person.id,
        target_type="circle",
        target_circle_id=circle.id,
        kind="text",
        text="a message that was blocked",
        client_msg_id=uuid.uuid4(),
    )
    blocked.status = "blocked"
    db_session.add(
        Appeal(message_id=blocked.id, appellant_id=w.person.id, reason="I meant no harm")
    )
    session = SatsangSession(
        title="Gita",
        speaker_user_id=w.other.id,
        scheduled_start_at=NOW + timedelta(days=1),
        stream_key_sha256="a" * 64,
        created_by=w.other.id,
    )
    db_session.add(session)
    db_session.flush()
    w.question = Question(
        session_id=session.id,
        asker_id=w.person.id,
        kind="text",
        text="When does it end?",
        status="received",
    )
    db_session.add(w.question)
    db_session.add(KaraokeSuggestion(title="Raghupati", note="please", suggested_by=w.person.id))
    db_session.add(
        PushSubscription(user_id=w.person.id, endpoint="https://push/1", p256dh="k", auth="a")
    )
    db_session.add(
        Invite(
            id=uuid.uuid4().hex,
            display_name="Her sister",
            phone="9999999999",
            language="te",
            invited_by=w.person.id,
            expires_at=NOW + timedelta(days=1),
        )
    )
    db_session.add(Consent(user_id=w.person.id, version=CONSENT_VERSION, language="te"))
    db_session.commit()
    # remembered now: after an erasure these rows are gone and their objects cannot be read
    w.voice_id, w.rendering_audio_id = w.voice.id, w.rendering_audio.id
    return w


# --- asking -------------------------------------------------------------------------------------


def test_a_person_asks_and_can_read_it_back(client, db_session):
    person = _user(db_session)
    resp = _ask(client, person, "  please remove me  ")
    assert resp.status_code == 201
    out = ErasureRequestOut.model_validate(resp.json())
    assert out.status.value == "pending" and out.reason == "please remove me"
    again = client.get("/me/erasure-request", headers=_as(person))
    assert again.json()["id"] == resp.json()["id"]


def test_no_reason_is_needed(client, db_session):
    assert _ask(client, _user(db_session)).status_code == 201


def test_only_one_request_waits_at_a_time(client, db_session):
    person = _user(db_session)
    _ask(client, person)
    assert _ask(client, person).status_code == 409
    assert db_session.scalar(select(func.count()).select_from(ErasureRequest)) == 1


def test_a_person_who_never_asked_has_nothing_to_read(client, db_session):
    assert client.get("/me/erasure-request", headers=_as(_user(db_session))).status_code == 404


def test_a_waiting_request_can_be_withdrawn_then_asked_again(client, db_session):
    person = _user(db_session)
    _ask(client, person)
    out = client.delete("/me/erasure-request", headers=_as(person))
    assert (
        out.status_code == 200 and out.json()["status"] == "withdrawn" and out.json()["decided_at"]
    )
    assert client.delete("/me/erasure-request", headers=_as(person)).status_code == 409
    assert _ask(client, person).status_code == 201


def test_asking_needs_a_sign_in(client):
    assert client.post("/me/erasure-request", json={}).status_code == 401
    assert client.get("/me/export").status_code == 401


# --- the admin's queue --------------------------------------------------------------------------


def test_only_an_admin_sees_the_queue(client, db_session, admin):
    person, moderator = _user(db_session), _user(db_session, "Mod", role="moderator")
    for caller in (person, moderator):
        assert client.get("/admin/erasure-requests", headers=_as(caller)).status_code == 403
    assert client.get("/admin/erasure-requests").status_code == 401
    # a bare UUID is "that user" in legacy mode, so it never unlocks the admin routes
    legacy = {"Authorization": f"Bearer {admin.id}"}
    assert client.get("/admin/erasure-requests", headers=legacy).status_code in (401, 403)


def test_the_queue_counts_what_approving_would_delete_without_reading_it(
    client, db_session, admin, world
):
    _ask(client, world.person, "my private reason")
    resp = client.get("/admin/erasure-requests", headers=_as(admin))
    out = ErasureQueueOut.model_validate(resp.json())
    item = out.items[0]
    assert item.request.user_display_name == "Lakshmi"
    impact = item.impact
    assert (impact.messages, impact.voice_notes, impact.questions) == (3, 1, 1)
    assert (impact.suggestions, impact.circles) == (1, 1)
    # counts only: nothing the person wrote is in the queue (their reason is theirs to give)
    for words in ("సత్సంగం", "Hare Krishna", "When does it end", "I meant no harm", "Raghupati"):
        assert words not in resp.text


def test_the_queue_pages_oldest_first_and_filters_by_status(client, db_session, admin):
    people = [_user(db_session, f"P{i}") for i in range(3)]
    ids = [_ask(client, p).json()["id"] for p in people]
    first = client.get("/admin/erasure-requests", params={"limit": 2}, headers=_as(admin)).json()
    assert [i["request"]["id"] for i in first["items"]] == ids[:2]
    second = client.get(
        "/admin/erasure-requests",
        params={"limit": 2, "cursor": first["next_cursor"]},
        headers=_as(admin),
    ).json()
    assert [i["request"]["id"] for i in second["items"]] == ids[2:]
    assert second["next_cursor"] is None
    done = client.get(
        "/admin/erasure-requests", params={"status": "completed"}, headers=_as(admin)
    ).json()
    assert done["items"] == []


# --- declining ----------------------------------------------------------------------------------


def test_declining_needs_a_note_and_the_person_reads_it(client, db_session, admin):
    person = _user(db_session)
    request_id = _ask(client, person).json()["id"]
    assert _decide(client, admin, request_id, "decline").status_code == 422
    resp = _decide(client, admin, request_id, "decline", "Please call the office first")
    assert resp.status_code == 200 and resp.json()["report"] is None
    mine = ErasureRequestOut.model_validate(
        client.get("/me/erasure-request", headers=_as(person)).json()
    )
    assert mine.status.value == "declined" and mine.decision_note == "Please call the office first"
    log = db_session.scalars(
        select(AdminAction).where(AdminAction.action == "erasure.decline")
    ).all()
    assert len(log) == 1 and log[0].target_id == person.id
    assert "office" not in str(log[0].details)  # the note stays on the request, not in the log


def test_a_declined_person_can_ask_again(client, db_session, admin):
    person = _user(db_session)
    _decide(client, admin, _ask(client, person).json()["id"], "decline", "no")
    assert _ask(client, person).status_code == 201


def test_a_decision_is_final(client, db_session, admin):
    request_id = _ask(client, _user(db_session)).json()["id"]
    _decide(client, admin, request_id, "decline", "no")
    assert _decide(client, admin, request_id, "approve").status_code == 409


def test_an_admin_cannot_decide_their_own_request(client, db_session, admin):
    other_admin = _user(db_session, "Second", role="admin")
    request_id = _ask(client, other_admin).json()["id"]
    assert _decide(client, other_admin, request_id, "decline", "x").status_code == 403
    # and the unknown request is a plain 404, not a hint about what exists
    assert _decide(client, admin, str(uuid.uuid4())).status_code == 404


@pytest.mark.parametrize("role", ["admin", "moderator"])
def test_a_person_with_a_role_cannot_be_erased_until_it_is_taken_away(
    client, db_session, admin, role
):
    holder = _user(db_session, "Kiran", role=role)
    request_id = _ask(client, holder).json()["id"]
    resp = _decide(client, admin, request_id)
    assert resp.status_code == 409
    db_session.expire_all()
    assert db_session.get(DbUser, holder.id).name == "Kiran"
    assert db_session.get(ErasureRequest, uuid.UUID(request_id)).status == "pending"


# --- approving ----------------------------------------------------------------------------------


def _approve(client, admin, world):
    request_id = _ask(client, world.person, "my private reason").json()["id"]
    resp = _decide(client, admin, request_id)
    assert resp.status_code == 200, resp.text
    return request_id, ErasureDecideOut.model_validate(resp.json())


def test_approving_deletes_what_the_person_wrote_and_said(client, db_session, admin, world):
    storage = get_media_storage()
    assert storage.get(str(world.voice_id)) and storage.get(str(world.rendering_audio_id))

    _, out = _approve(client, admin, world)
    db_session.expire_all()

    # the words
    for message in (world.text_message, world.voice_message):
        row = db_session.get(Message, message.id)
        assert row.text is None and row.transcript is None and row.pivot_text_en is None
        assert row.original_media_ref is None and row.media_object_id is None
        assert row.purged_at is not None and row.deleted_at is not None  # a stub, not a hole
        assert row.author_id == world.person.id
    assert db_session.scalar(select(func.count()).select_from(MessageRendering)) == 0
    # the voice: rows and files
    assert db_session.scalar(select(func.count()).select_from(MediaObject)) == 0
    assert storage.get(str(world.voice_id)) is None
    assert storage.get(str(world.rendering_audio_id)) is None
    # the small records
    assert db_session.get(Question, world.question.id).text == erasure_module.REMOVED_TEXT
    assert db_session.get(Question, world.question.id).status == "withdrawn"
    assert db_session.scalar(select(func.count()).select_from(KaraokeSuggestion)) == 0
    assert db_session.scalar(select(func.count()).select_from(PushSubscription)) == 0
    assert db_session.scalar(select(func.count()).select_from(Invite)) == 0
    assert db_session.scalar(select(func.count()).select_from(Consent)) == 0
    appeal = db_session.scalar(select(Appeal))
    assert appeal.reason == erasure_module.REMOVED_TEXT
    memberships = db_session.scalars(select(Membership.user_id)).all()
    assert memberships == [world.other.id]
    # the report counts it
    report = out.report
    assert (report.messages_erased, report.media_files_deleted) == (3, 2)
    assert (report.questions_erased, report.suggestions_deleted) == (1, 1)
    assert (report.appeals_erased, report.memberships_removed) == (1, 1)


def test_approving_closes_the_account_and_names_no_one(client, db_session, admin, world):
    request_id, out = _approve(client, admin, world)
    db_session.expire_all()
    person = db_session.get(DbUser, world.person.id)
    assert person.name == ERASED_DISPLAY_NAME and person.photo is None and person.erased_at
    request = db_session.get(ErasureRequest, uuid.UUID(request_id))
    assert request.status == "completed" and request.reason is None
    assert request.decided_by == admin.id and request.decided_at
    assert out.request.user_display_name == ERASED_DISPLAY_NAME and out.request.reason is None
    # the old token is dead, both the signed kind and the bare-UUID legacy kind
    assert client.get("/me/consent", headers=_as(world.person)).status_code == 401
    legacy = {"Authorization": f"Bearer {world.person.id}"}
    assert client.get("/me/consent", headers=legacy).status_code == 401
    assert db_session.get(DbUser, world.person.id).name == ERASED_DISPLAY_NAME  # not re-provisioned


def test_approving_leaves_other_peoples_messages_and_the_saved_consent_alone(
    client, db_session, admin, world
):
    db_session.add(ConsentText(version=CONSENT_VERSION, language="te", text="t", audio_key="k"))
    db_session.commit()
    _approve(client, admin, world)
    db_session.expire_all()
    assert db_session.get(Message, world.to_person.id).text == "Namaste, are you coming?"
    assert db_session.get(Message, world.to_circle.id).text == "Satsang at six"
    assert db_session.get(DbUser, world.other.id).name == "Ravi"
    assert db_session.get(ConsentText, (CONSENT_VERSION, "te")).audio_key == "k"


def test_the_audit_log_is_kept_with_the_name_replaced_and_holds_no_content(
    client, db_session, admin, world
):
    created = record_admin_action(
        db_session,
        admin_id=admin.id,
        action="user.create",
        target_type="user",
        target_id=world.person.id,
        name="Lakshmi",
        role="elder",
    )
    db_session.commit()
    created_id, created_at = created.id, created.created_at

    _, out = _approve(client, admin, world)
    db_session.expire_all()

    row = db_session.get(AdminAction, created_id)
    assert row is not None  # kept
    assert row.created_at == created_at and row.action == "user.create"  # same row, same time
    assert row.details["name"] == ERASED_DISPLAY_NAME and row.details["role"] == "elder"
    assert out.report.audit_rows_pseudonymised == 1
    approve = db_session.scalar(select(AdminAction).where(AdminAction.action == "erasure.approve"))
    assert approve.target_id == world.person.id and approve.admin_id == admin.id
    logged = str(approve.details)
    for private in ("my private reason", "Lakshmi", "సత్సంగం", "Hare Krishna"):
        assert private not in logged
    assert approve.details["messages_erased"] == 3


def test_the_audit_log_is_append_only_again_straight_after(db_session, admin, world):
    """The erasure opens the trigger's purge window to rewrite a row, and must close it again: the
    setting lasts the whole transaction, so what runs after it in the same transaction (the audit
    row for the approval itself) must still find the log append-only."""
    record_admin_action(
        db_session,
        admin_id=admin.id,
        action="user.create",
        target_type="user",
        target_id=world.person.id,
        name="Lakshmi",
    )
    db_session.commit()

    erasure_module.erase_user(
        db_session, world.person.id, by=admin.id, now=datetime.now(UTC)
    )  # no commit: same transaction

    with pytest.raises(DBAPIError):
        db_session.execute(text("DELETE FROM admin_actions"))
    db_session.rollback()


def test_a_failure_halfway_changes_nothing(client, db_session, admin, world, monkeypatch):
    request_id = _ask(client, world.person, "reason").json()["id"]

    def boom(session, user_id):
        raise RuntimeError("the disk caught fire")

    monkeypatch.setattr(erasure_module, "_pseudonymise_audit", boom)
    with pytest.raises(RuntimeError):
        _decide(client, admin, request_id)
    db_session.rollback()
    db_session.expire_all()

    assert db_session.get(Message, world.text_message.id).text == "ఈ రోజు సత్సంగం ఎప్పుడు?"
    assert db_session.get(DbUser, world.person.id).name == "Lakshmi"
    assert db_session.get(DbUser, world.person.id).erased_at is None
    assert db_session.get(ErasureRequest, uuid.UUID(request_id)).status == "pending"
    assert get_media_storage().get(str(world.voice.id))  # the file is still there
    assert db_session.scalar(select(func.count()).select_from(MediaObject)) == 2


def test_a_file_that_cannot_be_deleted_does_not_undo_the_erasure(
    client, db_session, admin, world, monkeypatch, caplog
):
    storage = get_media_storage()

    def refuse(media_id):
        raise OSError("locked")

    monkeypatch.setattr(storage, "delete", refuse)
    monkeypatch.setattr(erasure_module, "get_media_storage", lambda: storage)
    _approve(client, admin, world)
    db_session.expire_all()
    assert db_session.get(DbUser, world.person.id).erased_at is not None
    assert "could not delete file" in caplog.text


# --- the export ---------------------------------------------------------------------------------


def test_the_export_is_the_persons_own_and_says_what_it_leaves_out(client, db_session, world):
    resp = client.get("/me/export", headers=_as(world.person))
    assert resp.status_code == 200
    out = MyDataExport.model_validate(resp.json())
    assert out.profile.name == "Lakshmi" and out.profile.id == world.person.id
    texts = {m.text for m in out.messages}
    assert "ఈ రోజు సత్సంగం ఎప్పుడు?" in texts and "a message that was blocked" in texts
    voice = next(m for m in out.messages if m.kind == "voice")
    assert voice.transcript == "హరే కృష్ణ"
    assert voice.media_id == world.voice.id and voice.media_duration_ms == 4200
    assert [m.circle_name for m in out.memberships] == ["Evening Satsang"]
    assert [a.reason for a in out.appeals] == ["I meant no harm"]
    assert [s.title for s in out.suggestions] == ["Raghupati"]
    assert [q.text for q in out.questions] == ["When does it end?"]
    assert out.consent.accepted and len(out.consents) == 1
    assert out.notes
    # nothing of the neighbour's, and no credential of any kind
    flat = resp.text
    assert "Namaste, are you coming?" not in flat and "Satsang at six" not in flat
    assert "token" not in flat.lower() and "p256dh" not in flat and "9999999999" not in flat


def test_an_export_after_a_request_lists_it_and_a_stub_says_its_words_are_gone(
    client, db_session, admin, world
):
    world.voice_message.purged_at = NOW
    db_session.commit()
    _ask(client, world.person)
    out = MyDataExport.model_validate(client.get("/me/export", headers=_as(world.person)).json())
    assert [r.status.value for r in out.erasure_requests] == ["pending"]
    assert any(m.content_deleted for m in out.messages)


# --- the guard that keeps this complete ---------------------------------------------------------


def test_every_table_that_points_at_a_person_is_either_erased_or_kept_on_purpose():
    """A new table with a foreign key to `users` is a new place a person's data can live. This fails
    until someone decides, in app/erasure.py, whether erasing a person empties it or keeps it, and
    says why: the only way for the list to go stale is to ignore a red test."""
    import app.db.admin_actions
    import app.db.claims
    import app.db.exemplars
    import app.db.karaoke
    import app.db.satsang
    import app.db.satsang_questions  # noqa: F401

    pointing = {
        table.name
        for table in Base.metadata.tables.values()
        if table.name != "users"
        and any(fk.column.table.name == "users" for fk in table.foreign_keys)
    }
    decided = set(erasure_module.ERASED_TABLES) | set(erasure_module.KEPT_TABLES)
    assert pointing - decided == set(), "decide what erasing a person does to these tables"
    assert decided - pointing == set(), "these are listed but no longer point at users"
    assert not set(erasure_module.ERASED_TABLES) & set(erasure_module.KEPT_TABLES)


# --- what was still open or in flight when they were erased (review of #275) -------------------


def _held_message_under_appeal(db_session, world):
    message = create_message(
        db_session,
        author_id=world.person.id,
        target_type="user",
        target_user_id=world.other.id,
        kind="text",
        text="held words",
        client_msg_id=uuid.uuid4(),
    )
    db_session.commit()
    record_moderation_event(
        db_session,
        message_id=message.id,
        actor_kind="classifier",
        label="D_DISPUTATIONAL",
        action="HOLD",
        rationale="Mock.",
        policy_version="policy@2026-09-22",
        confidence=0.9,
        model_version="qwen",
    )
    assert set_message_status(db_session, message.id, new_status="held", expected="pending")
    appeal = Appeal(message_id=message.id, appellant_id=world.person.id, reason="my own words")
    db_session.add(appeal)
    db_session.commit()
    return message.id, appeal.id


def test_an_open_appeal_is_closed_and_the_message_can_never_be_delivered(
    client, db_session, admin, world
):
    message_id, appeal_id = _held_message_under_appeal(db_session, world)
    moderator = _user(db_session, "Meena", role="moderator")

    _approve(client, admin, world)

    db_session.expire_all()
    appeal = db_session.get(Appeal, appeal_id)
    assert appeal.status == "upheld" and appeal.resolved_by == admin.id
    assert appeal.reason == erasure_module.REMOVED_TEXT
    url = f"/moderation/appeals/{appeal_id}/resolve"
    resolved = client.post(url, json={"outcome": "overturned"}, headers=_as(moderator))
    assert resolved.status_code == 409, resolved.text
    released = client.post(
        f"/moderation/messages/{message_id}/release", json={}, headers=_as(moderator)
    )
    assert released.status_code == 404, released.text
    db_session.expire_all()
    assert db_session.get(Message, message_id).status == "held"


def test_the_others_history_has_no_blank_stub(client, db_session, admin, world):
    """An erased message is not shown at all: not as an empty bubble."""
    ids = {world.text_message.id, world.voice_message.id}
    _approve(client, admin, world)
    db_session.expire_all()
    seen = get_visible_messages_since(
        db_session,
        conversation_id=db_session.get(Message, world.text_message.id).conversation_id,
        viewer_id=world.other.id,
    )
    assert not ids & {m.id for m in seen}


def test_an_open_socket_is_closed_when_the_person_is_erased(client, db_session, admin, world):
    request_id = _ask(client, world.person).json()["id"]
    mine, theirs = issue_token(world.person.id), issue_token(world.other.id)

    with (
        client.websocket_connect(f"/ws?token={mine}") as erased,
        client.websocket_connect(f"/ws?token={theirs}") as neighbour,
    ):
        for socket in (erased, neighbour):
            socket.send_text("not json")  # an error frame back: the socket is registered
            assert socket.receive_json()["type"] == "error"

        assert _decide(client, admin, request_id).status_code == 200

        assert not manager.is_connected(str(world.person.id))  # first: receiving would hang
        with pytest.raises(WebSocketDisconnect) as closed:
            erased.receive_json()
        assert closed.value.code == 1008
        neighbour.send_text("not json")
        assert neighbour.receive_json()["type"] == "error"


def test_a_message_in_the_pipeline_gets_nothing_written_back(db_session, admin, world):
    message = create_message(
        db_session,
        author_id=world.person.id,
        target_type="user",
        target_user_id=world.other.id,
        kind="voice",
        client_msg_id=uuid.uuid4(),
        original_media_ref=f"media:{world.voice_id}",
        media_object_id=world.voice_id,
        media_format="webm_opus",
        media_duration_ms=4200,
    )
    db_session.commit()
    message_id = message.id
    erasure_module.erase_user(db_session, world.person.id, by=admin.id, now=datetime.now(UTC))
    db_session.commit()

    assert not set_message_transcript(db_session, message_id, "what was said", "te")
    assert not set_message_pivot_text(db_session, message_id, "what was said")
    assert not upsert_rendering(db_session, message_id=message_id, language="hi", text="translated")
    db_session.commit()
    db_session.expire_all()
    row = db_session.get(Message, message_id)
    assert row.status == "pending" and row.transcript is None and row.pivot_text_en is None
    assert db_session.scalar(select(func.count()).select_from(MessageRendering)) == 0


def test_erasure_waits_for_a_write_under_way_and_then_deletes_it(db_session, engine, admin, world):
    message = create_message(
        db_session,
        author_id=world.person.id,
        target_type="user",
        target_user_id=world.other.id,
        kind="text",
        text="still being translated",
        client_msg_id=uuid.uuid4(),
    )
    db_session.commit()
    message_id, person_id, admin_id = message.id, world.person.id, admin.id
    db_session.commit()  # no locks of our own left

    def erase():
        with Session(engine) as session:
            erasure_module.erase_user(session, person_id, by=admin_id, now=datetime.now(UTC))
            session.commit()

    with Session(engine) as pipeline:
        assert upsert_rendering(pipeline, message_id=message_id, language="hi", text="translated")
        thread = threading.Thread(target=erase)
        thread.start()
        thread.join(timeout=1.0)
        assert thread.is_alive(), "erasure did not wait for the write"
        # the pipeline's next write in the same transaction, which needs the author's row
        _voice(pipeline, SimpleNamespace(id=person_id))
        pipeline.commit()
    thread.join(timeout=10)

    db_session.expire_all()
    for table in (MessageRendering, MediaObject):
        assert db_session.scalar(select(func.count()).select_from(table)) == 0, table


@pytest.mark.parametrize(
    "statement",
    ["UPDATE admin_actions SET details = '{}'", "DELETE FROM admin_actions"],
)
def test_outside_an_erasure_the_audit_log_cannot_be_changed(
    client, db_session, admin, world, statement
):
    _approve(client, admin, world)
    with pytest.raises(DBAPIError):
        db_session.execute(text(statement))
    db_session.rollback()


def test_no_audio_is_stored_for_a_message_erased_while_it_was_rendered(
    db_session, admin, world, tmp_path, monkeypatch
):
    (tmp_path / "tts.wav").write_bytes(b"spoken translation")
    monkeypatch.setattr(get_settings(), "AI_RENDER_AUDIO_ROOT", str(tmp_path))
    message = create_message(
        db_session,
        author_id=world.person.id,
        target_type="user",
        target_user_id=world.other.id,
        kind="text",
        text="being rendered",
        client_msg_id=uuid.uuid4(),
    )
    db_session.commit()
    result = SimpleNamespace(
        audio=SimpleNamespace(
            uri="file:///render/tts.wav", format=AudioFormat.WAV_PCM16, duration_ms=1000
        )
    )
    erasure_module.erase_user(db_session, world.person.id, by=admin.id, now=datetime.now(UTC))
    db_session.commit()
    before = db_session.scalar(select(func.count()).select_from(MediaObject))

    stored = _ingest_rendering_audio(db_session, message, result, message_id=message.id)

    assert stored is None
    assert db_session.scalar(select(func.count()).select_from(MediaObject)) == before == 0


def _archive(client, user) -> tuple[MyDataExport, dict[str, bytes]]:
    resp = client.get("/me/export/archive", headers=_as(user))
    assert resp.status_code == 200, resp.text
    assert resp.headers["content-type"] == "application/zip"
    assert EXPORT_ARCHIVE_NAME in resp.headers["content-disposition"]
    assert int(resp.headers["content-length"]) == len(resp.content)
    with zipfile.ZipFile(io.BytesIO(resp.content)) as archive:
        files = {name: archive.read(name) for name in archive.namelist()}
    return MyDataExport.model_validate_json(files.pop(EXPORT_DATA_FILE)), files


def test_the_archive_has_their_recordings_and_nobody_elses(client, db_session, world):
    """The world has their voice note and a spoken translation of their typed message."""
    theirs = _voice(db_session, world.other, payload=b"ravi speaking")
    unsent = _voice(db_session, world.person, payload=b"recorded, never sent")
    db_session.commit()

    data, files = _archive(client, world.person)

    assert files == {
        recording_name(world.voice_id, "webm_opus"): b"the voice note",
        recording_name(unsent.id, "webm_opus"): b"recorded, never sent",
    }
    assert data.profile.id == world.person.id
    assert world.voice_id in {m.media_id for m in data.messages}  # the JSON names the file
    assert theirs.id not in {m.media_id for m in data.messages}


def test_a_recording_no_longer_stored_is_left_out_not_an_error(client, db_session, world):
    get_media_storage().delete(str(world.voice_id))
    data, files = _archive(client, world.person)
    assert files == {}
    assert world.voice_id in {m.media_id for m in data.messages}


def _with_photo(db_session, user, picture=b"a picture") -> str:
    photo_id = str(uuid.uuid4())
    photos.get_photo_storage().put(photo_id, picture)
    user.photo = photo_id
    db_session.commit()
    return photo_id


def test_approving_deletes_the_file_of_the_profile_photo(client, db_session, admin, world):
    theirs, others = _with_photo(db_session, world.person), _with_photo(db_session, world.other)
    _approve(client, admin, world)
    assert photos.read_photo(theirs) is None
    assert photos.read_photo(others) == b"a picture"


def test_a_photo_uploaded_while_the_person_is_erased_is_not_stored(db_session, admin, world):
    erasure_module.erase_user(db_session, world.person.id, by=admin.id, now=datetime.now(UTC))
    db_session.commit()
    picture = io.BytesIO()
    Image.new("RGB", (64, 64)).save(picture, format="PNG")
    with pytest.raises(LookupError):
        photos.store_photo(db_session, world.person.id, picture.getvalue())
    db_session.expire_all()
    assert db_session.get(DbUser, world.person.id).photo is None


def test_approving_deletes_how_they_were_set_up_and_keeps_whom_they_set_up(
    client, db_session, admin, world
):
    helped = _user(db_session, "Savitri")
    db_session.add_all(
        [
            FamilySetup(
                elder_id=world.person.id, set_up_by=world.other.id, client_request_id=uuid.uuid4()
            ),
            FamilySetup(
                elder_id=helped.id, set_up_by=world.person.id, client_request_id=uuid.uuid4()
            ),
        ]
    )
    db_session.commit()
    _approve(client, admin, world)
    db_session.expire_all()
    left = db_session.scalars(select(FamilySetup)).all()
    assert [(row.elder_id, row.set_up_by) for row in left] == [(helped.id, None)]


def test_the_archive_has_their_profile_photo(client, db_session, world):
    _with_photo(db_session, world.person)
    _, files = _archive(client, world.person)
    assert files["photo.jpg"] == b"a picture"


def test_the_archive_needs_a_sign_in(client):
    assert client.get("/me/export/archive").status_code in (401, 403)


# --- the legacy sign-in: the id is the token, so these stay off (decided 2026-12-28) ---------------

_OWN_ROUTES = [
    ("get", "/me/export"),
    ("get", "/me/export/archive"),
    ("post", "/me/erasure-request"),
    ("get", "/me/erasure-request"),
    ("delete", "/me/erasure-request"),
]


@pytest.mark.parametrize(("method", "path"), _OWN_ROUTES)
def test_knowing_someones_id_is_not_enough_for_their_data(client, db_session, world, method, path):
    legacy = {"Authorization": f"Bearer {world.person.id}"}
    body = {"json": {}} if method == "post" else {}

    resp = client.request(method.upper(), path, headers=legacy, **body)

    assert resp.status_code == 403 and resp.json()["detail"] == NEEDS_SIGN_IN_DETAIL
    assert db_session.scalar(select(ErasureRequest)) is None


def test_consent_still_works_with_the_legacy_sign_in(client, world):
    legacy = {"Authorization": f"Bearer {world.person.id}"}
    assert client.get("/me/consent", headers=legacy).status_code == 200


def test_an_erased_account_is_told_so_and_only_it_is(client, db_session, admin, world):
    _approve(client, admin, world)
    for headers in (_as(world.person), {"Authorization": f"Bearer {world.person.id}"}):
        for path in ("/me/consent", "/me/erasure-request"):
            resp = client.get(path, headers=headers)
            assert (resp.status_code, resp.json()["detail"]) == (401, ACCOUNT_REMOVED_DETAIL)
    stranger = {"Authorization": f"Bearer {issue_token(uuid.uuid4())}"}
    assert client.get("/me/consent", headers=stranger).json()["detail"] == "Invalid token"
