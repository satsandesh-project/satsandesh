"""Apply TARGETS.md to a run's logs.

  python report.py baseline <run folder>          -> writes <folder>/../baseline.json
  python report.py <run folder>                   -> prints every target, raw numbers and met or not

A run folder holds listeners/*.jsonl, chrome/*.jsonl (if the browsers ran), driver.jsonl,
watch.jsonl, stats.jsonl, gateway.log and postgres.log, as host.sh leaves them."""

import json
import statistics
import sys
from pathlib import Path

START_S = 15.0
STALLS = 1
BEHIND_S = 45.0
CAPTION_S = 25.0
CAPTION_PERCENT = 95


def sound(listeners, segments):
    starts, stalls, behind, never, unmatched = [], [], [], 0, 0
    for events in listeners:
        play = next((e["t"] for e in events if e["ev"] == "play"), None)
        end = next((e for e in events if e["ev"] == "end"), None)
        if play is None or end is None or end["started_at"] is None:
            never += 1
        else:
            starts.append(end["started_at"] - play)
        stalls.append(len(end["stalls"]) if end else 0)
        for e in events:
            if e["ev"] != "sample":
                continue
            segment = segments.get(e["seq"])
            if segment is None:
                unmatched += 1
                continue
            left_publisher = segment["t"] - (segment["dur"] - e["off"])
            behind.append(e["t"] - left_publisher)
    return {
        "listeners": len(listeners),
        "started_in_15s": sum(1 for s in starts if s <= START_S),
        "never_started": never,
        "max_start_s": round(max(starts), 1) if starts else None,
        "max_stalls": max(stalls, default=0),
        "listeners_over_stall_target": sum(1 for n in stalls if n > STALLS),
        "total_stalls": sum(stalls),
        "max_behind_s": round(max(behind), 1) if behind else None,
        "samples_unmatched": unmatched,
    }


def captions(listeners, cards):
    out = []
    need = -(-len(listeners) * CAPTION_PERCENT // 100)
    for card in cards:
        own_times, any_times = [], []
        for events in listeners:
            seen = [e for e in events if e["ev"] == "card" and e["id"] == card["id"]]
            if seen:
                any_times.append(min(e["t"] for e in seen) - card["t_show"])
            own = [e["t"] for e in seen if e["own"]]
            if own:
                own_times.append(min(own) - card["t_show"])
        within = sum(1 for s in own_times if s <= CAPTION_S)
        out.append(
            {
                "id": card["id"],
                "listeners": len(listeners),
                "own_within_25s": within,
                "any_within_25s": sum(1 for s in any_times if s <= CAPTION_S),
                "own_never": len(listeners) - len(own_times),
                "own_median_s": round(statistics.median(own_times), 1) if own_times else None,
                "own_max_s": round(max(own_times), 1) if own_times else None,
                "met": within >= need,
            }
        )
    return out


def questions(listeners, states, queues):
    """`states` are watch.py's snapshots in time order; `queues` the speaker's list as read."""
    asks = [e for events in listeners for e in events if e["ev"] == "ask"]
    final = states[-1]["questions"] if states else {}
    # A failed question has an event too (the gateway's own HOLD), and is still lost (TARGETS.md).
    reached = {q["asker"] for q in final.values() if q["verdict"] and q["status"] != "failed"}
    lost = [a for a in asks if a["status"] != 201 or a["asker"] not in reached]
    unchecked, out_of_order = set(), 0
    for queue in queues:
        # the first snapshot taken after the list was read: no verdict then means none before
        seen = next((s["questions"] for s in states if s["t"] >= queue["t"]), final)
        unchecked |= {qid for qid in queue["ids"] if not seen.get(qid, {}).get("verdict")}
        tickets = [final[qid]["ticket"] for qid in queue["ids"] if qid in final]
        if tickets != sorted(tickets):
            out_of_order += 1
    return {
        "asked": len(asks),
        "accepted": sum(1 for a in asks if a["status"] == 201),
        "lost": len(lost),
        "failed": sum(1 for q in final.values() if q["status"] == "failed"),
        "shown_without_verdict": len(unchecked),
        "snapshots_out_of_order": out_of_order,
    }


def messages(sent, done, quiet_s, job_s):
    bound = quiet_s + job_s
    took = [done[m["id"]] - m["t"] for m in sent if m["id"] in done]
    unfinished = sum(1 for m in sent if m["id"] not in done)
    return {
        "sent": len(sent),
        "quiet_s": round(quiet_s, 1),
        "job_s": round(job_s, 1),
        "bound_s": round(bound, 1),
        "median_s": round(statistics.median(took), 1) if took else None,
        "worst_s": round(max(took), 1) if took else None,
        "unfinished": unfinished,
        "over": unfinished + sum(1 for s in took if s > bound),
    }


# --- reading a run folder -----------------------------------------------------------------------


def _lines(path):
    """The JSON lines of a file; a line that is not JSON (a warning in `docker logs`) is skipped."""
    out = []
    if path.exists():
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("{"):
                out.append(json.loads(line))
    return out


def _load(folder):
    folder = Path(folder)
    listeners = [_lines(p) for p in sorted((folder / "listeners").glob("*.jsonl"))]
    driver = _lines(folder / "driver.jsonl")
    states = [e for e in _lines(folder / "watch.jsonl") if e["ev"] == "state"]
    return folder, listeners, driver, states


def _finished(states):
    done = {}
    for state in states:
        for mid, (pipeline_state, _status) in state["messages"].items():
            if pipeline_state != "pending":
                done.setdefault(mid, state["t"])
    return done


def baseline(run):
    folder, _listeners, driver, states = _load(run)
    done = _finished(states)
    took = [done[m["id"]] - m["t"] for m in driver if m["ev"] == "msg" and m["id"] in done]
    verdict_at = {}
    for state in states:
        for question in state["questions"].values():
            if question["verdict"]:
                verdict_at.setdefault(question["asker"], state["t"])
    jobs = [
        verdict_at[a["asker"]] - a["t"]
        for a in driver
        if a["ev"] == "ask" and a["asker"] in verdict_at
    ]
    if not took or not jobs:
        raise SystemExit(f"baseline incomplete: {len(took)} messages, {len(jobs)} questions")
    result = {
        "quiet_s": statistics.mean(took),
        "job_s": statistics.median(jobs),
        "messages": [round(s, 1) for s in took],
        "question_jobs": [round(s, 1) for s in jobs],
    }
    (folder.parent / "baseline.json").write_text(json.dumps(result), encoding="utf-8")
    print(json.dumps(result))


def _log(path):
    if not path.exists():
        return []
    return path.read_text(encoding="utf-8", errors="replace").splitlines()


def run_report(run):
    folder, listeners, driver, states = _load(run)
    segments = {e["seq"]: e for e in driver if e["ev"] == "seg"}
    out = {"run": folder.name, "sound": sound(listeners, segments)}
    cards = [e for e in driver if e["ev"] == "card"]
    if cards:
        out["captions"] = captions(listeners, cards)
    # the real browsers run beside the sixty light listeners and are never counted among them
    browsers = [_lines(p) for p in sorted((folder / "chrome").glob("*.jsonl"))]
    if browsers:
        out["chrome"] = {
            "sound": sound(browsers, segments),
            "failures": [
                {k: v for k, v in e.items() if k not in ("ev", "t")}
                for events in browsers
                for e in events
                if e["ev"] == "fail"
            ],
        }
        if cards:
            out["chrome"]["captions"] = captions(browsers, cards)
    queues = [e for e in driver if e["ev"] == "queue"]
    if any(e["ev"] == "ask" for events in listeners for e in events):
        out["questions"] = questions(listeners, states, queues)
    sent = [e for e in driver if e["ev"] == "msg"]
    base = folder.parent / "baseline.json"
    if sent and base.exists():
        quiet = json.loads(base.read_text(encoding="utf-8"))
        out["messages"] = messages(sent, _finished(states), quiet["quiet_s"], quiet["job_s"])

    fails = [e for events in [*listeners, driver] for e in events if e["ev"] == "fail"]
    out["errors"] = {
        "http_5xx": sum(1 for e in fails if e.get("status", 0) >= 500),
        "connection_failures": sum(1 for e in fails if e.get("status", 0) == 0),
        "gateway_error_lines": sum(
            1
            for x in _log(folder / "gateway.log")
            if " ERROR" in x or x.startswith(("ERROR", "Traceback"))
        ),
        "postgres_idle_in_transaction": sum(
            1 for x in _log(folder / "postgres.log") if "idle-in-transaction" in x
        ),
        "postgres_fatal": sum(1 for x in _log(folder / "postgres.log") if "FATAL" in x),
    }
    queue_length = [
        sum(n for key, n in s["jobs"].items() if key.endswith((":queued", ":running")))
        for s in states
    ]
    out["job_queue"] = {
        "peak": max(queue_length, default=0),
        "every_minute": queue_length[::30],
    }
    stats = _lines(folder / "stats.jsonl")
    if stats:
        peak = {}
        for row in stats:
            for name, (cpu, mib) in row["containers"].items():
                name = "listeners" if "listener" in name else name
                old = peak.get(name, (0.0, 0.0))
                peak[name] = (max(old[0], cpu), max(old[1], mib))
        out["host"] = {
            "min_available_gb": min(row["available_gb"] for row in stats),
            "max_load": max(row["load"] for row in stats),
            "peak_cpu_percent_and_mib": peak,
        }
    print(json.dumps(out, indent=2))


def smoke_problems(result):
    """What in a smoke run's report says the TEST is broken, so that long runs would measure
    nothing. A missed target is not on this list: that is what the runs are for."""
    problems = []
    sound_ = result.get("sound", {})
    if sound_.get("never_started", 1) or sound_.get("max_behind_s") is None:
        problems.append("listeners never started, or their position was never matched")
    cards = result.get("captions")
    if not cards or any(card["own_never"] > 1 for card in cards):
        problems.append("no card went up, or its translations never reached the listeners")
    asked = result.get("questions")
    if not asked or asked["accepted"] < asked["asked"] or asked["lost"] >= asked["asked"]:
        problems.append("questions were refused, or none got a verdict")
    sent = result.get("messages")
    if not sent or not sent["sent"] or sent["unfinished"] >= sent["sent"]:
        problems.append("no voice message finished")
    return problems


if __name__ == "__main__":
    if sys.argv[1] == "smoke":
        found = smoke_problems(json.loads(Path(sys.argv[2]).read_text(encoding="utf-8")))
        print("\n".join(found))
        sys.exit(1 if found else 0)
    elif sys.argv[1] == "baseline":
        baseline(sys.argv[2])
    else:
        run_report(sys.argv[1])
