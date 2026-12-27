"""Finding a person from a spoken name: spelling variants, other scripts, and two of a name."""

import pytest

from app.voice_match import consonants, match, similarity, sound

LAKSHMIS = ["Lakshmi", "Laxmi", "Lakshmee", "Lakshmi", "లక్ష్మి", "लक्ष्मी"]


def test_one_name_in_three_scripts_and_several_spellings_sounds_the_same():
    assert {sound(n) for n in LAKSHMIS} == {"laksmi"}


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("సీత", "Sita"),
        ("సీత", "Seetha"),
        ("सीता", "Seeta"),
        ("రమేష్", "Ramesh"),
        ("रमेश", "Ramesh"),
        ("వెంకట్", "Venkat"),
        ("కృష్ణ", "Krishna"),
        ("राजू", "Raju"),
        ("రాజు", "Raju"),
        ("Vijay", "Vijai"),
        ("Sathya", "Satya"),
        ("Chandra", "Candra"),
    ],
)
def test_the_same_name_in_another_script_or_spelling_scores_high(a, b):
    assert similarity(a, b) >= 0.85


@pytest.mark.parametrize(
    ("a", "b"),
    [("Lakshmi", "Sunita"), ("రాము", "Raju"), ("Ramu", "Ramesh"), ("Sita", "Gita")],
)
def test_different_names_do_not_score_as_the_same(a, b):
    assert similarity(a, b) < 0.72


def test_hindi_drops_the_last_vowel_and_telugu_keeps_it():
    assert sound("राम") == "ram" and sound("రామ") == "rama"


def test_a_virama_joins_consonants_without_a_vowel():
    assert sound("क्ष") == "ks" and sound("లక్ష్మి") == "laksmi"


def test_doubled_letters_and_long_vowels_fold():
    assert sound("Ramma") == "rama" and sound("Seetha") == "sita"


def test_text_with_no_letters_sounds_like_nothing_and_scores_zero():
    assert sound("123 !?") == "" and similarity("123", "Lakshmi") == 0.0


def test_consonants_are_the_skeleton():
    assert consonants("laksmi") == "lksm"


def _people(spoken, names):
    contacts = [(str(i), n) for i, n in enumerate(names)]
    return [c.name for c in match(spoken, contacts).people]


@pytest.mark.parametrize("spoken", LAKSHMIS)
def test_a_saved_name_is_found_however_it_is_said_or_spelled(spoken):
    assert _people(spoken, ["Raju", "Lakshmi", "Sita"]) == ["Lakshmi"]


def test_a_name_saved_in_telugu_is_found_by_a_latin_spelling():
    assert _people("Lakshmi", ["రాజు", "లక్ష్మి"]) == ["లక్ష్మి"]


def test_a_spoken_first_name_finds_the_whole_saved_name():
    assert _people("Sita", ["Aunt Sita", "Raju"]) == ["Aunt Sita"]


def test_two_people_with_the_same_first_name_are_both_offered():
    assert _people("లక్ష్మి", ["Lakshmi Devi", "Lakshmi Rao", "Raju"]) == [
        "Lakshmi Devi",
        "Lakshmi Rao",
    ]


def test_the_whole_saved_name_beats_names_that_only_share_a_word():
    assert _people("Lakshmi", ["Lakshmi", "Lakshmi Rao"]) == ["Lakshmi"]


def test_saying_the_full_name_picks_that_person():
    assert _people("Lakshmi Rao", ["Lakshmi Devi", "Lakshmi Rao"]) == ["Lakshmi Rao"]


def test_no_one_close_gives_nobody():
    assert _people("Sunita", ["Lakshmi", "Raju"]) == []


def test_no_contacts_gives_nobody():
    assert match("Lakshmi", []).people == []


def test_blank_names_and_repeated_ids_are_ignored():
    contacts = [("1", "  "), ("2", "Lakshmi"), ("2", "Lakshmi")]
    assert [c.contact_id for c in match("Lakshmi", contacts).people] == ["2"]


def test_the_list_offered_is_capped():
    names = [f"Lakshmi {i}" for i in range(9)]
    contacts = [(str(i), n) for i, n in enumerate(names)]
    assert len(match("Lakshmi", contacts, limit=5).people) == 5


def test_ambiguous_says_so():
    assert match("Lakshmi", [("1", "Lakshmi Devi"), ("2", "Lakshmi Rao")]).ambiguous is True
    assert match("Lakshmi", [("1", "Lakshmi")]).ambiguous is False
