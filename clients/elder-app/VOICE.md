# Voice commands (the round button on every page)
Hold the round button at the bottom left (about half a second), say "send a message to Lakshmi", let go.
The phone reads the gateway's sentence aloud ("Send a message to Lakshmi?"); one large Yes, a smaller No.
After Yes, hold a button and speak the message; it is uploaded and sent like any voice note.
- `elder_app/voice_command.js` is the button, the 16 kHz WAV recorder and the calls; `voice_command.py` fills in the words.
- One head line in `elder_app.py` loads it. The chat screen has no mic of its own, so this button is the only way to send a voice
  message. It sends to one person or to a group.
- Groups come from `GET /circles` while the person speaks; if that fails, only people are offered. A group is named in the
  question with "Everyone in this group will get it." Announcement circles are left out.
- Contacts come from the phone's own list; the language from the app's choice. Hidden on /claim and when not signed in.
- Speech is the phone's own voice, so some phones may have no Telugu voice (the sentence is also shown on screen).
- The Telugu and Hindi words have not been read by a native speaker. Not yet seen in a real browser.
