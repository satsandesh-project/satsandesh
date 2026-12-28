# Week 14: the real run (one page)

One Android phone, one elder who has **not** been told what to expect, one Telugu reader, one Hindi reader.
Write down what happened, not what should have. A step that failed is a result.

## Before (the elder does not watch this)

- [ ] The stack runs the **real `render` service** (`docker-compose.ai.yml`, not the stub), or there is no voice.
      VAPID keys in `.env` are real, not `changeme`.
- [ ] **HTTPS.** Notifications do not work on plain `http`. Bring up `docker-compose.tls.yml` (`infra/caddy/README.md`).
- [ ] On the phone, install our root certificate (Settings, search "certificate", *Install a certificate*, *CA
      certificate*). **These steps have never been tried**: note anything that differs. Open the `https://` address:
      there must be no warning.
- [ ] Sign the phone in as the elder, in Telugu or Hindi: make them with `POST /admin/users`, get a code with
      `POST /admin/users/{id}/claim` (both inside the gateway container, `/admin/*` is not on the web), and open
      `https://<address>/claim#claim=<code>` on the phone. The code works once.
- [ ] On `/calendar`, tap "Remind me" and allow notifications, as a family member would.
- [ ] Leave the phone's volume, battery saver and Do Not Disturb **as the elder keeps them**. Write them down.
- [ ] On `/calendar-admin`, make an event, listen to both languages, publish, with the reminder about 10 minutes
      ahead. Send it to **Everyone** (the circle list is empty behind Caddy, see `GATE_WEEK14.md`).
- [ ] Lock the screen, hand the phone over, say nothing.

Phone and Android version: ______  Chrome version: ______  Date: ______

## Watch (do not help; if you must, write when and what you did)

| Question | Answer |
|---|---|
| Reminder due at / arrived at | |
| Did it arrive with the screen **locked**? Sound or vibration? | |
| Did the elder notice it without being told? After how long? | |
| Did they tap it? What opened? (a sign-in page, the event, something else) | |
| Did they find the play button? How long? Help needed? | |
| Did they hear it clearly? Did they play it again? | |
| Ask "What is it telling you?" Write their own words. Did they understand? | |
| Anything they said or did that you did not expect | |

## Then the readers (separately; each sees the words and hears the voice)

| Question | Telugu reader | Hindi reader |
|---|---|---|
| Are the words correct? Quote anything wrong. | | |
| Would you say it this way to an elder? Polite enough? | | |
| Is the festival's name spelled and said correctly? | | |
| Is the voice clear? Too fast? Any word mispronounced? | | |
| The words on the calendar and event pages: anything odd? | | |

For the Telugu reader, one thing to look at: the machine run typed the title "గీతా జయంతి" and the translated
sentence spelled it "గీత జయంతి".

## Send back

This page filled in, the phone's model, and for anything that failed: the time it happened.
