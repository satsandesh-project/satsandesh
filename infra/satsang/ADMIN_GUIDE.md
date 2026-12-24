# Running a satsang: a guide for the administrator and the speaker

**How this was written, and how far to trust it:** from the code, the page's own words
(`clients/elder-app/elder_app/pages/satsang_admin_texts.py`) and `infra/satsang/README.md`. **No person has
walked through it** on a real stack with this page open, and nobody has streamed from a phone for it. Where
a step depends on something outside this repository (a streaming app, the server's address) it says so
instead of guessing. The pages are in English, Telugu and Hindi; the Telugu and Hindi are unread by a native
speaker.

## Before: what the administrator needs

- **An administrator's (or a moderator's) token.** The page asks you to "paste your administrator token". It is a
  signed token, not a user id (the gateway answers 401 to a bare id, `app/satsang.py`): whoever runs the stack makes one for your account with
  `python -m app.tokens <your user id>` inside the gateway container. It lasts 30 days, stays in the browser tab
  only, and is forgotten when you close the tab. Never paste it into a chat.
- The satsang's **speaker must already have an account** on the stack (the page lists the people who do; a
  non-administrator cannot see the list and types the speaker's user id instead).

## 1. Schedule it (`/satsang-admin`)

1. Sign in with the token. 2. **Schedule a satsang**: title (1 to 120 characters), speaker, date and time (in
your own device's time zone; a time in the past is refused). 3. The page then says "Scheduled <title>. Copy its
stream address below now: it is shown once." The address contains the **stream key**.

**The stream key is a secret.** Anyone who has it can broadcast as the speaker. Give it only to the speaker, do
not send it in a chat or photograph it, copy it with "Copy address", then press "I have saved it: hide". It is
not stored where you can read it again. If it is lost or leaked, press **Get a new key** (the old one stops
working at once); a speaker can also do this alone with "I am the speaker" and the satsang's code.
A key can be replaced only before the satsang is live.

## 2. The speaker goes live

The speaker publishes to the address, which has the form `rtmp://<server>:1935/live/<satsang code>?key=<key>`,
from any program that can publish RTMP (OBS, ffmpeg, a phone app that can publish RTMP: **I have not tried a
phone app; the plan's "streams from a phone" is untested**). The satsang goes **LIVE NOW** by itself when the
media server accepts the key. Listeners press one large button. They hear the speaker about **15 seconds
late** (predicted; measured once with ffmpeg as the listener, never on a phone). The address carries the key
**in clear**, so publish from a network you trust (`infra/satsang/README.md`, OPEN_QUESTIONS #50).

## 3. During: questions and cards (the speaker's own page)

- **`/satsang-queue`** (the speaker's signed token): the questions waiting, in order, and **Cards for listeners**.
  A question takes a minute or more to arrive, so it may be about something said a few minutes ago.
- **A card** is a line of up to 200 letters, for a verse or a name. Write it, choose its language (default: the
  speaker's own), press **Prepare the card**, check what each language will read (the box also shows the English
  the translations were made from; **a verse is better sent as typed**: choose "Sanskrit or another"), then
  **Show to listeners**. Listeners see it about 15 seconds later, in their own language, for two minutes or until
  another card replaces it. **Take it down** removes it (also 15 seconds later for them). One card may be shown
  every 10 seconds and one made every 5; at most 20 may wait.
- A card made while the translation service is down shows listeners the speaker's own words, with a line saying
  so, and is **not** translated later: make it again.

## 4. After

**End this satsang** (a confirmation asks first) ends it for everyone and takes down any card; an ended satsang
cannot be restarted: schedule a new one. **Cancel** is for one that has not started. Both appear on the page next
to each satsang.

## When it does not work

| You see | Meaning |
|---|---|
| "Your token was not accepted. Sign in again with a fresh token." | the token expired or is wrong (401) |
| "This token is not for an administrator or moderator." | the account is not an administrator (403) |
| "No such speaker. Check the user id." | the speaker has no account on this stack |
| "That start time is in the past." | choose a later time |
| "This satsang is already live, finished or cancelled, so it cannot have a new key." | keys change only before going live |
| "This satsang cannot be ended: it is not live." | it never started, or already ended |
| the satsang never turns LIVE NOW | the key is wrong or the stream is not arriving on port 1935; check the media server's log (it never logs at `info`, which would print the key) |

## Not covered here

Moderating messages and appeals (the moderator console, M4's), the elder app's own screens, how to deploy the stack
(`infra/satsang/DEPLOY.md`), and **backups** (`infra/backups/README.md`).
