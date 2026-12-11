# Contributing to JobHunter

Here is how to clone JobHunter, run the FastAPI app on localhost, and submit a pull request.

## Prerequisites

- Python 3.11+
- Git
- Node.js 18+ (only needed if you are working on the Next.js app in `frontend/`)

## 1. Clone the repository

```bash
git clone https://github.com/saiyam-jain-dev/job-hunter.git
cd job-hunter
```

## 2. Set up the backend

Create a virtual environment and install the Python dependencies.

Windows (PowerShell):

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

macOS / Linux:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Copy `.env.example` to `.env`:

```bash
cp .env.example .env
```

For local development, you only need a minimal `.env`:

- The app creates a local SQLite database at `data/jobhunter.db` on startup, so no external database URI is needed.
- Set `JWT_SECRET_KEY` to any random string if you want login sessions to survive server restarts, and set `JWT_COOKIE_SECURE=false` for `http://localhost` or `http://127.0.0.1`.
- Set `JH_ADMIN_USERNAME` and `JH_ADMIN_PASSWORD` if you want to test admin routes such as sync triggers, source management, or runtime key updates.
- Resume parsing and tailoring work out of the box with `provider="local"` and no API keys. Add your own provider key in `.env` only if you want to test cloud LLM providers.

## 3. Run FastAPI on localhost

```bash
uvicorn server:app --reload --host 127.0.0.1 --port 8000
```

Open `http://127.0.0.1:8000` in your browser. The same server hosts the built-in UI at `/` and the API at `/api/*`. When `JH_DISABLE_DOCS` is not `true`, FastAPI's interactive docs are at `http://127.0.0.1:8000/docs`.

## 4. Run the Next.js frontend (optional)

If you want to edit the Next.js UI in `frontend/`:

```bash
cd frontend
cp .env.example .env.local
# Edit .env.local so FASTAPI_URL=http://127.0.0.1:8000
npm install
npm run dev
```

Next.js runs on `http://localhost:3000` and proxies `/api/*` requests to FastAPI.

## 5. Run the tests

Run the full test suite from the `job-hunter` directory before opening a pull request:

```bash
python -m pytest tests -q
```

## 6. Pull request guidelines

- Never commit `.env`, `data/jobhunter.db*`, or personal API keys. Check `git status` and `git diff` before pushing.
- Keep pull requests focused and include tests in `tests/` for any behavior changes or bug fixes.
- Keep admin routes behind `_require_admin(request)` and keep user data (resumes, saved jobs, applications, notifications) scoped to the signed-in user.
