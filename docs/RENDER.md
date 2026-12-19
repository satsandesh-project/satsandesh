# SatSandesh on Render (trial)

A public copy of SatSandesh for the bhajan karaoke sessions, with the gateway and the elder app on Render's free plan and the database on Neon's free plan. The campus staging server is unchanged.

It is built from the `deploy/render` branch, which holds the karaoke work (#186, #187, #188) plus `render.yaml`.

## What you need on your laptop

- `A:\satsandesh-dev\render-secrets.txt`: JWT_SECRET and the two VAPID keys, made once. Keep it private and never commit it.
- Your Neon connection string, from the Neon dashboard under **Connect**. Copy the `postgresql://...` form.

## 1. Create the services

1. On render.com: **New** → **Blueprint**. Connect the GitHub repo `satsandesh-project/satsandesh` and pick the branch `deploy/render`.
2. Render reads `render.yaml` and shows two services, **satsandesh-gateway** and **satsandesh-app**. It asks for the values it can't fill:

   | Key | Paste |
   |---|---|
   | `DATABASE_URL` | your Neon connection string |
   | `JWT_SECRET` | the line under JWT_SECRET in render-secrets.txt |
   | `VAPID_PRIVATE_KEY` | the line under VAPID_PRIVATE_KEY |
   | `VAPID_PUBLIC_KEY` | the line under VAPID_PUBLIC_KEY |
3. **Apply.** The first build takes about 10 minutes, and the elder app is the slow one. On first start, the gateway creates all the tables in Neon by itself.

**If Render changed a name:** when `satsandesh-gateway` or `satsandesh-app` is taken, Render adds a suffix, for example `satsandesh-app-x1y2.onrender.com`. Then fix the three URLs in the services' **Environment** tabs (`CORS_ORIGINS` on the gateway; `GATEWAY_PUBLIC_URL` and `REFLEX_API_URL` on the app) and redeploy.

**Check:** `https://satsandesh-gateway.onrender.com/health/ready` shows `{"status":"ok"...}`.

## 2. Make yourself the organiser

1. Open `https://satsandesh-app.onrender.com`, pick a language, and save your name.
2. On your laptop, from the repo folder:

   ```powershell
   A:/satsandesh-dev/venv/Scripts/python.exe deploy/render_make_admin.py "Your name"
   ```

   When asked, paste the Neon connection string. It stays hidden. The script makes you admin and writes your admin token to `A:\satsandesh-dev\render-admin-token.txt`.
3. Open `https://satsandesh-app.onrender.com/sing-admin`, then paste the token under **Sign in**.

## 3. Add the first bhajan and a session

On `/sing-admin`:

1. Go to **Add a song** and give it the lyrics file `A:\satsandesh-dev\songs\radhe-govinda.json` and the recording `A:\satsandesh-dev\songs\radhe-govinda.mp3`.
2. Go to **Schedule a session** and give it a title, a start time and the song. It starts by itself at that time. **Start now** starts it at once.

Elders open the app, tap **Bhajan sessions** on the home screen, and press **Join**.

## Free-plan limits

- **Sleeping:** after 15 minutes without visitors, a service sleeps and takes about a minute to wake. Open the app a few minutes before a session.
- **Throwaway disk:** the disk is wiped on every restart, so voice notes in chat are lost. Karaoke recordings are safe, because they live in the database.
- **No translation:** chat works, but messages are not translated, because there are no AI services on Render.
- **Database size:** Neon's free tier holds 0.5 GB, which is roughly 100 recordings of 4 MB each.
