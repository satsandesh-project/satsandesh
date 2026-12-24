"""Print one gate run compactly: `python report2.py main|renderdown|late`.

Reads results/results_w12_<name>.json next to this file. Set PYTHONIOENCODING=utf-8 on Windows."""

import json
import pathlib
import sys

name = sys.argv[1]
here = pathlib.Path(__file__).parent
d = json.load(open(here / "results" / f"results_w12_{name}.json", encoding="utf-8"))
print(
    "failed:",
    d.get("failed"),
    "| heard stream:",
    [(entry["who"], entry["heard_stream"]) for entry in d.get("listeners", [])],
)


def short(s):
    if not s:
        return "(no card)"
    t = s["text"].replace(" | ", " / ")
    return t[:95] + (" [sound button]" if s.get("buttons") else "")


for c in d["cards"]:
    print(
        "\n==",
        c["label"],
        "|",
        c["source_language_chosen"],
        "| ready for speaker after",
        c.get("seconds_until_ready_for_speaker"),
        "s",
    )
    for who, w in (c.get("watch") or {}).items():
        print("  ", who)
        prev_null_at = None
        for ch in w["changes"]:
            print("     t=%5.1f %s" % (ch["at_s"], short(ch["sees"])))
    for who, w in (c.get("after_take_down") or {}).items():
        print("   take-down", who, [(x["at_s"], short(x["sees"])[:28]) for x in w["changes"]])
for k in ("render_down_card", "after_render_back"):
    if k in d:
        print("\n==", k)
        w = d[k].get("watch", d[k]) if isinstance(d[k], dict) and "watch" in d[k] else d[k]
        for who, ww in w.items():
            print("  ", who)
            for ch in ww["changes"]:
                print("     t=%5.1f %s" % (ch["at_s"], short(ch["sees"])))
for k in ("speakers_view_8s_after_making", "speakers_view_80s_after_show", "speakers_view_at_end"):
    if k in d:
        print("\n", k, ":", (d[k] or "").replace("\n", " | ")[:300])
if "late_joiner" in d:
    lj = d["late_joiner"]
    print("\nlate joiner: page open to Listen tap", lj["page_open_to_play_tap_s"], "s")
    for who, ww in lj["watch"].items():
        for ch in ww["changes"]:
            print("     t=%5.1f %s" % (ch["at_s"], short(ch["sees"])))
    print("   state:", lj["card_state_at_20s"][:260])
print(
    "\nsound:",
    json.dumps(d.get("sound"), ensure_ascii=False)[:60] if d.get("sound") else None,
    [(k, (d["sound"].get(k) or {}).get("audio")) for k in ("before_tap", "after_tap")]
    if d.get("sound")
    else "",
)
print("page errors:", {k: [e[:60] for e in v] for k, v in (d.get("page_errors") or {}).items()})
