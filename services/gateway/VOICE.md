# Voice commands (`POST /voice-command`, `/choose`, `/confirm`)
"Send a message to Lakshmi", said in English, Hindi or Telugu. Nothing happens until the person says yes.
- `/voice-command`: audio + the phone's own contacts -> ASR -> intent -> fuzzy name match -> a sentence to read aloud.
- One match gives a `confirm_token`; two Lakshmis give choices (`/choose` picks one); no match or no command gives a gentle retry.
- `/confirm` takes the signed token (2 minutes, one person, one contact) and says `ready`; the app then records and sends as any voice note.
- Names match by sound across scripts (Lakshmi, Laxmi, లక్ష్మి, लक्ष्मी): `app/voice_match.py`. Intents: `app/voice_intents.py`.
- The recording is deleted straight after use. Contacts come from the phone because only the phone has them.
- Wording in Telugu and Hindi is unread by a native speaker. Accuracy on real short recordings is unmeasured.
