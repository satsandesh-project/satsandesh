"""
Regenerates services/gateway/tests/fixtures/chat/*.json from the current
contracts/chat/ models. Run this whenever a contract shape changes
deliberately (and bump CONTRACTS_VERSION in contracts/chat/common.py);
test_golden_fixtures_chat.py then catches any further drift. Mirrors
services/ai/tools/generate_fixtures.py.

    PYTHONPATH=../.. ./.venv/Scripts/python.exe tools/generate_chat_fixtures.py
"""

import json
from pathlib import Path

from contracts.chat.appeals import (
    AppealCreate,
    AppealOut,
    AppealRecord,
    AppealResolveIn,
    AppealResolveOut,
    AppealStatus,
)
from contracts.chat.circles import (
    Circle,
    CircleCreate,
    Membership,
    MembershipCreate,
    MembershipRole,
)
from contracts.chat.common import AudioFormat, MediaRef, MessageKind, MessageStatus, TargetType
from contracts.chat.envelope import SyncBatch, SyncRequest
from contracts.chat.errors import ErrorCode, ErrorPayload
from contracts.chat.events import (
    EventAdminList,
    EventAdminOut,
    EventCreate,
    EventLanguageOut,
    EventList,
    EventOut,
    EventPublish,
    EventReminderOut,
    EventTitles,
    EventUpdate,
)
from contracts.chat.exemplars import ExemplarCreate, ExemplarOut
from contracts.chat.family import FamilySetupIn, FamilySetupOut
from contracts.chat.media import MediaUploadOut
from contracts.chat.messages import AckOut, MessageIn, MessageOut
from contracts.chat.metrics import Metric, MetricsOut
from contracts.chat.moderation import ModerationAction, ModerationLabel
from contracts.chat.people import PeopleList, Person, PhotoOut
from contracts.chat.pranams import (
    MyPranam,
    MyPranamState,
    PranamAdvice,
    PranamAnnouncement,
    PranamAnnouncementList,
    PranamApprove,
    PranamCreate,
    PranamReason,
    PranamReasonIn,
    PranamReviewItem,
    PranamReviewList,
    PranamTile,
    PranamWall,
    PranamWords,
    ReviewedAnnouncement,
    ReviewState,
)
from contracts.chat.renderings import Rendering, RenderingDegradedReason
from contracts.chat.users import UserSettingsOut, UserSettingsUpdate
from contracts.chat.voice import (
    VoiceChoice,
    VoiceChooseIn,
    VoiceCommandIn,
    VoiceCommandOut,
    VoiceConfirmIn,
    VoiceConfirmOut,
    VoiceContact,
    VoicePerson,
)
from pydantic import BaseModel

FIXTURES_DIR = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "chat"

_CLIENT_MSG_ID = "8f14e45f-ceea-467e-adde-3fb5d3a5fa1c"


def _write(filename: str, instance: BaseModel) -> None:
    path = FIXTURES_DIR / filename
    path.write_text(
        json.dumps(instance.model_dump(mode="json"), indent=2, ensure_ascii=False, sort_keys=True)
        + "\n",
        encoding="utf-8",
    )
    print(f"wrote {path.relative_to(FIXTURES_DIR.parents[2])}")


def main() -> None:
    FIXTURES_DIR.mkdir(parents=True, exist_ok=True)

    _write(
        "metrics_out.json",
        MetricsOut(
            generated_at="2026-12-16T09:00:00Z",
            healthy=False,
            metrics=[Metric(key="queue_depth", status="amber", value=9)],
        ),
    )

    _token = "q7Hn3vLx9Tz2WmRc5Ypd8KaE"
    _expires = "2026-12-19T09:02:00Z"
    _lakshmi = VoicePerson(contact_id="c0a80101-0000-4000-8000-000000000001", name="Lakshmi")
    _write(
        "voice_command_in.json",
        VoiceCommandIn(
            audio_b64="UklGRiQAAABXQVZFZm10IBAAAAABAAEAgD4AAAB9AAACABAAZGF0YQAAAAA=",
            format="wav_pcm16",
            duration_ms=2400,
            contacts=[
                VoiceContact(id=_lakshmi.contact_id, name="Lakshmi"),
                VoiceContact(id="c0a80101-0000-4000-8000-000000000002", name="లక్ష్మి రావు"),
            ],
            language="te",
        ),
    )
    _write(
        "voice_command_confirm_out.json",
        VoiceCommandOut(
            status="confirm",
            intent="send_message",
            language="en",
            transcript="send a message to Lakshmi",
            spoken_text="Send a message to Lakshmi?",
            target=_lakshmi,
            confirm_token=_token,
            expires_at=_expires,
        ),
    )
    _write(
        "voice_command_choose_out.json",
        VoiceCommandOut(
            status="choose",
            intent="send_message",
            language="en",
            transcript="send a message to Lakshmi",
            spoken_text="Which Lakshmi? Lakshmi, or Lakshmi Rao?",
            expires_at=_expires,
            choices=[
                VoiceChoice(contact_id=_lakshmi.contact_id, name="Lakshmi", choose_token=_token),
                VoiceChoice(
                    contact_id="c0a80101-0000-4000-8000-000000000002",
                    name="Lakshmi Rao",
                    choose_token=_token + "2",
                ),
            ],
        ),
    )
    _write(
        "voice_command_retry_out.json",
        VoiceCommandOut(
            status="try_again", language="en", spoken_text="I did not hear you. Please try again."
        ),
    )
    _write("voice_choose_in.json", VoiceChooseIn(choose_token=_token))
    _write("voice_confirm_in.json", VoiceConfirmIn(confirm_token=_token))
    _write(
        "voice_confirm_out.json",
        VoiceConfirmOut(
            intent="send_message",
            language="en",
            target=_lakshmi,
            spoken_text="Say your message for Lakshmi.",
        ),
    )

    _write("exemplar_create.json", ExemplarCreate(message_id=_CLIENT_MSG_ID))
    _write(
        "exemplar_out.json",
        ExemplarOut(
            id=_CLIENT_MSG_ID,
            text="Kill the ego and surrender completely",
            label="A_DEVOTIONAL",
            added_by=_CLIENT_MSG_ID,
            active=True,
            created_at="2026-12-14T09:00:00Z",
        ),
    )

    _write(
        "message_in.json",
        MessageIn(
            client_msg_id=_CLIENT_MSG_ID,
            target_type=TargetType.CIRCLE,
            target_id="circle-satsang-evening",
            kind=MessageKind.TEXT,
            text="ఈ రోజు సత్సంగం ఎప్పుడు జరుగుతుంది?",
            source_lang="te",
        ),
    )

    _write(
        "message_out.json",
        MessageOut(
            id="msg-01H8X5Q7Z1",
            author_id="user-elder-42",
            target_type=TargetType.CIRCLE,
            target_id="circle-satsang-evening",
            kind=MessageKind.TEXT,
            text="ఈ రోజు సత్సంగం ఎప్పుడు జరుగుతుంది?",
            # Week 7: one complete rendering (text + audio) and one text-only,
            # the two shapes a receiver screen has to handle.
            renderings=[
                Rendering(
                    language="hi",
                    text="आज सत्संग कब होगा?",
                    audio=MediaRef(
                        uri="media:0f6a1d52-3c8e-4b7a-9d21-5e4c8a7b1f90",
                        format=AudioFormat.WAV_PCM16,
                        duration_ms=3100,
                    ),
                ),
                Rendering(
                    language="en",
                    text="When is satsang today?",
                    degraded_reason=RenderingDegradedReason.TEXT_ONLY,
                ),
            ],
            created_at="2026-08-17T09:00:00Z",
            status=MessageStatus.DELIVERED,
        ),
    )

    _write(
        "ack_out.json",
        AckOut(client_msg_id=_CLIENT_MSG_ID, id="msg-01H8X5Q7Z1", status=MessageStatus.PENDING),
    )

    _write(
        "circle.json",
        Circle(
            id="circle-satsang-evening",
            name="Evening Satsang",
            created_by="user-moderator-1",
            created_at="2026-08-10T18:30:00Z",
        ),
    )

    _write("circle_create.json", CircleCreate(name="Evening Satsang"))

    _write(
        "membership.json",
        Membership(
            circle_id="circle-satsang-evening",
            user_id="user-elder-42",
            role=MembershipRole.MEMBER,
            joined_at="2026-08-11T07:15:00Z",
        ),
    )

    _write("membership_create.json", MembershipCreate(user_id="user-elder-42"))

    _write(
        "sync_request.json",
        SyncRequest(
            target_type=TargetType.CIRCLE,
            target_id="circle-satsang-evening",
            since_id="msg-01H8X5Q7Z0",
            limit=50,
        ),
    )

    _write(
        "sync_batch.json",
        SyncBatch(
            target_type=TargetType.CIRCLE,
            target_id="circle-satsang-evening",
            messages=[
                MessageOut(
                    id="msg-01H8X5Q7Z1",
                    author_id="user-elder-42",
                    target_type=TargetType.CIRCLE,
                    target_id="circle-satsang-evening",
                    kind=MessageKind.VOICE,
                    text=None,
                    # Week 6: a real media_ref, demonstrating the
                    # OPEN_QUESTIONS.md #1 fix -- this fixture previously had
                    # no way to say where a voice message's audio is.
                    media_ref=MediaRef(
                        uri="media:7c1e6e2a-9b0e-4c4a-8f2e-4a2e6b1c9d3a",
                        format=AudioFormat.WEBM_OPUS,
                        duration_ms=4200,
                    ),
                    # Week 7: a delivered voice note carries its transcript, in
                    # its own language (DECISIONS.md #17).
                    transcript="ఈ రోజు సత్సంగం ఎప్పుడు జరుగుతుంది?",
                    transcript_language="te",
                    created_at="2026-08-17T09:00:00Z",
                    status=MessageStatus.DELIVERED,
                ),
            ],
            has_more=False,
        ),
    )

    _write(
        "error_payload.json",
        ErrorPayload(
            code=ErrorCode.NOT_FOUND,
            message="circle 'circle-does-not-exist' does not exist",
            detail={"circle_id": "circle-does-not-exist"},
        ),
    )

    _write(
        "user_settings_out.json",
        UserSettingsOut(
            preferred_language="hi",
            tts_on=False,
            quiet_hours_start="22:00:00",
            quiet_hours_end="07:00:00",
            timezone="Asia/Kolkata",
            high_contrast=True,
            font_scale=150,
            notify_circle=False,
        ),
    )
    # Every field a PATCH can carry, times as "HH:MM:SS" (the elder app's card sends the first four).
    _write(
        "user_settings_update.json",
        UserSettingsUpdate(
            preferred_language="hi",
            tts_on=False,
            quiet_hours_start="22:00:00",
            quiet_hours_end="07:00:00",
            high_contrast=True,
            font_scale=150,
            notify_direct=True,
            notify_circle=False,
            notify_announcements=True,
            notify_satsang=True,
        ),
    )

    _write(
        "media_upload_out.json",
        MediaUploadOut(
            uri="media:7c1e6e2a-9b0e-4c4a-8f2e-4a2e6b1c9d3a",
            format=AudioFormat.WEBM_OPUS,
            duration_ms=4200,
        ),
    )

    _appeal_id = "5b0c9d2e-3f41-4a6b-9c7d-8e1f2a3b4c5d"
    _appeal_message = "a1b2c3d4-0000-4000-8000-000000000042"
    _write(
        "appeal_create.json",
        AppealCreate(reason="నేను ఎవరినీ బాధపెట్టాలని అనుకోలేదు. దయచేసి మళ్ళీ చూడండి."),
    )
    _write(
        "appeal_out.json",
        AppealOut(
            id=_appeal_id,
            message_id=_appeal_message,
            status=AppealStatus.OVERTURNED,
            reason="నేను ఎవరినీ బాధపెట్టాలని అనుకోలేదు. దయచేసి మళ్ళీ చూడండి.",
            created_at="2026-12-24T09:00:00Z",
            resolved_at="2026-12-24T11:30:00Z",
            outcome_notice="సమీక్ష తర్వాత మీ సందేశం పంపబడింది.",
            outcome_notice_language="te",
        ),
    )
    _write("appeal_resolve_in.json", AppealResolveIn(outcome="overturned", note="A kind reply."))
    _write(
        "appeal_resolve_out.json",
        AppealResolveOut(
            appeal=AppealRecord(
                id=_appeal_id,
                message_id=_appeal_message,
                appellant_id="7d1e2f30-4a5b-4c6d-8e7f-9a0b1c2d3e4f",
                appellant_display_name="Lakshmi",
                status=AppealStatus.OVERTURNED,
                reason="నేను ఎవరినీ బాధపెట్టాలని అనుకోలేదు. దయచేసి మళ్ళీ చూడండి.",
                created_at="2026-12-24T09:00:00Z",
                resolved_at="2026-12-24T11:30:00Z",
                resolved_by="2c3d4e5f-6a7b-4c8d-9e0f-1a2b3c4d5e6f",
                resolution_note="A kind reply.",
            ),
            message_status="sent",
            notice_sent=True,
        ),
    )
    # Week 13: family onboarding, and photos.
    _write(
        "family_setup_in.json",
        FamilySetupIn(
            client_request_id="6f1d2a40-7b1c-4e0a-9c53-0d2f4a9b1e77",
            name="Lakshmi",
            preferred_language="te",
            circle_ids=["0190f0f0-0000-7000-8000-0000000000c1"],
            photo_consent=True,
            my_name="Ravi",
        ),
    )
    _write(
        "family_setup_out.json",
        FamilySetupOut(
            user_id="0190f0f0-0000-7000-8000-0000000000e1",
            name="Lakshmi",
            claim_code="q7Xk2mVn9RtYb4LwPzC8sHdJfG3aEu5oIxN1vBcT6yA",
            expires_at="2026-12-31T10:00:00Z",
            qr_png="data:image/png;base64,iVBORw0KGgo=",
            circle_ids_joined=["0190f0f0-0000-7000-8000-0000000000c1"],
        ),
    )
    _write(
        "photo_out.json",
        PhotoOut(
            photo_url="/people/photo/0190f0f0-0000-7000-8000-0000000000f1?key=example",
            expires_at="2026-12-27T00:00:00Z",
        ),
    )
    _write(
        "people_list.json",
        PeopleList(
            items=[
                Person(
                    id="0190f0f0-0000-7000-8000-0000000000e1",
                    name="Lakshmi",
                    photo_url="/people/photo/0190f0f0-0000-7000-8000-0000000000f1?key=example",
                ),
                Person(id="0190f0f0-0000-7000-8000-0000000000e2", name="Ravi", photo_url=None),
            ]
        ),
    )
    # Week 14: the festival and event calendar.
    reminder = "Tomorrow is Sankranti. Please join the prayer at six in the evening."
    create = EventCreate(
        date="2027-01-14",
        start_time="18:00:00",
        titles=EventTitles(en="Sankranti", te="సంక్రాంతి", hi="संक्रांति"),
        place="Main hall",
        circle_id=None,
        reminder_text=reminder,
        reminder_due_at="2027-01-13T18:00:00+05:30",
    )
    _write("event_create.json", create)
    update = EventUpdate(place=None, start_time="18:30:00")
    path = FIXTURES_DIR / "event_update.json"
    body = {
        "contract_version": update.contract_version,
        **update.model_dump(mode="json", exclude_unset=True),
    }
    path.write_text(
        json.dumps(body, indent=2, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8"
    )
    print(f"wrote {path.relative_to(Path.cwd())}")
    _write("event_publish.json", EventPublish(accept_missing_audio=False))
    admin_out = EventAdminOut(
        id="0190f0f0-0000-7000-8000-00000000ee01",
        date="2027-01-14",
        start_time="18:00:00",
        titles=create.titles,
        place="Main hall",
        circle_id=None,
        reminder_text=reminder,
        reminder_due_at="2027-01-13T18:00:00+05:30",
        status="draft",
        reminder_state="not_scheduled",
        reminder_will_be_sent=True,
        languages=[
            EventLanguageOut(
                language="en",
                title="Sankranti",
                text=reminder,
                has_audio=False,
                degraded_reason="text_only",
            ),
            EventLanguageOut(
                language="te", title="సంక్రాంతి", text="[te] " + reminder, has_audio=True
            ),
            EventLanguageOut(
                language="hi",
                title="संक्रांति",
                text=None,
                has_audio=False,
                degraded_reason="tts_skipped",
            ),
        ],
        created_by="0190f0f0-0000-7000-8000-00000000ad01",
        created_at="2027-01-02T04:00:00Z",
    )
    _write("event_admin_out.json", admin_out)
    _write("event_admin_list.json", EventAdminList(items=[admin_out]))
    seen = EventOut(
        id="0190f0f0-0000-7000-8000-00000000ee01",
        date="2027-01-14",
        start_time="18:00:00",
        title="సంక్రాంతి",
        place="Main hall",
        status="published",
        reminder=EventReminderOut(
            text="[te] " + reminder, language="te", translated=True, has_audio=True
        ),
    )
    _write("event_out.json", seen)
    _write("event_list.json", EventList(items=[seen]))

    _write_pranams()


def _write_pranams() -> None:
    """The Pranam Wall (contracts/chat/pranams.py)."""
    sent_at = "2026-12-29T09:00:00Z"
    shown_at = "2026-12-29T10:00:00Z"
    message_id = "a1b2c3d4-0000-4000-8000-000000000035"
    mine = MyPranam(
        id="6c1d0e3f-4a52-4b7c-8d9e-0f2a3b4c5d6e",
        state=MyPranamState.BEING_CHECKED,
        sent_at=sent_at,
    )
    card = PranamAnnouncement(
        message_id=message_id,
        text="ఆదివారం సత్సంగం ఉదయం పది గంటలకు.",
        language="te",
        translated=True,
        audio=MediaRef(uri="media:example", format=AudioFormat.WAV_PCM16, duration_ms=3100),
        published_at=sent_at,
        my_pranam=mine,
    )
    words = PranamWords(text="నమస్కారం స్వామీజీ.", language="te", translated=False)
    _write(
        "pranam_create.json",
        PranamCreate(
            media_ref=MediaRef(uri="media:example", format=AudioFormat.WEBM_OPUS, duration_ms=4200),
            source_lang="te",
            client_request_id=_CLIENT_MSG_ID,
        ),
    )
    _write("pranam_approve.json", PranamApprove(show_words=True))
    _write("pranam_reason_in.json", PranamReasonIn(reason=PranamReason.UNCLEAR))
    _write("pranam_mine.json", mine)
    _write("pranam_announcement_list.json", PranamAnnouncementList(items=[card], has_more=False))
    _write(
        "pranam_wall.json",
        PranamWall(
            announcement=card,
            items=[
                PranamTile(
                    id="7d2e1f40-5b63-4c8d-9e0f-1a3b4c5d6e7f",
                    display_name="Lakshmi",
                    seconds=4,
                    shown_at=shown_at,
                    words=words,
                    is_mine=False,
                )
            ],
        ),
    )
    item = PranamReviewItem(
        id="7d2e1f40-5b63-4c8d-9e0f-1a3b4c5d6e7f",
        state=ReviewState.WAITING,
        display_name="Lakshmi",
        seconds=4,
        sent_at=sent_at,
        is_mine=False,
        transcript="నమస్కారం స్వామీజీ.",
        transcript_language="te",
        english="Salutations, Swamiji.",
        advice=PranamAdvice(
            label=ModerationLabel.A_DEVOTIONAL, action=ModerationAction.ALLOW, confidence=0.9
        ),
        announcement=ReviewedAnnouncement(
            message_id=message_id,
            text="Satsang on Sunday at ten in the morning.",
            language="en",
            published_at=sent_at,
        ),
    )
    _write("pranam_review_item.json", item)
    _write("pranam_review_list.json", PranamReviewList(items=[item]))


if __name__ == "__main__":
    main()
