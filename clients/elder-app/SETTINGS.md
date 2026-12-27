# Settings page (`/settings`)
Big buttons, one idea per card: text size (4 steps, 100-200%), strong colours, read aloud, auto-play, language (shown, not changed),
quiet hours, and four notification switches. Each change saves at once with `PATCH /me/settings`.
- `elder_app/pages/settings.py`: the page, its words (te/hi/en) and the browser scripts.
- `elder_app/display_prefs.py`: applies text size and strong colours on every page (one head script).
- Text sized in fixed px, found in parts of the main app, does not grow; rem/em text does.
- The four notification switches are saved, but push does not read them yet (gateway push code).
- Sign-in is the app's id-as-token mode (`AUTH_MODE=legacy`), as on the other elder pages.
- Telugu and Hindi words have not been read by a native reader.
