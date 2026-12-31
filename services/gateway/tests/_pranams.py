"""Rows the pranam tests share: people, circles, one announcement and its copies, recordings."""

import uuid
from datetime import UTC, datetime

from app.db.models import Circle, MediaObject, Membership, Message
from app.db.models import User as DbUser
from app.db.pranams import create_pranam, finish_checking
from app.db.repository import create_message_with_created_flag


def person(db, name="Lakshmi", role="elder", language="te") -> DbUser:
    user = DbUser(name=name, preferred_language=language, role=role)
    db.add(user)
    db.commit()
    return user


def circle(db, *members: DbUser, kind="announcement") -> Circle:
    owner = members[0] if members else person(db, "Owner", "admin")
    row = Circle(name=f"circle {uuid.uuid4().hex[:8]}", kind=kind, created_by=owner.id)
    db.add(row)
    db.flush()
    for member in members:
        db.add(Membership(circle_id=row.id, user_id=member.id))
    db.commit()
    return row


def announcement(
    db, *circles: Circle, text="Satsang on Sunday", author=None, status="delivered", source="en"
) -> list[Message]:
    """One announcement as `publish_announcement` stores it: a text message per circle, all in one
    transaction, so their author, text and time are the same. In the order of `circles`."""
    author = author or person(db, "Office", "admin")
    copies = []
    for target in circles:
        message, _ = create_message_with_created_flag(
            db,
            author_id=author.id,
            target_type="circle",
            target_circle_id=target.id,
            kind="text",
            text=text,
            source_lang=source,
            client_msg_id=uuid.uuid4(),
            undo_expires_at=datetime.now(UTC),
        )
        message.status = status
        copies.append(message)
    db.commit()
    return copies


def recording(db, owner: DbUser, size=10) -> MediaObject:
    media = MediaObject(
        author_id=owner.id,
        format="wav_pcm16",
        sha256_hex=uuid.uuid4().hex + uuid.uuid4().hex,
        size_bytes=size,
    )
    db.add(media)
    db.commit()
    return media


def pranam(db, message: Message, author=None, **fields):
    """A `received` pranam with its own recording."""
    author = author or person(db)
    values = {
        "message_id": message.id,
        "author_id": author.id,
        "client_request_id": uuid.uuid4(),
        "media_object_id": recording(db, author).id,
        "duration_ms": 4000,
        **fields,
    }
    row = create_pranam(db, **values)
    db.commit()
    return row


def waiting(db, message: Message, author=None, **fields):
    row = pranam(db, message, author, **fields)
    assert finish_checking(db, row.id)
    db.commit()
    db.refresh(row)
    return row
