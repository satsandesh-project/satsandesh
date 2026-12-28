# Health dashboard (`/health`)
Shows `GET /admin/metrics`: a Healthy / Needs attention banner and one card per figure.
Colours and thresholds come from the gateway (`services/gateway/app/metrics.py`).
With `CONSOLE_SOURCE=fixture` it shows sample figures. The token must be an admin's.
