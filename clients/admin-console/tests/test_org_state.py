"""
The organisation pages' state: what an admin sees and what a click does.

Same arrangement as test_console_state.py -- Reflex allows State instantiation
under pytest, so handlers are called directly -- over FixtureOrgSource, whose
rules are held to the real routes' by test_org_source.py. What is asserted is
behaviour that matters to the person at the screen: the person is added (the
feature's "done when") and no 30-day session token is kept or shown, a refused action says why and
keeps what was typed, a dangerous step asks twice, and an announcement cannot
be sent without being read back first.
"""

from __future__ import annotations

import pytest
from admin_console.org import announce, circles, context, members
from admin_console.org.source import FixtureOrgSource
from admin_console.source import SourceError


@pytest.fixture
def source():
    fresh = FixtureOrgSource()
    context.set_source(fresh)
    yield fresh
    context.set_source(None)


def _state(cls, source):
    state = cls()
    state.load()
    return state


# --- Members ---------------------------------------------------------------------------------
def test_an_admin_adds_a_person_and_the_session_token_is_not_kept(source, monkeypatch) -> None:
    """The gateway hands back a 30-day, unrevocable session token when it creates a person. Until
    the single-use claim exists the console must drop it: not shown, not in state, not as a QR."""
    handed_back = []
    real_create = source.create_user

    def create_and_record(body):
        created = real_create(body)
        handed_back.append(created.access_token)
        return created

    monkeypatch.setattr(source, "create_user", create_and_record)
    state = _state(members.MembersState, source)
    notices = next(c for c in state.circles if c.kind == "announcement")
    state.set_form_name("  Meera Joshi ")
    state.set_form_language("hi")
    state.toggle_circle(notices.id, True)

    state.create_member()

    assert state.banner_is_error is False and "Meera Joshi has been added" in state.banner
    assert members.SIGN_IN_NEXT in state.banner, "says how to sign them in on their phone"
    assert any(u.name == "Meera Joshi" for u in state.users)
    assert handed_back and handed_back[0], "the source did return a token"
    assert handed_back[0] not in str(state.dict()), "and the page kept none of it"
    assert state.form_name == "" and not any(c.ticked for c in state.circles), "form is cleared"
    assert any(m.name == "Meera Joshi" for m in source.list_members(notices.id))


APP = "https://app.example.org"


def _person(state, name="Kamala Devi"):
    return next(u for u in state.users if u.name == name)


def test_a_sign_in_qr_is_a_one_time_link_into_the_app(source, monkeypatch) -> None:
    monkeypatch.setenv(members.APP_URL_ENV, APP + "/")
    state = _state(members.MembersState, source)
    kamala = _person(state)

    scroll = state.show_claim(kamala.id)

    assert scroll is not None, "the page scrolls up to the QR, or the press looks like nothing"
    code = state.claim_link.removeprefix(APP + "/claim#claim=")
    assert state.claim_link == f"{APP}/claim#claim={code}" and len(code) >= 16
    assert state.claim_user_id == kamala.id and state.claim_name == "Kamala Devi"
    assert state.claim_qr.startswith("data:image/svg+xml"), "drawn as a QR (segno is installed)"
    assert state.claim_until, "says until when it works"
    assert code not in state.banner, "the code is shown only in the QR box, never in a message"
    assert source.list_actions(limit=5)[0].action.value == "user.issue_claim"


def test_hiding_the_qr_forgets_the_code(source, monkeypatch) -> None:
    monkeypatch.setenv(members.APP_URL_ENV, APP)
    state = _state(members.MembersState, source)
    state.show_claim(_person(state).id)
    code = state.claim_link.rsplit("=", 1)[1]

    state.hide_claim()

    assert (state.claim_user_id, state.claim_link, state.claim_qr, state.claim_until) == ("",) * 4
    assert code not in str(state.dict())


def test_coming_back_to_the_page_does_not_show_an_old_code(source, monkeypatch) -> None:
    monkeypatch.setenv(members.APP_URL_ENV, APP)
    state = _state(members.MembersState, source)
    state.show_claim(_person(state).id)

    state.open_page()

    assert state.claim_link == "" and state.claim_user_id == ""
    assert state.users, "and the list is loaded as usual"


def test_a_new_code_for_someone_replaces_the_one_on_screen(source, monkeypatch) -> None:
    monkeypatch.setenv(members.APP_URL_ENV, APP)
    state = _state(members.MembersState, source)
    state.show_claim(_person(state).id)
    first = state.claim_link
    state.show_claim(_person(state, "Ravi Teja").id)
    assert state.claim_name == "Ravi Teja" and state.claim_link != first


def test_without_the_app_s_address_no_code_is_made(source, monkeypatch) -> None:
    """A QR must open the app; without its address there is nothing useful to draw, and issuing
    anyway would leave a live code (and an audit row) for nobody."""
    monkeypatch.delenv(members.APP_URL_ENV, raising=False)
    state = _state(members.MembersState, source)
    before = len(source.list_actions(limit=50))

    state.show_claim(_person(state).id)

    assert state.banner_is_error and members.APP_URL_ENV in state.banner
    assert state.claim_link == ""
    assert len(source.list_actions(limit=50)) == before, "nothing was issued"


@pytest.mark.parametrize("bad", ["app.example.org", "ftp://app.example.org", "javascript:alert(1)"])
def test_an_app_address_that_is_not_a_web_address_is_refused(source, monkeypatch, bad) -> None:
    monkeypatch.setenv(members.APP_URL_ENV, bad)
    state = _state(members.MembersState, source)
    state.show_claim(_person(state).id)
    assert state.banner_is_error and state.claim_link == ""


def test_a_code_that_could_not_be_issued_says_so(source, monkeypatch) -> None:
    monkeypatch.setenv(members.APP_URL_ENV, APP)
    state = _state(members.MembersState, source)

    def refuse(user_id):
        raise SourceError("The gateway is not answering.")

    monkeypatch.setattr(source, "issue_claim", refuse)
    state.show_claim(_person(state).id)

    assert state.banner_is_error and "not answering" in state.banner
    assert state.claim_link == ""


def test_adding_without_a_name_asks_for_one_and_creates_nothing(source) -> None:
    state = _state(members.MembersState, source)
    before = len(state.users)
    state.set_form_name("   ")
    state.create_member()
    assert state.banner_is_error and "name" in state.banner
    assert len(source.list_users()) == before


def test_a_refused_add_says_why_and_keeps_what_was_typed(source, monkeypatch) -> None:
    state = _state(members.MembersState, source)
    state.set_form_name("Meera")

    def refuse(body):
        raise SourceError("That circle does not exist (any more).")

    monkeypatch.setattr(source, "create_user", refuse)
    state.create_member()

    assert state.banner_is_error and "Meera was not added" in state.banner
    assert "does not exist" in state.banner
    assert state.form_name == "Meera", "nothing typed is lost"


def test_the_page_cannot_issue_a_session_token(source, monkeypatch) -> None:
    """Re-issuing makes a NEW 30-day credential (and logs `user.reissue_token`), so hiding what it
    shows is not enough: nothing on the page may call it -- the sign-in QR included, which must
    use the single-use claim instead."""

    def refuse(user_id):
        raise AssertionError("the Members page asked the gateway for a session token")

    monkeypatch.setattr(source, "reissue_token", refuse)
    monkeypatch.setenv(members.APP_URL_ENV, "https://app.example.org")
    state = _state(members.MembersState, source)
    state.set_form_name("Asha")
    state.create_member()
    state.change_role(state.users[-1].id, "moderator")
    state.show_claim(state.users[-1].id)
    state.hide_claim()
    handlers = [n for n in vars(members.MembersState) if not n.startswith("_")]
    assert not any("token" in n for n in handlers), handlers
    assert "sample-token-" not in str(state.dict()), "the fixture's session-token shape never shows"


def test_changing_a_role_works_and_a_refusal_resets_the_dropdown(source) -> None:
    state = _state(members.MembersState, source)
    admin = next(u for u in state.users if u.role == "admin")
    other = next(u for u in state.users if u.role == "elder")

    state.change_role(other.id, "moderator")
    assert state.banner_is_error is False
    assert next(u for u in state.users if u.id == other.id).role == "moderator"

    state.change_role(admin.id, "elder")  # the only admin
    assert state.banner_is_error and "at least one admin" in state.banner
    assert next(u for u in state.users if u.id == admin.id).role == "admin", "shows what's stored"


def test_a_failed_refresh_keeps_the_list_on_screen(source, monkeypatch) -> None:
    state = _state(members.MembersState, source)
    shown = list(state.users)

    def down():
        raise SourceError("Could not reach the gateway.")

    monkeypatch.setattr(source, "list_users", down)
    state.load()

    assert state.users == shown, "blanking it would read as 'there is nobody'"
    assert state.banner_is_error and "Could not reach" in state.banner


# --- Circles ---------------------------------------------------------------------------------
def test_a_circle_is_made_with_its_kind(source) -> None:
    state = _state(circles.CirclesState, source)
    state.set_new_name("Bhajan Mandali")
    state.set_new_kind("announcement")
    state.create_circle()
    made = next(c for c in state.circles if c.name == "Bhajan Mandali")
    assert made.kind == "announcement" and state.new_name == ""


def test_a_circle_needs_a_name(source) -> None:
    state = _state(circles.CirclesState, source)
    before = len(state.circles)
    state.set_new_name(" ")
    state.create_circle()
    assert state.banner_is_error and len(source.list_circles()) == before


def test_opening_a_circle_lists_its_people_and_offers_only_those_not_in_it(source) -> None:
    state = _state(circles.CirclesState, source)
    satsang = next(c for c in state.circles if c.name == "Evening Satsang")

    state.open_circle(satsang.id)

    names_in = {m.name for m in state.members}
    names_out = {c.name for c in state.candidates}
    assert names_in and names_out and not (names_in & names_out)
    assert names_in | names_out == {u.name for u in source.list_users()}


def test_copying_a_circle_id_says_what_to_do_with_it(source) -> None:
    """The ID is what people paste into Join a circle in the app; the copy happens in the browser,
    so the state's job is the message that says it worked and what comes next."""
    state = _state(circles.CirclesState, source)
    satsang = next(c for c in state.circles if c.name == "Evening Satsang")
    state.open_circle(satsang.id)
    assert state.selected_id == satsang.id, "the share box shows this circle's own ID"

    state.note_copied()

    assert state.banner_is_error is False
    assert "Evening Satsang" in state.banner and "copied" in state.banner
    assert "Join a circle" in state.banner


def test_adding_someone_moves_them_from_the_offer_to_the_circle(source) -> None:
    state = _state(circles.CirclesState, source)
    satsang = next(c for c in state.circles if c.name == "Evening Satsang")
    state.open_circle(satsang.id)
    newcomer = state.candidates[0]

    state.add_member()  # nobody chosen yet
    assert state.banner_is_error

    state.set_add_user(newcomer.id)
    state.add_member()

    assert state.banner_is_error is False
    assert newcomer.name in {m.name for m in state.members}
    assert newcomer.id not in {c.id for c in state.candidates}


def test_removing_someone_asks_first_and_only_removes_them_from_that_circle(source) -> None:
    state = _state(circles.CirclesState, source)
    satsang = next(c for c in state.circles if c.name == "Evening Satsang")
    state.open_circle(satsang.id)
    person = state.members[0]

    state.ask_remove(person.user_id)
    assert state.pending_remove_id == person.user_id
    assert person.user_id in {m.user_id for m in state.members}, "asking removes no one"

    state.cancel_remove()
    assert state.pending_remove_id == ""
    assert person.user_id in {m.user_id for m in state.members}

    state.ask_remove(person.user_id)
    state.set_confirm_text("remove")
    state.confirm_remove()
    assert person.user_id not in {m.user_id for m in state.members}
    assert person.user_id in {u.id for u in source.list_users()}, "still in the community"
    assert "still a member of the community" in state.banner


def test_renaming_a_circle(source) -> None:
    state = _state(circles.CirclesState, source)
    satsang = next(c for c in state.circles if c.name == "Evening Satsang")
    state.open_circle(satsang.id)
    state.set_rename_text("Morning Satsang")
    state.rename()
    assert state.selected_name == "Morning Satsang"
    assert any(c.name == "Morning Satsang" for c in state.circles)
    state.set_rename_text("  ")
    state.rename()
    assert state.banner_is_error and state.selected_name == "Morning Satsang"


# --- Announcements ---------------------------------------------------------------------------
def test_an_announcement_cannot_be_sent_without_being_checked_first(source) -> None:
    state = _state(announce.AnnounceState, source)
    state.set_text("Satsang moves to 6 pm.")
    sent_before = len(source.list_actions(limit=50))

    state.send()  # skipped the check

    assert len(source.list_actions(limit=50)) == sent_before and not state.reviewing


def test_the_check_shows_where_it_goes_and_how_many_will_get_it(source) -> None:
    state = _state(announce.AnnounceState, source)
    state.set_text("Satsang moves to 6 pm.")

    state.check()

    assert state.reviewing and state.target_words == "all 1 announcement circle"
    assert state.audience == 3  # the three people seeded into Notices


def test_a_blank_announcement_is_not_checked(source) -> None:
    state = _state(announce.AnnounceState, source)
    state.set_text("   ")
    state.check()
    assert state.banner_is_error and not state.reviewing


def test_sending_posts_once_clears_the_page_and_lists_it_under_recent(source) -> None:
    state = _state(announce.AnnounceState, source)
    state.set_text("Satsang moves to 6 pm.")
    state.check()

    state.send()

    assert state.banner_is_error is False and "Sent to 1 circle" in state.banner
    assert state.text == "" and not state.reviewing
    assert len(state.recent) == 1 and "Notices" in state.recent[0].where


def test_a_failed_send_keeps_the_text_and_the_request_id_so_a_retry_posts_once(
    source, monkeypatch
) -> None:
    state = _state(announce.AnnounceState, source)
    state.set_text("Satsang moves to 6 pm.")
    state.check()
    request_id = state.request_id
    real = source.publish_announcement
    calls = []

    def flaky(body):
        calls.append(body.client_msg_id)
        if len(calls) == 1:
            raise SourceError("The gateway did not answer within 10 s. Nothing was changed.")
        return real(body)

    monkeypatch.setattr(source, "publish_announcement", flaky)
    state.send()
    assert state.banner_is_error and state.text and state.request_id == request_id

    state.send()
    assert len(set(calls)) == 1, "the retry carries the same id, so it cannot post twice"
    assert state.text == ""


def test_editing_after_the_check_goes_back_to_composing(source) -> None:
    state = _state(announce.AnnounceState, source)
    state.set_text("one")
    state.check()
    assert state.reviewing
    state.set_text("one, edited")
    assert not state.reviewing, "a changed message must be checked again"


def test_one_circle_can_be_chosen_instead_of_everyone(source) -> None:
    state = _state(announce.AnnounceState, source)
    notices = state.destinations[0]
    state.set_text("hello")
    state.set_target(notices.id)
    state.check()
    assert state.target_words == "“Notices”"
    state.send()
    assert "Sent to 1 circle" in state.banner


def test_with_no_announcement_circle_it_points_to_the_circles_page(source) -> None:
    source._circles = {k: v for k, v in source._circles.items() if v.kind.value == "group"}
    state = _state(announce.AnnounceState, source)
    state.set_text("hello")
    state.check()
    assert state.banner_is_error and "Circles page" in state.banner


# --- the pages build -------------------------------------------------------------------------
@pytest.mark.parametrize(
    "build", [members.members_page, circles.circles_page, announce.announce_page]
)
def test_each_page_builds_a_component_tree(build) -> None:
    assert build() is not None


def test_the_pages_are_registered_on_the_console_with_their_own_routes() -> None:
    from admin_console.admin_console import app

    routes = {route.strip("/") for route in app._unevaluated_pages}
    assert {"members", "circles", "announce"} <= routes
    assert "" in routes or "index" in routes, "the review queue is still there"
