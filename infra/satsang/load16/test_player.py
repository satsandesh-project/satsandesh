"""The light client's player, against a clock the test moves. Run from this folder:
python -m pytest -q"""

import player

PLAYLIST = """#EXTM3U
#EXT-X-VERSION:3
#EXT-X-MEDIA-SEQUENCE:{first}
#EXT-X-TARGETDURATION:4
{segments}"""


def playlist(first, count):
    body = "".join(f"#EXTINF:4.000,\ns-{n}.ts\n" for n in range(first, first + count))
    return PLAYLIST.format(first=first, segments=body)


def make(first=0, count=8):
    p = player.Player()
    p.update_playlist(*player.parse_playlist(playlist(first, count)))
    return p


def fetch(p, now):
    seq, _uri = p.next_fetch()
    p.fetched(seq, now)
    return seq


def test_parse_playlist_reads_sequence_target_and_segments():
    assert player.parse_playlist(playlist(5, 2)) == (5, 4.0, [(4.0, "s-5.ts"), (4.0, "s-6.ts")])


def test_starts_three_segments_behind_the_live_edge():
    p = make(0, 8)
    assert p.next_fetch() == (5, "s-5.ts")
    assert p.started_at is None
    p.tick(1.0)
    assert p.position() is None


def test_position_moves_with_the_clock_while_there_is_buffer():
    p = make()
    fetch(p, 2.0)
    assert p.started_at == 2.0
    p.tick(3.5)
    assert p.position() == (5, 1.5)
    fetch(p, 3.5)
    p.tick(7.0)
    assert p.position() == (6, 1.0)


def test_running_out_is_one_stall_that_ends_when_data_arrives():
    p = make()
    fetch(p, 0.0)
    for now in (1.0, 2.0, 3.0, 4.0, 5.0, 6.0):
        p.tick(now)
    fetch(p, 6.5)
    p.tick(7.0)
    assert p.stalls == [{"at": 4.0, "s": 2.5}]
    assert p.position() == (6, 0.5)


def test_a_gap_under_a_quarter_second_is_not_a_stall():
    p = make()
    fetch(p, 0.0)
    fetch_at = 4.2
    p.tick(fetch_at)
    fetch(p, fetch_at)
    p.tick(5.0)
    assert p.stalls == []


def test_a_stall_still_running_is_reported_at_the_end():
    p = make()
    fetch(p, 0.0)
    p.tick(10.0)
    p.finish(10.0)
    assert p.stalls == [{"at": 4.0, "s": 6.0}]


def test_a_segment_that_left_the_playlist_is_skipped_to_live():
    p = make(0, 8)
    fetch(p, 0.0)  # segment 5
    p.tick(30.0)
    p.update_playlist(*player.parse_playlist(playlist(10, 8)))
    assert p.next_fetch() == (15, "s-15.ts")
    assert p.skips == 1
    fetch(p, 30.0)
    p.tick(31.0)
    assert p.position() == (15, 1.0)


def test_never_holds_more_than_thirty_seconds():
    p = make(0, 8)
    p.update_playlist(*player.parse_playlist(playlist(0, 20)))
    fetched = 0
    while p.next_fetch() is not None and fetched < 50:
        fetch(p, 0.0)
        fetched += 1
    assert fetched <= 8


def test_nothing_new_to_fetch_returns_none():
    p = make()
    for _ in range(3):
        fetch(p, 0.0)
    assert p.next_fetch() is None
