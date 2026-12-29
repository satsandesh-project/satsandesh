# Health page (`/health`)
With `CONSOLE_MONITOR_STATE_DIR` set to the monitor's state folder, shows one tile per monitor rule:
value, limit, what it means, what to do and the last 24 hours. It still works with the gateway down;
someone the gateway refuses sees nothing.
Without the monitor, or if it has not reported for 90 s (or three rounds), shows a note and the
figures of `GET /admin/metrics` as before, with the gateway's own colours.
The token must be an admin's. The page does not refresh by itself: use "Check again".
