> **Purpose:** Bootstrap Python 3.12 + Node 24/pnpm workspace, CI pipelines, Docker Compose core skeleton, config files, and the build-failing hexagonal architecture boundary test.
> **Who may edit:** Claiming agent (`feat/S00-bootstrap-ci-compose`).
> **When to read:** First chunk in Wave 1 (Lane C).

# S00: Monorepo Bootstrap, CI & Hexagonal Boundary Guard

Priority: P0 | Estimate: 45m | Needs: none | Contract: none | Requirements: REQ-025, REQ-026

## Goal
Every agent can clone `dev`, run `uv sync`, `ruff`, `mypy`, `pytest tests/architecture`, and `docker compose config` cleanly, and GitHub Actions validates PRs to `dev` while enforcing hexagonal import isolation from day one.

## Read first
- [AGENTS.md](../../../AGENTS.md)
- [docs/ARCHITECTURE.md](../../ARCHITECTURE.md) §§1–3, §§7–9
- [docs/inputs/master-plan.md](../../inputs/master-plan.md) §§3.1, 3.5, 8.2, 8.5

## Owns
- `pyproject.toml`, `uv.lock`, `.python-version` (`3.12`)
- `Makefile`, `.env.example`, `.gitignore` (preserve `docs/reference/` ignore rule)
- `.github/workflows/ci.yml`
- `infra/compose/docker-compose.yml` (core profile: `db`, `collector`, `metrics`, `logs`, `traces`, `git`, `lb`, `api-1`, `api-2`, `worker`)
- `config/slo.yaml`, `config/policies.yaml`, `config/roles.yaml`, `config/adapters.yaml`, `config/extensions.yaml`
- Package `__init__.py` markers under `app/`, `extensions/`, `tests/`
- `tests/architecture/test_hexagonal_boundaries.py`

## Interface
- Provides runnable Python package `app`, config YAML schemas loaded by `app/bootstrap`, and `tests/architecture/test_hexagonal_boundaries.py` failing if any file under `app/core/` imports forbidden modules (`fastapi`, `pydantic`, `sqlalchemy`, `psycopg`, `httpx`, `requests`, `google`, `openai`, `anthropic`, `opentelemetry`, `git`, `kubernetes`, `simpy`, `numpy`, `sklearn`, `flwr`, `web3`, `cryptography`, `app.adapters`, `app.api`, `app.worker`, `extensions`).
- Provides `config/extensions.yaml` with all P1/P2 flags defaulting to `false` (except `notifications.inapp: true` and `privacy.*: true`).

## Tasks
- [x] Create `.python-version` (`3.12`), `pyproject.toml` (Python `>=3.12`, FastAPI, Uvicorn, Pydantic v2, SQLAlchemy, psycopg3, Alembic, httpx, structlog, pyyaml, google-genai, pytest, ruff, mypy), and generate `uv.lock`.
- [x] Create directory skeleton (`app/core/{domain,ports,policies,stages,events}/`, `app/adapters/...`, `app/api/`, `app/worker/`, `app/bootstrap/`, `extensions/`, `tests/{unit,contract,architecture,replay,chaos,scenarios,integration}/`, `docs/{adr,c4,evidence}/`) with `__init__.py` files.
- [ ] Create `.env.example` (keys from `docs/ARCHITECTURE.md` §8 with placeholder values only) and update `.gitignore` (keep `docs/reference/`, add `.env`, `.venv/`, `node_modules/`, `__pycache__/`, `.pytest_cache/`, `.mypy_cache/`).
- [ ] Create `config/slo.yaml` (default 99.9%, 30d window, 4 burn tiers, exclusion rules), `config/policies.yaml` (30m human recency, `EMERGENCY-` pattern, agent budgets: 12 steps, 20 tool calls, 8000 tokens, 120s, 3 actions/hr/incident), `config/roles.yaml` (6 seeded roles), `config/adapters.yaml`, and `config/extensions.yaml`.
- [ ] Create `infra/compose/docker-compose.yml` defining `db` (postgres:16), `collector`, `metrics`, `logs`, `traces`, `git`, `lb`, `api-1`, `api-2`, `worker` with lane-configurable ports via `.env`.
- [ ] Write `Makefile` targets (`bootstrap`, `smoke`, `test`, `lint`, `typecheck`, `arch-test`, `scenarios`, `chaos`) and `.github/workflows/ci.yml` running `ruff`, `mypy`, `pytest tests/architecture` on PRs to `dev` and pushes to `dev`.
- [ ] Write `tests/architecture/test_hexagonal_boundaries.py` using Python `ast` to scan all `.py` files in `app/core/` and verify it catches an injected forbidden import in a unit self-test (without leaving the bad import).

## Done when
- `ruff check app tests` exits `0`
- `mypy app` exits `0`
- `pytest tests/architecture/test_hexagonal_boundaries.py` exits `0` (all assertions pass)
- `docker compose -f infra/compose/docker-compose.yml config` validates (if Docker installed; otherwise validate YAML syntax with `python -c "import yaml; yaml.safe_load(open('infra/compose/docker-compose.yml'))"`)

## Tests
- Architecture boundary AST test passes on clean `app/core/` and rejects simulated `import fastapi` / `from app.adapters import ...` / `import sqlalchemy` inside a temporary AST test case.

## Handled elsewhere
- OTel Collector, Prometheus, Loki, Tempo configs: `B07`
- HAProxy config & FastAPI Dockerfiles: `B06`
- Frontend workspace (`web/`): `F01a`
