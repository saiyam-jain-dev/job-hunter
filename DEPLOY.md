# Deploying JobHunter (completely free)

## Recommended: single service (FastAPI UI + API together)

FastAPI already serves the UI at `/` (the `static/` app) alongside the
API — deploy **only the backend** and you're done. No Vercel, no Next.js,
no CORS: page, API, SSE, and login cookies are all same-origin.

```
Browser ──► Render free (or Oracle VM) ──► FastAPI: UI at / + /api/*
                                            ├─ SQLite (data/jobhunter.db)
                                            ├─ background sync scheduler
                                            └─ LLM providers (Groq/OpenRouter/…)
```

The backend is **not** deployed on Vercel: it runs a background job-sync
scheduler, SSE live updates, and a SQLite database — none of which work
in Vercel-style serverless functions.

There is a second UI — the Next.js app in `frontend/` (port 3000) —
which is **optional**. If you prefer it, deploy it on Vercel as
described under “Optional: Next.js frontend on Vercel” below; it talks
to the same backend via Next rewrites (`FASTAPI_URL`). Both UIs share
one backend, accounts, and database.

## Backend: where for free?

| Host | Cost | Notes |
|---|---|---|
| **Render Free** ⭐ recommended | $0 | Easiest. Sleeps after ~15 min idle (first request after sleep takes ~1 min), 750 h/month. Ephemeral disk: DB resets on redeploy/restart — the app auto-syncs all sources on startup when the DB is empty. |
| **Oracle Cloud Always Free VM** | $0 forever | Truly free 24/7 (ARM VM, persistent disk), no sleeping. DIY setup — ready-made installer/systemd/Caddy files in `deploy/oracle/`. Best if you want always-on. |
| Hugging Face Spaces (Docker) | $0 | Sleeps when idle; persistent storage is paid. |
| Fly.io / Railway | not sustainably free | Trials/credits only. |
| Vercel (backend) | — | Not suitable (see above). |

### Backend on Render (10 minutes)

1. Push this repo to GitHub (already done for `main`).
2. Render Dashboard → **New → Blueprint**, pick this repo. Render reads
   `render.yaml`: Python web service, free plan,
   `uvicorn server:app --host 0.0.0.0 --port $PORT --workers 1`,
   health check `/api/health`.
3. Fill the `sync: false` env vars when prompted (or later in
   Environment): `GROQ_API_KEY`, `OPENROUTER_API_KEYS`, `GEMINI_API_KEY`,
   `OPENAI_API_KEY` — any subset. `JWT_SECRET_KEY` is auto-generated;
   `JWT_COOKIE_SECURE=true` and `JH_TRUST_PROXY=true` are preset.
   **Never paste keys into git or chat — only into Render's env UI.**
4. Deploy. First boot creates the DB and the scheduler starts the
   initial sync automatically (watch Logs; jobs appear within minutes).
5. Open your service URL, create your account (**Sign in → Create
   account** on the home page) — the first account on a fresh DB is admin.
   That's the whole deployment: UI and API are live at the same origin.

Notes:
- **One worker only** (`--workers 1`): scheduler, SSE subscribers,
  provider cooldowns and SQLite state are in-process.
- **Sleep/wake:** expect the first load after idle to take ~1 minute.
  See “Keeping the free backend awake” below to eliminate it.

### Keeping the free backend awake 24/7

Render free sleeps after ~15 minutes without requests. Two free fixes:

**A. Pinger (keep Render, ~2 minutes to set up)**
Any HTTP request resets the idle timer, and always-awake ≈ 720 h/month
fits the 750 free hours. Pick one (or both):

- **UptimeRobot (recommended):** free account → Add HTTP(s) monitor →
  URL `https://<backend>.onrender.com/api/health`, interval 5 minutes.
- **GitHub Actions (already in repo):** `.github/workflows/keepalive.yml`
  pings every 5 minutes. Set repo variable `BACKEND_HEALTH_URL`
  (Settings → Secrets and variables → Actions → Variables) to the same
  health URL. Caveat: GitHub may delay scheduled runs and auto-disables
  them after 60 days without repo activity in public repos — treat this
  as a backup to UptimeRobot, not the only pinger.

This makes the backend effectively always-on. It can still restart on
deploys (brief downtime + ephemeral DB, see above).

**B. Oracle Cloud Always Free VM (truly always-on, no pinging)**

1. Create an account at oracle.com/cloud/free. In your home region,
   create a VM: **VM.Standard.A1.Flex** (ARM, e.g. 2–4 cores/12–24 GB —
   Always Free quota) or the smaller AMD micro shape, Ubuntu 22.04+.
   If you get “out of host capacity”, try another availability domain
   or retry later — demand fluctuates.
2. SSH in and run the installer from a clone of this repo:
   `sudo JOBHUNTER_REPO=https://github.com/<you>/job-hunter.git bash deploy/oracle/install.sh`
   It installs Python + Caddy, a venv, the backend as a systemd service
   (`deploy/oracle/jobhunter.service`, single worker on 127.0.0.1:8011),
   and an HTTPS reverse-proxy config (`deploy/oracle/Caddyfile.example`).
3. Fill `/opt/jobhunter/.env` (JWT secret + API keys, `JWT_COOKIE_SECURE=true`),
   point a DNS A record at the VM, put that hostname in `/etc/caddy/Caddyfile`,
   and `systemctl restart jobhunter caddy`.
4. In the OCI console, open ports **80/443** in the VCN Security List
   for this VM (and allow them through the host firewall if enabled).
5. Open `https://<your-hostname>` — the FastAPI UI and API are both
   live there (no Vercel needed). Optionally point Vercel's
   `FASTAPI_URL` at it for the Next.js UI instead.

The SQLite DB lives on the VM disk and persists across restarts.
Note: Oracle may reclaim Always Free instances that stay near-idle for
a week; JobHunter's 5-minute scheduler checks plus regular syncs keep
it non-idle, but don't rely on the VM as the only copy of anything precious.

**C. Home server (also $0):** run the same systemd setup on any
cast-off PC/Raspberry Pi at home and expose it with a free
Cloudflare Tunnel (`cloudflared`) — no open ports needed. Reliability
then depends on your home power/internet.
- **Data resets:** free-tier disk is ephemeral — redeploys wipe users,
  resumes, saved jobs, and tailored drafts (jobs re-sync automatically;
  user data does not). For persistence later: upgrade to a Render
  persistent disk and set `JH_DB_PATH=/var/data/jobhunter.db`
  (see `.env.example`), or move to the Oracle VM route.

## Optional: Next.js frontend on Vercel

Skip this entirely if you use the FastAPI UI above. Only needed if you
prefer the Next.js app (`frontend/`, port 3000):

1. Vercel Dashboard → **Add New Project**, import this repo.
2. Set **Root Directory = `frontend`** (the Next.js app lives there;
   the repo root is the Python backend).
3. Environment variable (Production): `FASTAPI_URL=https://<your-backend>.onrender.com`
   — set it *before* the first deploy (rewrites resolve at build time).
   Do **not** set `NEXT_PUBLIC_API_BASE`.
4. Deploy. Next.js rewrites proxy `/api/*` server-side to the backend,
   so browsers stay same-origin and login cookies work unchanged.

## Environment variables (backend)

| Variable | Required | Purpose |
|---|---|---|
| `JWT_SECRET_KEY` | prod | Stable signing secret; sessions survive restarts (Render generates one). |
| `JWT_COOKIE_SECURE=true` | prod (HTTPS) | Auth cookies only over HTTPS. |
| `JH_TRUST_PROXY=true` | prod | Real client IP behind Render/Vercel proxy. |
| `GROQ_API_KEY` / `OPENROUTER_API_KEYS` / `GEMINI_API_KEY` / `OPENAI_API_KEY` | optional | LLM providers for resume parsing + AI tailoring (see `.env.example` for model overrides). `OPENROUTER_MODELS` takes a comma-separated failover list (e.g. `meta/muse-ember-1.1:free,nvidia/nemotron-3-ultra-550b-a55b:free`): keys are raced per model and a model at its daily limit fails over to the next. |
| `CORS_ORIGINS` | optional | Leave empty for the rewrite-proxy setup. For direct cross-origin calls set your Vercel origin **and** `JWT_COOKIE_SAMESITE=none`. |
| `JH_DB_PATH` | optional | SQLite path override (persistent disk). |
| `PORT` / `HOST` | host-set | Render/Railway provide them; local defaults `127.0.0.1:8000`. |

## Production checklist (read before sharing the URL)

Honest status: this app is tested locally, but treat the first deploy
as a trial — watch logs for the first days. Known limits:

- **Create the first account immediately** after deploy, before sharing
  the URL: the first signup on a fresh DB becomes admin.
- **Rate limiting + docs:** preset on Render
  (`JH_RATE_LIMIT_ENABLED=true`, `JH_DISABLE_DOCS=true`); set the same
  in `.env` on Oracle/VM.
- **Data:** Render free = ephemeral DB (users/resumes reset on
  redeploy). On Oracle, back up `data/jobhunter.db` (+ `-wal`/`-shm`)
  periodically — there is no built-in backup/export.
- **Single worker only** — do not scale replicas/workers (in-process
  scheduler, SSE, cooldowns, SQLite).
- **Small-VM performance:** defaults assume a beefy server (sync every
  300s, 85 sources/batch, 60-way concurrency). On a 1–2 GB VM that
  saturates CPU/disk and page loads take 10–60s. Set
  `JH_SYNC_INTERVAL_SECONDS=21600`, `JH_SYNC_LIMIT=25`,
  `JH_SYNC_CONCURRENCY=10` in `.env` and restart — API queries then
  answer in well under 2s. (`/api/stats` aggregates are cached 30s by
  default via `JH_STATS_CACHE_SECONDS`.)
- **Keys:** env vars only; never commit `.env`; rotate any key that was
  ever pasted into chat/git/screenshots.

## Local development (unchanged)

```bash
python server.py            # backend on http://127.0.0.1:8000
cd frontend && npm run dev  # Next.js on http://localhost:3000 (proxies /api to FASTAPI_URL)
```

## Alternatives (same repo, no code changes)

- **Railway/Heroku-style:** `Procfile` is included (`$PORT`, 1 worker).
- **Single VM (Oracle/DigitalOcean/etc.):** clone, `pip install -r requirements.txt`,
  run the Procfile command under systemd, put Caddy/nginx in front for HTTPS,
  set the env vars above. SQLite stays on the VM disk — fully persistent.
- **Docker:** no Dockerfile yet; the Render/Procfile path covers the free tiers.
