"""What is said, in three languages: is it "send a message to <someone>", and who."""

import pytest

from app.voice_intents import Intent, parse

SENTENCES = [
    # English
    ("Send a message to Lakshmi", "lakshmi"),
    ("please send message to Lakshmi Rao.", "lakshmi rao"),
    ("Can you send a text to Raju", "raju"),
    ("message Raju", "raju"),
    ("tell Sita", "sita"),
    ("I want to send a voice message to Aunt Sita", "aunt sita"),
    # Hindi
    ("लक्ष्मी को संदेश भेजो।", "लक्ष्मी"),
    ("मुझे राजू को मैसेज भेजना है", "राजू"),
    ("संदेश भेजो सीता को", "सीता"),
    ("राजू जी को बताओ", "राजू"),
    # Telugu
    ("రాముకి మెసేజ్ పంపు", "రాముకి"),
    ("లక్ష్మికి సందేశం పంపండి", "లక్ష్మికి"),
    ("నాకు సీతకు సందేశం పంపాలి", "సీతకు"),
    ("మెసేజ్ పంపు లక్ష్మికి", "లక్ష్మికి"),
    ("లక్ష్మి గారికి మెసేజ్ పంపండి", "లక్ష్మి"),
    # a Telugu speaker using the English word
    ("Lakshmi ki message pampu", "lakshmi"),
]


@pytest.mark.parametrize(("said", "name"), SENTENCES)
def test_a_send_command_gives_the_name_left_over(said, name):
    intent = parse(said)

    assert intent.kind == "send_message"
    assert intent.name == name


@pytest.mark.parametrize(
    "said",
    [
        "what is the time",
        "hello",
        "सीता से बात करो",
        "సీతతో మాట్లాడు",
        "play a bhajan",
        "",
        "   ",
        "...",
    ],
)
def test_words_with_no_command_in_them_are_not_a_command(said):
    assert parse(said) == Intent(None, "")


@pytest.mark.parametrize("said", ["send a message", "संदेश भेजो", "సందేశం పంపు"])
def test_a_command_without_a_name_is_still_a_command_with_an_empty_name(said):
    intent = parse(said)

    assert intent.kind == "send_message" and intent.name == "" and intent.name_variants == []


def test_a_telugu_ending_is_cut_off_but_the_uncut_word_is_kept_too():
    assert parse("లక్ష్మికి సందేశం పంపండి").name_variants == ["లక్ష్మికి", "లక్ష్మి"]
    assert parse("రాముకి మెసేజ్ పంపు").name_variants == ["రాముకి", "రాము"]


def test_a_short_word_that_only_looks_like_an_ending_is_left_alone():
    assert Intent("send_message", "కి").name_variants == ["కి"]


def test_english_names_get_no_telugu_endings_cut():
    assert parse("send a message to Ramesh").name_variants == ["ramesh"]


def test_the_danda_and_other_punctuation_do_not_split_words():
    assert parse("लक्ष्मी को संदेश भेजो।").name == "लक्ष्मी"
    assert parse("Send a message to Lakshmi!?").name == "lakshmi"


@pytest.mark.parametrize(
    ("said", "name"),
    [
        ("Send a message to the Family group", "family"),
        ("फैमिली ग्रुप को संदेश भेजो", "फैमिली"),
        ("ఫ్యామిలీ గ్రూప్\u200cకి మెసేజ్ పంపు", "ఫ్యామిలీ"),
    ],
)
def test_the_word_group_may_be_left_out_of_the_name(said, name):
    variants = parse(said).name_variants
    assert name in variants and len(variants) > 1  # the name as heard is still offered


def test_a_command_that_only_says_group_keeps_the_word():
    assert parse("Send a message to the group").name_variants == ["group"]
