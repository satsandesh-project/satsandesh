# SatSandesh on Render (trial)

A public copy of SatSandesh for the bhajan karaoke sessions, with the gateway, the elder app and the admin console on Render's free plan and the database on Neon's free plan. The campus staging server is unchanged.

It is built from the `deploy/render` branch, which holds the karaoke work (#186, #187, #188) plus `render.yaml`.

## What you need on your laptop

- `A:\satsandesh-dev\render-secrets.txt`: JWT_SECRET and the two VAPID keys, made once. Keep it private and never commit it.
- Your Neon connection string, from the Neon dashboard under **Connect**. Copy the `postgresql://...` form.

## 1. Create the services

1. On render.com: **New** → **Blueprint**. Connect the GitHub repo `satsandesh-project/satsandesh` and pick the branch `deploy/render`.
2. Render reads `render.yaml` and shows three services, **satsandesh-gateway**, **satsandesh-app** and **satsandesh-console**. It asks for the values it can't fill:

   | Key | Paste |
   |---|---|
   | `DATABASE_URL` | your Neon connection string |
   | `JWT_SECRET` | the line under JWT_SECRET in render-secrets.txt |
   | `VAPID_PRIVATE_KEY` | the line under VAPID_PRIVATE_KEY |
   | `VAPID_PUBLIC_KEY` | the line under VAPID_PUBLIC_KEY |

   It also asks for the console's three values. If you don't have a token yet, finish section 2 first and come back to section 4.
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

## 4. The admin console

The console (review queue, Members, Circles, Announcements) holds your admin token and has no login of its own, so this copy asks for a username and password on every page. It is on the public internet: use a long password that you use nowhere else.

**Add it to a blueprint that already exists:** once `render.yaml` with the console is on `deploy/render`, open the blueprint on render.com and press **Manual Sync**. Render creates **satsandesh-console** and asks for three values. Type them yourself, in Render only; they never go into the repo or a chat:

| Key | What to type |
|---|---|
| `CONSOLE_GATEWAY_TOKEN` | the line in `A:\satsandesh-dev\render-admin-token.txt` (from section 2) |
| `CONSOLE_USERNAME` | a name you choose, without `:` |
| `CONSOLE_PASSWORD` | a password you choose, **at least 12 characters** |

Without a username and a password of that length the console does not start, and the log says why.

**Check**, once the build has finished:

1. From the repo folder, ask for every page without a password. It must end with "All refused without a password.":

   ```powershell
   A:/satsandesh-dev/venv/Scripts/python.exe clients/admin-console/check_login.py https://satsandesh-console.onrender.com
   ```

2. Open `https://satsandesh-console.onrender.com` and sign in. The review queue's header says "Gateway", not "Fixtures".

If Render added a suffix to the name, fix `REFLEX_API_URL` in the console's **Environment** tab and redeploy it, because that address is built into the pages.

**The token lasts 30 days and cannot be revoked.** When the console says the token was not accepted, make a new one (run `deploy/render_make_admin.py` again, as in section 2), paste it over `CONSOLE_GATEWAY_TOKEN` in the console's **Environment** tab, and redeploy.

**To change the password**, edit `CONSOLE_PASSWORD` in the same tab; the restart signs everyone out.

Everyone with the password acts as the same admin, and nothing limits wrong guesses. Share it with few people.

## Free-plan limits

- **Three services, one allowance:** Render's free instance hours are shared by all services in the account, so three services that stay awake use them three times as fast.
- **Sleeping:** after 15 minutes without visitors, a service sleeps and takes about a minute to wake. Open the app a few minutes before a session.
- **Throwaway disk:** the disk is wiped on every restart, so voice notes in chat are lost. Karaoke recordings are safe, because they live in the database.
- **No translation:** chat works, but messages are not translated, because there are no AI services on Render.
- **Database size:** Neon's free tier holds 0.5 GB, which is roughly 100 recordings of 4 MB each.
