# Uptime-Kuma
Start: `docker compose -f docker-compose.yml -f docker-compose.uptime.yml up -d uptime-kuma`
Open http://127.0.0.1:3002 on the server (or `ssh -L 3002:127.0.0.1:3002`) and create the login at once.
Add HTTP monitors: `http://gateway:8000/health` (running), `http://gateway:8000/health/ready` (database).
AI services, if used: `http://moderation:8003/health/ready`, `speech:8002`, `mt:8004`, `render:8005`.
Alerts are off until you add a notification in Kuma's settings.
