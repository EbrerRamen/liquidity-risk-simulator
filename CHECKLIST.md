# Development Checklist

Living checklist. Update it at the end of every milestone. Details for each item are in [docs/TECHNICAL_PLAN.md](docs/TECHNICAL_PLAN.md) §7.

Legend: `[x]` done · `[ ]` to do · `[~]` in progress

## Current state (2026-12-26)

Phases 1 to 3 are done. Every screen, the dashboard included, runs on the real API and the seeded PostgreSQL database, through a client typed from the backend's OpenAPI document. The in-browser sample data is gone. The dashboard's figures are SQL aggregates with the §5 formulas (L0, the AL path, survival horizon, SLCI, HHI); figures that need later phases (model bands, anomalies, active scenarios, the previous SLCI) come back empty or null and the screen says why.

**Next up:** Phase 4, the calculation engine (M4.1), which the dashboard switches to in M4.3.

## Phase 1: Planning
- [x] Requirements analysis and ambiguity resolutions (§0.3)
- [x] System architecture (§1)
- [x] Directory structure (§2)
- [x] Database design and ER diagrams (§3)
- [x] API specification (§4)
- [x] Financial methodology (§5)
- [x] ML strategy and synthetic data design (§6)
- [x] Roadmap and testing strategy (§7)
- [x] Technical challenges (§8)
- [x] Plan reviewed and open questions answered (§9)

## Phase 2: Backend foundation
- [x] M2.1 Tooling: monorepo, uv, ruff, mypy, pytest, pre-commit, `.env.example`, CI (lint + tests + Postgres)
  - [x] `backend/`: uv project on Python 3.13, FastAPI app with `/api/v1/health` and `/health/ready`, ruff, mypy (strict), pytest with coverage
  - [x] `docker-compose.yml` with PostgreSQL 18 (`lrs` and `lrs_test` databases), `.env.example`
  - [x] Frontend: ESLint and Vitest, with first tests for decimal parsing, the business-day calendar and number formatting
  - [x] `.pre-commit-config.yaml`; `.github/workflows/ci.yml` (backend with a Postgres service, frontend lint, type-check, test, build)
  - [x] CI green on GitHub (exit criterion)
- [x] M2.2 Database: ORM models, initial Alembic migration, reference data, app settings
  - [x] SQLAlchemy models for the 17 Phase 2 tables, with the §3.4 checks, partial and trigram indexes, and optimistic locking
  - [x] Initial migration: pg_trgm, the append-only trigger on `audit_logs`, 7 currencies, 15 countries, the settings row
  - [x] Tests: upgrade, downgrade and upgrade again on a fresh database (exit criterion); models and migration match; the database enforces its rules
- [x] M2.3 Security core: JWT auth, refresh rotation, RBAC, audit helper, problem+json errors, request IDs
  - [x] `/auth/login`, `/refresh`, `/logout`, `/me`: argon2id, lockout after 5 failures, rotating refresh cookie with reuse detection, every attempt audited
  - [x] Role guards on every route; `/system/info` and `/system/settings` (GET, PATCH with optimistic locking and audit)
  - [x] problem+json errors, request IDs on every response, security headers, JSON logs; `python -m app.cli create-admin`
  - [x] RBAC matrix test: a written-down role table checked against the code and against real requests (exit criterion)
- [x] M2.4 CRUD APIs for all master data, plus the deal schedule engine (day count, Modified Following)
  - [x] Shared list machinery: paging, allow-listed sorting, filters, search, CSV export (formula-safe), optimistic locking, FX conversion at the business date
  - [x] Schedule engine (`app/engines/schedule.py`): golden tests in `tests/golden/schedules.json`, also run against the frontend's engine (exit criterion, part 1)
  - [x] Counterparties (with exposure, summary, rating history), deals (booking, preview, amendment, cancel), cash flows (manual flows, settle, fail, cancel)
  - [x] Every mutation audited, checked by a scenario covering every write route (exit criterion, part 2)
  - [x] Funding sources, liquid assets, cash accounts, currency exposures, FX rates, users, audit-log endpoint, `/currencies` and `/countries`
- [x] M2.5 Synthetic data generator and `lrs seed` (reproducible, under 60s)
  - [x] `app/synthetic/`: seeded NumPy generator for counterparties, rating history, FX, deals (schedules from the engine), cash flows with delays and failures, operational flows, positions and labelled anomalies
  - [x] `python -m app.cli seed`: loads with `COPY`, needs `--reset` to replace data, keeps users and the audit trail, records the run in `seed_runs`; demo users when `LRS_DEMO_PASSWORD` is set
  - [x] Hash test: same seed, same dataset, across runs, hash seeds and operating systems (exit criterion, part 1)
  - [x] Full seed in about 10s locally and 17s in CI, tested against the 60s limit (exit criterion, part 2)

## Phase 3: Frontend foundation
- [x] M3.1 Design system: tokens, typography, UI primitives, chart wrappers, generated API types
  - [x] Vite, TypeScript, Tailwind v4, tokens, typography, UI primitives, Recharts chart wrappers
  - [x] Component gallery at `/design-system` (development builds only)
  - [x] Generated API types: `python -m app.cli openapi` writes `frontend/openapi.json`, `npm run gen:api` turns it into `src/api/schema.ts`; tests in both halves fail when either is stale
- [x] M3.2 App shell, auth flow, role-aware navigation
  - [x] Sign-in page, app shell, sidebar, top bar with breadcrumb, role-aware navigation and route guards
  - [x] Session restored on reload, access token refreshed before expiry (httpOnly refresh cookie); a request that meets an expired token refreshes once and retries
  - [x] Edit actions hidden from viewers
  - [x] Error boundary: a failing page is replaced inside the shell; a full-page fallback covers the shell itself
  - [x] Users screen (`/admin/users`): create, edit name and role, deactivate and reactivate; admins can't demote or deactivate themselves or the last admin
  - [x] Settings screen (`/admin/settings`): simulation business date (moves every as-of calculation), minimum liquidity buffer, facilities default
  - [x] Working against the real auth API (exit criterion)
- [x] M3.3 Data management screens (tables, filters, forms, drawers, CSV export)
  - [x] Shared list, detail and editor components: paging, sorting, filters, search, detail drawers, zod-validated forms, CSV export
  - [x] Counterparties, MM deals (with schedule preview), cash flows, funding sources, liquid assets, cash accounts, currency exposures, FX rates
  - [x] Audit Log screen (`/admin/audit`): cursor-paged, filters by user, action, record type and date, field-level diffs; sign-ins are audited
  - [x] Full CRUD against the real API and seeded data (exit criterion): every screen checked in a browser as viewer, analyst and admin
- [x] M3.4 Dashboard v1 (SQL aggregates, date-range filter, drill-down)
  - [x] KPIs, cash history, projection, flows, maturity, concentration and risk charts, maturities table, findings
  - [x] Horizon, lookback and currency filters kept in the URL, drill-down links to the data screens
  - [x] Loading, empty and error states
  - [x] Ten `/dashboard/*` endpoints over SQL aggregates, tested against a hand-checked book (L0, AL path, survival, SLCI, HHI, history at historical FX)
  - [x] Dashboard renders the seeded data (exit criterion): checked in a browser across horizons, lookbacks and single currencies; sample data removed

## Phase 4: Financial calculation engine
- [ ] M4.1 Core position engine plus worked-example golden test plus Hypothesis invariants
- [ ] M4.2 Gaps, ladder, WAM, FR/SH, SLCI, concentration, funding dependency, NOP
- [ ] M4.3 Liquidity API and UI, dashboard switched to engine KPIs
- [ ] M4.4 `docs/methodology/liquidity.md` (all examples are tests)

## Phase 5: Stress testing
- [ ] M5.1 Lever schemas, scenario CRUD, presets, templates endpoint
- [ ] M5.2 Stress engine: baseline, levers a–e, FX netting, attribution
- [ ] M5.3 Execution persistence, fingerprints, comparison
- [ ] M5.4 Scenario builder, results and comparison UI

## Phase 6: AI/ML
- [ ] M6.1 Forecast datasets, features, backtest framework, baselines
- [ ] M6.2 Ridge/XGBoost forecaster, conformal intervals, champion selection
- [ ] M6.3 Anomaly detection, evaluation against ground truth, review workflow
- [ ] M6.4 Counterparty scorecard, delay-propensity model, risk matrix UI
- [ ] M6.5 Insights: facts, rules, templates, optional Ollama, guardrails
- [ ] M6.6 Model registry UI and generated `docs/ml-evaluation.md`

## Phase 7: Reports and finalisation
- [ ] M7.1 PDF and CSV report exports
- [ ] M7.2 Dockerfiles, Docker Compose (`migrate`, `llm` profile), CI image build and smoke test
- [ ] M7.3 Test hardening and coverage targets
- [ ] M7.4 Documentation complete (README, architecture, ER, API, methodology, limitations)

## Stretch backlog (after Phase 7 only)
- [ ] Reverse stress testing
- [ ] Monte Carlo stress distributions
- [ ] Holiday calendars
- [ ] CSV bulk import
- [ ] Light theme
- [ ] End-of-day simulation (advance business date)
- [ ] Counterparty groups
- [ ] Methodology Q&A (retrieval-grounded)
