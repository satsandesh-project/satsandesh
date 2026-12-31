"""The light client's model of the listen page's player (hls.js, lowLatencyMode off). No IO.

What it copies from hls.js: playback starts three segments behind the live edge
(liveSyncDurationCount), segments are fetched one after another, at most 30 s are held
(maxBufferLength), sound starts as soon as the first segment is in, and a listener whose next
segment has left the playlist jumps back to the live position. What it does not copy: decoding,
bandwidth estimation, retries with back-off."""

SYNC_SEGMENTS = 3
MAX_BUFFER_S = 30.0
STALL_MIN_S = 0.25  # load16/TARGETS.md: a shorter halt is not a stall


def parse_playlist(text):
    """(media sequence, target duration, [(duration, uri)]) of a live HLS playlist."""
    first, target, segments, duration = 0, 4.0, [], None
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("#EXT-X-MEDIA-SEQUENCE:"):
            first = int(line.split(":", 1)[1])
        elif line.startswith("#EXT-X-TARGETDURATION:"):
            target = float(line.split(":", 1)[1])
        elif line.startswith("#EXTINF:"):
            duration = float(line.split(":", 1)[1].split(",")[0])
        elif line and not line.startswith("#") and duration is not None:
            segments.append((duration, line))
            duration = None
    return first, target, segments


class Player:
    def __init__(self):
        self.listed = {}  # seq -> (duration, uri), the latest playlist only
        self.target = 4.0
        self.next_seq = None
        self.held = []  # [seq, start on the media clock, duration] not yet played out
        self.end = 0.0  # media clock: where the buffer ends
        self.pos = 0.0  # media clock: where playback is
        self.clock = None  # wall clock of the last tick
        self.started_at = None
        self.stalled_at = None
        self.stalls = []  # {"at": wall clock, "s": seconds}
        self.skips = 0

    def update_playlist(self, first, target, segments):
        self.listed = {first + i: segment for i, segment in enumerate(segments)}
        self.target = target
        if not self.listed:
            return
        live = max(first, first + len(segments) - SYNC_SEGMENTS)
        if self.next_seq is None:
            self.next_seq = live
        elif self.next_seq < first:  # it left the playlist while we were behind
            self.next_seq = live
            self.held = []
            self.pos = self.end
            self.skips += 1

    def next_fetch(self):
        if self.next_seq not in self.listed or self.end - self.pos >= MAX_BUFFER_S:
            return None
        return self.next_seq, self.listed[self.next_seq][1]

    def fetched(self, seq, now):
        self.tick(now)
        if seq != self.next_seq or seq not in self.listed:
            return
        duration = self.listed[seq][0]
        self.held.append([seq, self.end, duration])
        self.end += duration
        self.next_seq = seq + 1
        if self.started_at is None:
            self.started_at = now
        self._close_stall(now)
        self.clock = now

    def tick(self, now):
        if self.started_at is None:
            return
        elapsed, self.clock = now - self.clock, now
        if self.stalled_at is not None:
            return
        left = self.end - self.pos
        if elapsed >= left:
            self.pos = self.end
            self.stalled_at = now - (elapsed - left)
        else:
            self.pos += elapsed
        while len(self.held) > 1 and self.held[0][1] + self.held[0][2] <= self.pos:
            self.held.pop(0)

    def position(self):
        """(segment, seconds into it) of what is being heard, or None before any sound."""
        if self.started_at is None or not self.held:
            return None
        for seq, start, duration in self.held:
            if self.pos < start + duration:
                return seq, round(max(0.0, self.pos - start), 3)
        seq, start, duration = self.held[-1]
        return seq, round(duration, 3)

    def finish(self, now):
        """The run is over: count a halt that has not ended."""
        self.tick(now)
        self._close_stall(now)

    def _close_stall(self, now):
        if self.stalled_at is not None:
            lasted = now - self.stalled_at
            if lasted >= STALL_MIN_S:
                self.stalls.append({"at": round(self.stalled_at, 3), "s": round(lasted, 3)})
            self.stalled_at = None
