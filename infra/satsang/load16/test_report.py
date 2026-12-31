"""The targets of TARGETS.md applied to made-up logs. Run from this folder: python -m pytest -q"""

import json

import report

SEGMENTS = {n: {"t": 100.0 + 4 * n, "dur": 4.0} for n in range(10)}  # seq n is complete at 100+4n


def listener(start=3.0, stalls=(), samples=(), cards=(), asks=()):
    events = [{"ev": "play", "t": 100.0}]
    events += [{"ev": "sample", "t": t, "seq": s, "off": o} for t, s, o in samples]
    events += [{"ev": "card", **c} for c in cards]
    events += [{"ev": "ask", **a} for a in asks]
    started = None if start is None else 100.0 + start
    events.append(
        {"ev": "end", "t": 1300.0, "started_at": started, "stalls": list(stalls), "skips": 0}
    )
    return events


def test_sound_reports_the_worst_listener():
    result = report.sound(
        [
            listener(start=3.0, samples=[(130.0, 5, 1.0)]),
            listener(start=16.0, stalls=[{"at": 1, "s": 1}, {"at": 9, "s": 2}]),
        ],
        SEGMENTS,
    )
    assert result["started_in_15s"] == 1
    assert result["max_start_s"] == 16.0
    assert result["max_stalls"] == 2
    # the moment 1 s into segment 5 left the publisher at 120 - 3 = 117, and it is now 130
    assert result["max_behind_s"] == 13.0


def test_a_listener_who_never_starts_fails_the_start_target():
    result = report.sound([listener(start=None)], SEGMENTS)
    assert result["started_in_15s"] == 0
    assert result["never_started"] == 1


def card(t, own, card_id="c1"):
    return {"t": t, "id": card_id, "own": own}


def test_captions_count_only_words_in_the_listeners_language_within_25_s():
    listeners = [
        listener(cards=[card(218.0, False), card(224.0, True)]),
        listener(cards=[card(218.0, False), card(240.0, True)]),
        listener(cards=[]),
    ]
    (result,) = report.captions(listeners, [{"id": "c1", "t_show": 200.0}])
    assert result["own_within_25s"] == 1
    assert result["any_within_25s"] == 2
    assert result["listeners"] == 3
    assert result["met"] is False


def test_captions_met_at_95_in_100():
    listeners = [listener(cards=[card(220.0, True)])] * 57 + [listener()] * 3
    (result,) = report.captions(listeners, [{"id": "c1", "t_show": 200.0}])
    assert result["met"] is True


def question(ticket, asker, status="queued", verdict=True):
    return {"ticket": ticket, "asker": asker, "status": status, "verdict": verdict}


def state(t, questions):
    return {"ev": "state", "t": t, "questions": questions}


def test_a_refused_ask_and_a_question_without_a_verdict_are_both_lost():
    listeners = [
        listener(asks=[{"t": 1, "status": 201, "asker": "a"}]),
        listener(asks=[{"t": 2, "status": 409, "asker": "b"}]),
        listener(asks=[{"t": 3, "status": 201, "asker": "c"}]),
    ]
    final = {"q1": question(1, "a"), "q3": question(2, "c", "received", False)}
    result = report.questions(listeners, [state(10, final)], queues=[])
    assert result["asked"] == 3
    assert result["lost"] == 2


def test_a_question_the_gateway_gave_up_on_is_lost_although_it_has_an_event():
    # the 10-minute sweep fails a question and writes a system HOLD event beside it
    listeners = [listener(asks=[{"t": 1, "status": 201, "asker": "a"}])]
    final = {"q1": question(1, "a", "failed", True)}
    result = report.questions(listeners, [state(700, final)], queues=[])
    assert result["lost"] == 1
    assert result["failed"] == 1


def test_a_question_listed_without_a_verdict_and_out_of_order_are_counted():
    final = {"q1": question(1, "a"), "q2": question(2, "b", "queued", False)}
    result = report.questions([], [state(10, final)], queues=[{"t": 5, "ids": ["q2", "q1"]}])
    assert result["shown_without_verdict"] == 1
    assert result["snapshots_out_of_order"] == 1


def test_a_verdict_that_arrives_after_the_question_was_listed_does_not_excuse_it():
    states = [
        state(6, {"q1": question(1, "a", "queued", False)}),
        state(60, {"q1": question(1, "a")}),
    ]
    result = report.questions([], states, queues=[{"t": 5, "ids": ["q1"]}])
    assert result["shown_without_verdict"] == 1


def test_messages_are_held_to_quiet_plus_one_job():
    sent = [{"id": "m1", "t": 0.0, "status": 200}, {"id": "m2", "t": 100.0, "status": 200}]
    done = {"m1": 45.0, "m2": 300.0}
    result = report.messages(sent, done, quiet_s=40.0, job_s=10.0)
    assert result["bound_s"] == 50.0
    assert result["over"] == 1
    assert result["worst_s"] == 200.0


def test_a_message_that_never_finishes_is_over():
    result = report.messages([{"id": "m1", "t": 0.0, "status": 200}], {}, 40.0, 10.0)
    assert result["over"] == 1
    assert result["unfinished"] == 1


def test_the_chrome_pages_are_reported_beside_the_sixty_not_among_them(tmp_path, capsys):
    def write(path, events):
        path.parent.mkdir(exist_ok=True)
        path.write_text("".join(json.dumps(e) + "\n" for e in events), encoding="utf-8")

    write(tmp_path / "driver.jsonl", [{"ev": "card", "id": "c1", "t_show": 200.0}])
    write(tmp_path / "listeners" / "0.jsonl", listener(cards=[card(220.0, True)]))
    failed = {"ev": "fail", "t": 101.0, "what": "player", "kind": "media"}
    write(
        tmp_path / "chrome" / "0.jsonl", [*listener(start=16.0, cards=[card(230.0, True)]), failed]
    )
    report.run_report(tmp_path)
    result = json.loads(capsys.readouterr().out)
    assert result["sound"]["listeners"] == 1
    assert result["captions"][0]["own_within_25s"] == 1
    assert result["chrome"]["sound"]["max_start_s"] == 16.0
    assert result["chrome"]["captions"][0]["own_within_25s"] == 0
    assert result["chrome"]["failures"] == [{"what": "player", "kind": "media"}]
