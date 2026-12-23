# Financial Risk & Liquidity Simulator

A full-stack platform for analysing liquidity positions, money-market maturities, counterparty and currency exposures, and liquidity stress scenarios, with explainable ML risk intelligence.

> **Status:** Phases 1 to 3 are built, apart from the dashboard's endpoints: sign-in, the eight data-management screens and the Admin screens (users, audit log, settings) run on the FastAPI backend and a seeded PostgreSQL database. The dashboard still shows built-in sample figures. Financial engines, stress testing, ML and reports are not started. See the [development checklist](CHECKLIST.md) for details.
>
> **All data in this project is synthetic.** The metrics are simulation metrics, not regulatory ratios.

## Running the app

Needs [uv](https://docs.astral.sh/uv/), Docker Desktop and Node.js 20.19+ or 22.12+.

**1. Database and API.** From the repository root:

```sh
docker compose up -d db                    # PostgreSQL 18 on 127.0.0.1:5432
cd backend
uv sync
uv run alembic upgrade head                # create or update the schema
LRS_DEMO_PASSWORD="choose-a-password" uv run python -m app.cli seed --reset   # once: synthetic data and demo users
uv run uvicorn app.main:app --reload       # API on :8000, docs at http://localhost:8000/api/docs
```

In PowerShell, set the password with `$env:LRS_DEMO_PASSWORD = "choose-a-password"` first. More in [backend/README.md](backend/README.md).

**2. Frontend**, in a second terminal:

```sh
cd frontend
npm install
npm run dev
```

Open http://localhost:5173. Vite forwards `/api` to the backend on port 8000. Sign in with a demo account listed on the sign-in page, using the password you seeded with:

| Account | Role |
|---|---|
| `admin@lrs.local` | Admin |
| `analyst@lrs.local` | Risk analyst |
| `viewer@lrs.local` | Viewer (read-only) |

Admins can add more accounts under Admin › Users. Run `npm install` again after pulling changes to `package.json`.

Other frontend scripts: `npm run lint`, `npm run typecheck`, `npm test`, `npm run build`, and `npm run gen:api`, which regenerates the API types after a backend change (first `uv run python -m app.cli openapi --out ../frontend/openapi.json` in `backend/`).

## Repository layout

| Path | Contents |
|---|---|
| `frontend/` | React app. `src/features/` holds the screens, `src/api/` the typed API client (types generated from `openapi.json`), and `src/mocks/` the dashboard's sample data until its endpoints exist. |
| `docs/` | [Technical plan](docs/TECHNICAL_PLAN.md): architecture, database design, API, financial methodology, ML strategy, roadmap |
| `backend/` | FastAPI app (Python 3.13, uv). See [backend/README.md](backend/README.md). |
| `docker-compose.yml` | Local PostgreSQL 18; the full stack arrives in Phase 7 |
| `.github/workflows/ci.yml` | Lint, type-check and tests for both halves, with a PostgreSQL service |

## Stack

| Layer | Technologies | State |
|---|---|---|
| Frontend | React, Vite, TypeScript, Tailwind CSS, React Router, TanStack Query and Table, React Hook Form, zod, Recharts, Lucide React, openapi-fetch | In use |
| Backend | Python, FastAPI, SQLAlchemy, Pydantic, Alembic | In progress |
| Database | PostgreSQL 18 | In use (Docker) |
| ML / AI | pandas, NumPy, scikit-learn, XGBoost, optional local LLM via Ollama | Planned |
| Infrastructure | Docker Compose, uv, ruff, mypy, pytest, ESLint, Vitest, GitHub Actions | In use |
