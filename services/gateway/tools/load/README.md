# Load tests (run from services/gateway, each on an EMPTY, migrated throwaway Postgres)
`PYTHONPATH=../.. python -m tools.load.<name>` with `DATABASE_URL` set. AI and push services are fakes.
- `thought_delivery [healthy flaky_push hanging_push render_down render_hangs worker_dies]`: 300 readers, moved clock.
- `moderation`: a real gateway process; held/allowed, exemplar on/off under backlog, failing classifier (~4 min).
- `dashboard`: 20,000 messages; every figure compared with ground truth, idle and while writing.
- `features`: settings, org admin, digest, voice, then an admin-route permission sweep (digest needs PR #235).
The push-retry and render-cooldown results need the thought delivery fix; figures are for one laptop.
