# Week 16 load test: targets and prediction, written before any measurement

Written 2026-12-31, before the stack was started. **A target changes only if M2 agrees.**

The plan's line: 60 HLS listeners on a throttled 3G profile, Q&A, and captions, during one live session.

## Targets

| | Target |
|---|---|
| Sound | 60 of 60 start within 15 s. At most one stall per listener in 20 minutes. Nobody drifts more than 45 s behind live. |
| Captions | The card's words reach 95% of listeners within 25 s of the speaker's click (about 15 s of that is the stream's own delay; the Week 12 gate saw 17.6 to 22.5 s with two listeners). |
| Questions | 60 people ask within two minutes. None lost, none shown without a verdict, order kept. |
| Messages | An ordinary voice message sent meanwhile takes at most one job longer than on a quiet server. |
| Errors | 0 from the gateway, 0 dropped database sessions. |

## How each is measured

These definitions are part of the targets: they are fixed here so the numbers cannot choose them later.

- **Start:** from the listener's first request for the playlist (the press of play) to sound playing. Fail if any of
  the 60 takes more than 15 s or never starts.
- **Stall:** playback halted for 0.25 s or more after sound has started. Counted per listener per run.
- **Behind live:** the age of the audio being played, that is now minus the time that moment left the publisher.
  Sampled every 5 s. The maximum over all listeners and samples is the number.
- **Captions:** from the speaker's "show" call to the card's text on the listener's screen **in the listener's own
  language** (20 Telugu, 20 Hindi, 20 English listeners; the speaker writes in English). For each card, at least 57 of
  60 within 25 s. The time to the first words in any language is reported beside it.
- **Questions:** 60 listeners, one spoken question each, spread evenly over two minutes, starting at minute 2. A
  question is **lost** if, 15 minutes after the run ends, the asker's ask has no verdict recorded, for any reason
  (refused, failed, job dead, still queued). **Shown without a verdict:** on the speaker's list with no classifier or
  system event. **Order:** the speaker's list is in the order the gateway accepted the asks, in every 5 s snapshot.
- **Messages:** from the gateway accepting the message to its pipeline finishing. "Quiet" is the mean of five messages
  sent before any listener starts. "One job" is the median time of one question's job, measured alone on the quiet
  stack. Every voice message sent during the run must finish within quiet + one job.
- **Errors:** any 5xx or failed request seen by a client; any ERROR or traceback line in the gateway's log; any
  "idle-in-transaction" termination or FATAL line in Postgres's log. Client-side connection failures caused by the
  throttle are listed separately, not hidden.

## The four runs, 20 minutes each

- **(a)** sound only.
- **(b)** (a) plus a card every two minutes.
- **(c)** (b) plus 60 questions in two minutes, and a voice message every 30 s. The stall "above about 15 readers"
  is also looked for here.
- **(d)** (c), with the speaker's stream silent for 20 s at minute 10.

Then (c) again with 2% packet loss. Each run gets a new satsang.

**Stop rule:** stop at once if the server's *available* memory (`MemAvailable`) falls under 4 GB. The `free` column is
not used: it was already only 6 GB before anything of this test had started, because of the page cache.

## Prediction

**The single job worker gives way first, not the sound.**

The gateway runs one job at a time, oldest due first, and voice messages, questions and card renders all share that
queue. In the Week 11 real-model run a spoken question's job took about 8 to 11 s. Sixty questions arriving one every
2 s therefore queue up: I expect about 45 to 50 jobs waiting at the peak and about 9 to 10 minutes to drain.

So in (c):

- **Messages: missed**, by minutes. A voice message sent just after the burst waits behind the whole backlog.
- **Captions: missed** for Telugu and Hindi listeners: their translation is a job behind the same backlog. English
  listeners should still get the words in time. With a 120 s card lifetime, some cards may leave the screen before
  their translation exists.
- **Questions: met** on loss and verdicts, but the last asker waits about 10 minutes to reach the speaker. No target
  covers that wait, and it is the thing a real speaker would notice.

Elsewhere:

- **Sound: met** in all runs. 64 kbit/s audio inside a 400 kbit/s link leaves a wide margin, and nginx serving 60
  listeners is little work. I expect starts of 3 to 8 s and 12 to 20 s behind live. With 2% loss I expect a few
  stalls but not more than one per listener.
- **Errors: met.** The reads add up to about 30 requests a second, well under the 100 a second measured in Week 12.
- **The Week 11 stall at 16 readers: will not appear.** Its stack was built from `fa2b41b`, which did not yet have
  `262ac1a` (the login check no longer blocks the server); Week 12's had it and did not stall.

**What I am least sure of:** whether a classifier call ever takes more than 30 s when the machine is busy, which
would get a database session dropped.

## What no result here will show

The listeners are programs, not people or phones. The network is `tc netem`, not a radio. The speech is synthetic.
