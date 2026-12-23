# Backend

FastAPI app (Python 3.13, managed with [uv](https://docs.astral.sh/uv/)). The layout and layering rules are in [docs/TECHNICAL_PLAN.md](../docs/TECHNICAL_PLAN.md) §1–2.

## Run it

From the repository root, start the database once (PostgreSQL 18 in Docker, data kept in a volume):

```sh
cp .env.example .env          # optional: the defaults already match
docker compose up -d db
```

Then from `backend/`:

```sh
uv sync                                   # create .venv with the locked dependencies
uv run alembic upgrade head               # create or update the schema
uv run uvicorn app.main:app --reload      # http://localhost:8000/api/docs
```

With the frontend dev server running, the app reaches the API through Vite's `/api` proxy.

## Schema changes

Models live in `app/models/`, migrations in `alembic/versions/`. After changing a model:

```sh
uv run alembic revision --autogenerate -m "describe the change"
```

Review the generated file by hand before applying it: autogenerate misses extensions, triggers, data and renamed columns. `tests/integration/test_migrations.py` fails if the models and the migrations ever disagree.

## Synthetic data

```sh
LRS_DEMO_PASSWORD="choose-a-password" uv run python -m app.cli seed --reset
```

In PowerShell: `$env:LRS_DEMO_PASSWORD = "choose-a-password"; uv run python -m app.cli seed --reset`.

This generates three years of synthetic history and a year of forward schedules (seed 42, business date 2026-11-12) and loads it in about 10 seconds. It replaces counterparties, deals, cash flows, positions and FX rates, but keeps users and the audit trail. Without `--reset` it refuses to touch a database that already has data. `--seed N` and `--reference-date YYYY-MM-DD` change the dataset; `--small` makes a 120-day one. It prints the dataset hash: the same options always give the same hash.

With `LRS_DEMO_PASSWORD` set (at least 12 characters), it also creates `admin@lrs.local`, `analyst@lrs.local` and `viewer@lrs.local` with that password, if they don't exist yet.

## Signing in

Sign in as a demo user, or create an admin yourself:

```sh
uv run python -m app.cli create-admin --email you@example.com --name "Your Name"
```

It prompts for the password (at least 12 characters), or reads `LRS_ADMIN_PASSWORD`. Then `POST /api/v1/auth/login` with that email and password, and send the returned `access_token` as `Authorization: Bearer ...`; the Swagger page's Authorize button does this for you.

## API types for the frontend

The frontend's types are generated from this API's OpenAPI document. After changing a route or schema:

```sh
uv run python -m app.cli openapi --out ../frontend/openapi.json
cd ../frontend && npm run gen:api && npm run typecheck
```

`tests/unit/test_openapi_snapshot.py` fails until `openapi.json` is refreshed, and CI fails if `src/api/schema.ts` is stale.

## Checks

The same commands CI runs:

```sh
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run pytest --cov                       # integration tests need the database
uv run pytest -m "not integration"        # without the database
```

Integration tests use `TEST_DATABASE_URL` (default: the `lrs_test` database that `docker compose` creates).

To run the checks on every commit: `uv run pre-commit install` (config in the repository root).
