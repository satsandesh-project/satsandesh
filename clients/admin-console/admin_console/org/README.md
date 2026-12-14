# Organisation admin pages (Members, Circles, Announcements)

Routes `/members`, `/circles`, `/announce`; registered by one `register_org_pages(app)` call in `admin_console.py`.
An admin adds a person, puts them in circles and sends announcements here, never via the database.
Data comes from `/admin/*` (`contracts/chat/admin_org.py`) with `CONSOLE_SOURCE=gateway`; the default is in-memory sample data.
Same `CONSOLE_GATEWAY_URL` / `_TOKEN` / `_HEADERS` as the review queue; the token must be a SIGNED one (`python -m app.tokens <admin id>`) of a site admin.
Sign-in QR (Members page): a single-use claim (`POST /admin/users/{id}/claim`) drawn as `<CONSOLE_ELDER_APP_URL>/#claim=<code>`; works once, 7 days, kept only while on screen. The 30-day token from creating a person is still dropped unseen.
Removing and sending ask twice; a failed send keeps its request id, so a retry posts once.
Test: `PYTHONPATH=../.. ./.venv/Scripts/python.exe -m pytest tests/ -q` (one suite runs over the sample data and the chat mock).
Gap: the elder app does not read `#claim=` yet (M1's), so the QR signs nobody in until it does; the gateway route is #196.
