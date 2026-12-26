"""Where the library page gets its data: sample data (the default) or the gateway's
`/admin/library` routes (contracts/chat/library.py), chosen as in org/source.py."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Protocol

import httpx
from pydantic import ValidationError

from admin_console.org.source import _detail_text
from admin_console.source import GatewayQueueSource, SourceError, build_source_from_env
from contracts.chat.karaoke import SongList, SongSummary
from contracts.chat.library import (
    LIBRARY_AUDIO_TYPES,
    LIBRARY_IMAGE_TYPES,
    MAX_LIBRARY_MEDIA_BYTES,
    LibraryItem,
    LibraryItemCreate,
    LibraryItemList,
    LibraryItemPatch,
    LibraryItemSaved,
    LibraryKind,
    LibraryMediaOut,
)

MAX_BYTES = MAX_LIBRARY_MEDIA_BYTES  # 5 MB
IMAGE_TYPES = LIBRARY_IMAGE_TYPES
AUDIO_TYPES = LIBRARY_AUDIO_TYPES


class LibraryError(SourceError):
    """What went wrong, in words to show the admin as they are."""


def validate_upload(content_type: str | None, size: int) -> str:
    """The type in its plain form, or a LibraryError. Runs before anything is sent."""
    plain = (content_type or "").split(";")[0].strip().lower()
    if plain not in IMAGE_TYPES + AUDIO_TYPES:
        raise LibraryError(
            "Choose a JPEG, PNG or WebP picture, or an MP3, Ogg, MP4 or WebM recording."
        )
    if size == 0:
        raise LibraryError("That file is empty.")
    if size > MAX_BYTES:
        raise LibraryError(f"That file is too big. The limit is {MAX_BYTES // 1_000_000} MB.")
    return plain


class LibrarySource(Protocol):
    label: str

    def list_items(self) -> list[LibraryItem]: ...
    def create_item(
        self, kind, titles, category, media_bytes=None, content_type=None, karaoke_song_id=None
    ) -> LibraryItem: ...
    def patch_item(self, item_id, titles=None, category=None, approved=None) -> LibraryItem: ...
    def fetch_media(self, media_ref: str) -> tuple[bytes, str]: ...
    def list_karaoke_songs(self) -> list[SongSummary]: ...


def _words(exc: ValidationError) -> str:
    return "That was not accepted: " + "; ".join(e["msg"] for e in exc.errors())


def _check_new(kind, titles, category, data, content_type, song_id):
    """Everything checkable before sending, so a refused item leaves no uploaded file behind."""
    kind, plain = LibraryKind(kind), None
    if kind is LibraryKind.BHAJAN:
        if data is not None:
            raise LibraryError("A bhajan takes a song from the list, not a file.")
    elif data is None:
        raise LibraryError("Choose a file first.")
    else:
        plain = validate_upload(content_type, len(data))
        if kind is LibraryKind.IMAGE and plain not in IMAGE_TYPES:
            raise LibraryError("A picture item needs a picture file.")
    ref = None if kind is LibraryKind.BHAJAN else "library:pending"
    try:
        body = LibraryItemCreate(
            kind=kind, titles=titles, category=category, media_ref=ref, karaoke_song_id=song_id
        )
    except ValidationError as exc:
        raise LibraryError(_words(exc)) from exc
    return body, plain


class SampleLibrarySource:
    label = "Sample data (not connected to a gateway)"

    def __init__(self) -> None:
        self._items: dict[str, LibraryItem] = {}
        self._files: dict[str, tuple[bytes, str]] = {}
        song = SongSummary(id="sample-song", title="Daya Karo", language="hi", duration_s=180)
        self._songs = [song]
        self._add("image", {"en": "Om", "te": "ఓం"}, "Festivals", "library:sample-image")
        self._add("greeting", {"en": "Good morning"}, "Daily", "library:sample-greeting")
        self._add("bhajan", {"en": "Daya Karo"}, "Bhajans", None, song.id)

    def _add(self, kind, titles, category, media_ref, song_id=None) -> LibraryItem:
        now = datetime.now(UTC)
        item = LibraryItem(
            id=str(uuid.uuid4()), kind=kind, titles=titles, category=category,
            media_ref=media_ref, karaoke_song_id=song_id, approved=False,
            created_at=now, updated_at=now,
        )  # fmt: skip
        self._items[item.id] = item
        return item

    def list_items(self) -> list[LibraryItem]:
        return list(reversed(self._items.values()))

    def create_item(
        self, kind, titles, category, media_bytes=None, content_type=None, karaoke_song_id=None
    ) -> LibraryItem:
        body, plain = _check_new(kind, titles, category, media_bytes, content_type, karaoke_song_id)
        ref = None
        if media_bytes is not None:
            ref = f"library:{uuid.uuid4()}"
            self._files[ref] = (media_bytes, plain)
        return self._add(body.kind, body.titles, body.category, ref, body.karaoke_song_id)

    def patch_item(self, item_id, titles=None, category=None, approved=None) -> LibraryItem:
        item = self._items.get(item_id)
        if item is None:
            raise LibraryError("That item does not exist (any more).")
        body = _patch_body(item, titles, category, approved)
        changes = body.model_dump(exclude={"contract_version"}, exclude_none=True)
        if approved is not None:
            changes["approved_by"] = (item.approved_by or "sample-admin") if approved else None
        item = item.model_copy(update={**changes, "updated_at": datetime.now(UTC)})
        self._items[item_id] = item
        return item

    def fetch_media(self, media_ref: str) -> tuple[bytes, str]:
        if media_ref not in self._files:
            raise LibraryError("The sample items have no file to show.")
        return self._files[media_ref]

    def list_karaoke_songs(self) -> list[SongSummary]:
        return list(self._songs)


def _patch_body(current: LibraryItem, titles, category, approved) -> LibraryItemPatch:
    """The gateway replaces all titles, so send every saved language plus the edits."""
    merged = None if titles is None else {**current.titles, **titles}
    try:
        return LibraryItemPatch(titles=merged, category=category, approved=approved)
    except ValidationError as exc:
        raise LibraryError(_words(exc)) from exc


class GatewayLibrarySource:
    def __init__(self, base_url, token, *, timeout_s=30.0, headers=None, client=None) -> None:
        self.label = f"Gateway — {base_url}"
        self._base, self._timeout, self._client = base_url.rstrip("/"), timeout_s, client
        self._headers = {"Authorization": f"Bearer {token}", **(headers or {})}

    def _send(self, method: str, path: str, *, headers=None, **kwargs) -> httpx.Response:
        if self._client is not None:
            client, url, extra = self._client, path, {}
        else:
            client, url, extra = httpx, f"{self._base}{path}", {"timeout": self._timeout}
        sent = {**self._headers, **(headers or {})}
        try:
            response = client.request(method, url, headers=sent, **extra, **kwargs)
        except httpx.TransportError as exc:
            raise LibraryError(
                f"No answer from the gateway ({type(exc).__name__}). Reload the list to see "
                "whether it was saved before trying again."
            ) from exc
        if response.status_code == 401:
            raise LibraryError("The gateway did not accept this console's token (401).")
        if response.status_code == 403:
            raise LibraryError("This account is not an admin on that gateway (403).")
        if response.status_code >= 400:
            raise LibraryError(_detail_text(response))
        return response

    def _call(self, model, method, path, body=None, **kwargs):
        if body is not None:
            kwargs["json"] = body.model_dump(mode="json", exclude_none=True)
        response = self._send(method, path, **kwargs)
        try:
            return model.model_validate(response.json())
        except ValueError as exc:
            raise LibraryError("The gateway's answer was not understood.") from exc

    def list_items(self) -> list[LibraryItem]:
        return self._call(LibraryItemList, "GET", "/admin/library").items

    def create_item(
        self, kind, titles, category, media_bytes=None, content_type=None, karaoke_song_id=None
    ) -> LibraryItem:
        body, plain = _check_new(kind, titles, category, media_bytes, content_type, karaoke_song_id)
        if media_bytes is not None:
            upload = self._call(
                LibraryMediaOut, "POST", "/admin/library/media",
                content=media_bytes, headers={"Content-Type": plain},
            )  # fmt: skip
            body = body.model_copy(update={"media_ref": upload.media_ref})
        return self._call(LibraryItemSaved, "POST", "/admin/library", body).item

    def patch_item(self, item_id, titles=None, category=None, approved=None) -> LibraryItem:
        current = next((i for i in self.list_items() if i.id == item_id), None)
        if current is None:
            raise LibraryError("That item does not exist (any more).")
        body = _patch_body(current, titles, category, approved)
        return self._call(LibraryItemSaved, "PATCH", f"/admin/library/{item_id}", body).item

    def fetch_media(self, media_ref: str) -> tuple[bytes, str]:
        ref = media_ref.removeprefix("library:")
        response = self._send("GET", f"/library/media/{ref}")
        return response.content, response.headers.get("content-type", "")

    def list_karaoke_songs(self) -> list[SongSummary]:
        return self._call(SongList, "GET", "/karaoke/songs").items


def build_library_source_from_env(env: dict[str, str] | None = None) -> LibrarySource:
    """The same environment as the moderation queue, validated the same way."""
    chosen = build_source_from_env(env)
    if isinstance(chosen, GatewayQueueSource):
        token = chosen._headers["Authorization"].removeprefix("Bearer ")
        extra = {k: v for k, v in chosen._headers.items() if k != "Authorization"}
        return GatewayLibrarySource(chosen._base, token, headers=extra)
    return SampleLibrarySource()


_source: LibrarySource | None = None


def get_source() -> LibrarySource:
    """Chosen on first use, not at import; replaceable by tests."""
    global _source
    if _source is None:
        _source = build_library_source_from_env()
    return _source


def set_source(source: LibrarySource | None) -> None:
    global _source
    _source = source
