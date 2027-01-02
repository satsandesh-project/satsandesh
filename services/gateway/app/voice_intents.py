"""What was said, in English, Hindi or Telugu: is it "send a message to <someone>", and who?

The speech service returns the words of one language (the one it was told to expect), but people
mix: a Telugu speaker says the English word "message". So the intent words of all three languages
are checked on every transcript, whatever language was expected.

`parse(transcript)` answers `Intent("send_message", name)` where `name` is the words left once
the intent words, fillers and case endings are taken out, or `Intent(None, "")` when no command is
in the words at all. A command with no name left ("send a message") is still a send_message
with an empty name; the caller asks who.

Case endings: Hindi puts a separate word after the name ("Lakshmi ko"), Telugu fuses the ending
onto it ("Lakshmiki"). The Telugu endings are cut off the last word, and `name_variants` also
offers the uncut word, because some names end in what looks like an ending.

The word lists are written by an AI assistant and have not been read by native speakers; the
tests pin the sentences below, and a native reader should add the ones people really say.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass

# Words that mean "send / message / tell / write", in all three languages.
_INTENT_WORDS = {
    # English
    "send", "sending", "message", "messages", "msg", "text", "tell", "write", "voice", "note",
    # Hindi and Telugu words as the speech service sometimes spells them in Latin letters
    "pampu", "pampandi", "pampinchu", "bhejo", "bhejna", "bhejiye", "sandesh", "sandesham",
    # Hindi
    "भेज", "भेजो", "भेजना", "भेजिए", "भेजें", "भेजूं", "संदेश", "सन्देश", "मैसेज", "मेसेज",
    "बताओ", "बताइए", "बोलो", "लिखो", "लिखना", "संदेशा",
    # Telugu
    "పంపు", "పంపండి", "పంపాలి", "పంపించు", "పంపించండి", "పంపుము", "సందేశం", "సందేశాన్ని",
    "మెసేజ్", "మెసెజ్", "మెసేజి", "చెప్పు", "చెప్పండి", "రాయి", "రాయండి", "రాయాలి",
}  # fmt: skip
# Words that carry no name.
_FILLERS = {
    # English
    "a", "an", "the", "to", "for", "please", "can", "could", "you", "i", "want", "would", "like",
    "my", "me", "now", "will", "shall", "let", "us", "send", "something", "that", "and", "message",
    "ki", "ku", "ko", "ke", "hey", "ok", "okay", "kindly", "need", "must", "do", "it", "one", "new",
    # Hindi
    "को", "से", "के", "का", "की", "लिए", "कृपया", "मुझे", "मैं", "एक", "है", "हैं", "करना", "चाहता",
    "चाहती", "चाहिए", "जी", "अब", "ज़रा", "जरा", "तो", "ही", "नया",
    # Telugu
    "గారు", "గారికి", "గారిని", "గారి", "జీ", "దయచేసి", "ఒక", "నేను", "నాకు", "కావాలి", "చేయాలి", "కోసం", "ఇప్పుడు", "కొత్త", "అని",
}  # fmt: skip
# Words a person may add to a group's name: "the Family group". Kept in the name as heard, since a
# group can be called "Satsang Group"; `name_variants` also offers the name without them.
_GROUP_WORDS = {
    "group", "circle", "grup", "ग्रुप", "समूह", "मंडली", "గ్రూప్", "గ్రూపు", "గ్రూప్కి", "గ్రూపుకి",
    "గ్రూపుకు", "సమూహం", "సమూహానికి",
}  # fmt: skip
_TELUGU_ENDINGS = ("గారికి", "గారిని", "గారు", "కి", "కు", "ని", "ను", "తో", "కోసం")


@dataclass(frozen=True)
class Intent:
    kind: str | None  # "send_message" or None
    name: str  # the words that name the person; "" when none were said

    @property
    def name_variants(self) -> list[str]:
        """The name as heard, with a Telugu case ending cut off the last word, and without a word
        that only says it is a group."""
        if not self.name:
            return []
        variants = [self.name]
        words = self.name.split()
        last = words[-1]
        for ending in _TELUGU_ENDINGS:
            if last.endswith(ending) and len(last) > len(ending) + 1:
                variants.append(" ".join([*words[:-1], last[: -len(ending)]]))
                break
        bare = [w for w in words if w not in _GROUP_WORDS and w not in ("కి", "కు")]
        if bare and len(bare) < len(words):
            variants.append(" ".join(bare))
        return variants


def _tokens(transcript: str) -> list[str]:
    text = unicodedata.normalize("NFC", transcript).casefold()
    # Not `\w`: it leaves out the vowel signs of Devanagari and Telugu and would cut words apart.
    # The danda ("।") is punctuation here too.
    kept = (" " if unicodedata.category(ch)[0] in "PSZC" else ch for ch in text)
    return "".join(kept).split()


def _is_intent_word(token: str) -> bool:
    if token in _INTENT_WORDS:
        return True
    # inflections: భేజ... Hindi and Telugu verbs carry endings the list does not spell out
    return any(
        len(word) >= 3 and token.startswith(word) and _is_indic(word) for word in _INTENT_WORDS
    )


def _is_indic(text: str) -> bool:
    return any("\u0900" <= ch <= "\u097f" or "\u0c00" <= ch <= "\u0c7f" for ch in text)


def parse(transcript: str) -> Intent:
    tokens = _tokens(transcript)
    if not any(_is_intent_word(t) for t in tokens):
        return Intent(None, "")
    kept = [t for t in tokens if not _is_intent_word(t) and t not in _FILLERS]
    return Intent("send_message", " ".join(kept))
