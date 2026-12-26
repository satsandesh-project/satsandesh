"""The library page's state: what is listed, what the form holds, what a press does."""

from __future__ import annotations

import asyncio
import base64
import dataclasses
from pathlib import PurePath

import reflex as rx

from admin_console.library.source import LibraryError, get_source

# Browsers are unreliable about a file's type, so the name decides (as on the bhajan page).
TYPES_BY_EXTENSION = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".mp3": "audio/mpeg",
    ".ogg": "audio/ogg",
    ".oga": "audio/ogg",
    ".opus": "audio/ogg",
    ".m4a": "audio/mp4",
    ".mp4": "audio/mp4",
    ".webm": "audio/webm",
}
LANGUAGES = ("te", "hi", "en")
UPLOAD_ID = "library_file"
PREVIEW_LIMIT = 2_000_000  # a recording or greeting larger than this is not embedded


@dataclasses.dataclass
class ItemRow:
    id: str
    kind: str
    heading: str
    title_te: str
    title_hi: str
    title_en: str
    category: str
    approved: bool
    media_ref: str
    song_id: str


@dataclasses.dataclass
class SongRow:
    id: str
    title: str


def _item_row(item) -> ItemRow:
    te, hi, en = (item.titles.get(code, "") for code in LANGUAGES)
    return ItemRow(
        id=item.id,
        kind=item.kind.value,
        heading=en or te or hi or next(iter(item.titles.values())),
        title_te=te,
        title_hi=hi,
        title_en=en,
        category=item.category,
        approved=item.approved,
        media_ref=item.media_ref or "",
        song_id=item.karaoke_song_id or "",
    )


class LibraryState(rx.State):
    items: list[ItemRow] = []
    songs: list[SongRow] = []
    previews: dict[str, str] = {}  # item id -> data: URI, or words to show instead
    preview_kinds: dict[str, str] = {}  # item id -> "image", "audio" or "note"
    error: str = ""
    busy: bool = False

    kind: str = "image"
    title_te: str = ""
    title_hi: str = ""
    title_en: str = ""
    category: str = ""
    song_id: str = ""

    edit_id: str = ""
    edit_te: str = ""
    edit_hi: str = ""
    edit_en: str = ""

    def set_kind(self, value: str) -> None:
        self.kind = value

    def set_title_te(self, value: str) -> None:
        self.title_te = value

    def set_title_hi(self, value: str) -> None:
        self.title_hi = value

    def set_title_en(self, value: str) -> None:
        self.title_en = value

    def set_category(self, value: str) -> None:
        self.category = value

    def set_song_id(self, value: str) -> None:
        self.song_id = value

    def set_edit_te(self, value: str) -> None:
        self.edit_te = value

    def set_edit_hi(self, value: str) -> None:
        self.edit_hi = value

    def set_edit_en(self, value: str) -> None:
        self.edit_en = value

    def load(self) -> None:
        self.error = ""
        self._reload()

    def _reload(self) -> None:
        source = get_source()
        try:
            items = source.list_items()
            songs = source.list_karaoke_songs()
        except LibraryError as exc:
            self.error = str(exc)
            return
        self.items = [_item_row(item) for item in items]
        self.songs = [SongRow(id=song.id, title=song.title) for song in songs]
        self._load_previews()

    async def add(self, files: list[rx.UploadFile]):
        """**Add**: a picture or greeting takes one chosen file, a bhajan the chosen song."""
        self.error = ""
        typed = {"te": self.title_te, "hi": self.title_hi, "en": self.title_en}
        fields = {
            "kind": self.kind,
            "titles": {code: text.strip() for code, text in typed.items() if text.strip()},
            "category": self.category,
        }
        if self.kind == "bhajan":
            if not self.song_id:
                self.error = "Choose the bhajan from the list."
                return
            fields["karaoke_song_id"] = self.song_id
        elif files:
            chosen = files[0]
            name = getattr(chosen, "name", None) or getattr(chosen, "filename", None) or ""
            fields["media_bytes"] = await chosen.read()
            fields["content_type"] = TYPES_BY_EXTENSION.get(PurePath(name).suffix.lower(), "")
        self.busy = True
        yield
        try:
            await asyncio.to_thread(get_source().create_item, **fields)
        except LibraryError as exc:
            self.error = str(exc)
            return
        finally:
            self.busy = False
        self.title_te = self.title_hi = self.title_en = self.category = self.song_id = ""
        self._reload()
        yield rx.clear_selected_files(UPLOAD_ID)

    async def add_bhajan(self):
        """A bhajan has no file, so its button does not go through the upload."""
        async for event in self.add([]):
            yield event

    def _patch(self, item_id: str, **changes) -> bool:
        self.error = ""
        try:
            get_source().patch_item(item_id, **changes)
        except LibraryError as exc:
            self.error = str(exc)
            return False
        self._reload()
        return True

    def approve(self, item_id: str) -> None:
        self._patch(item_id, approved=True)

    def withdraw(self, item_id: str) -> None:
        self._patch(item_id, approved=False)

    def start_edit(self, item_id: str) -> None:
        row = next((item for item in self.items if item.id == item_id), None)
        if row is None:
            return
        self.edit_id, self.error = item_id, ""
        self.edit_te, self.edit_hi, self.edit_en = row.title_te, row.title_hi, row.title_en

    def cancel_edit(self) -> None:
        self.edit_id = ""

    def save_titles(self) -> None:
        """Only the three edited languages are sent; the source keeps any others."""
        typed = {"te": self.edit_te, "hi": self.edit_hi, "en": self.edit_en}
        titles = {code: text.strip() for code, text in typed.items() if text.strip()}
        if not titles:
            self.error = "Type at least one title."
            return
        if self._patch(self.edit_id, titles=titles):
            self.edit_id = ""

    def _load_previews(self) -> None:
        """Fetched here because the browser has no token. A file that cannot be fetched (the
        sample items have none) simply has no preview. A bhajan shows its song's name."""
        kept: dict[str, str] = {}
        kinds: dict[str, str] = {}
        songs = {song.id: song.title for song in self.songs}
        for row in self.items:
            if row.kind == "bhajan":
                kinds[row.id] = "note"
                kept[row.id] = songs.get(row.song_id, "Song not found in the list")
            elif row.id in self.previews:
                kinds[row.id], kept[row.id] = self.preview_kinds[row.id], self.previews[row.id]
            else:
                try:
                    data, content_type = get_source().fetch_media(row.media_ref)
                except LibraryError:
                    continue
                kind = "audio" if content_type.startswith("audio/") else "image"
                if (row.kind == "greeting" or kind == "audio") and len(data) > PREVIEW_LIMIT:
                    kinds[row.id], kept[row.id] = "note", "preview too large"
                else:
                    encoded = base64.b64encode(data).decode("ascii")
                    kinds[row.id], kept[row.id] = kind, f"data:{content_type};base64,{encoded}"
        self.previews, self.preview_kinds = kept, kinds
