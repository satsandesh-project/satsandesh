# Weekly print digest (`GET /admin/digest?week=2026-W51&language=te`)
Admin-only. A large-type PDF of the week's announcements and published thoughts, in one language.
- Week: ISO, Monday to Sunday, in the admin's own time zone (Asia/Kolkata if none); default is this week.
- Announcements are text messages in announcement circles that went out; one sent to several circles prints once.
- An announcement with no rendering in the language prints in its original language, marked.
- An empty week is a page saying so (200), never an error. Nothing is stored or sent.
- PDF: `app/digest_pdf.py` (fpdf2 + uharfbuzz, fonts in `app/fonts/`). Code: `app/digest.py`.
