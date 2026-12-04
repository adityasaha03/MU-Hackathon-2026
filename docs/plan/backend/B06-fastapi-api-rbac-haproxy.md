> **Purpose:** Build the FastAPI HTTP driving adapter, 6-role server-side RBAC, 5-step §12 request validator, mandated GET/PATCH routes, health probes, and HAProxy 2-replica load-balancer config (`R17`).
> **Who may edit:** Claiming agent (`feat/B06-fastapi-api-rbac-haproxy`).
> **When to read:** After `B01`, `B02`, and `B03` merge (Lane C).

# B06: FastAPI API, 6-Role RBAC, 5-Step Validator & HAProxy

Priority: P0 | Estimate: 90m | Needs: B01, B02, B03 | Contract: none | Requirements: REQ-001, REQ-003, REQ-004, REQ-006, REQ-013, REQ-014, REQ-025, REQ-026

## Goal
Expose the FastAPI application (`2` replicas behind HAProxy) implementing 6-role RBAC, the mandated §12 5-step validation pipeline and error envelope, `/auth/*`, `/services`, `/slo`, `/observations`, `/incidents`, `/incidents/{id}`, `PATCH /incidents/{id}`, `GET /history/{entity_id}`, `GET /events`, and `/health/live` + `/health/ready`.

## Read first
- [docs/API_REFERENCE.md](../../API_REFERENCE.md) (Global Conventions §12, Part 1 §§1–5, 7, 14, Part 2 auth/SLO/events/health)
- [docs/ARCHITECTURE.md](../../ARCHITECTURE.md) §§3, 5, 6
- [docs/REQUIREMENTS.md](../../REQUIREMENTS.md) (`REQ-013`, `REQ-014`, `REQ-025`)

## Owns
- `app/api/main.py` (FastAPI app factory, lifespan, CORS, exception handlers for §12 `{ error, message, detail }`)
- `app/api/auth.py` (6-role RBAC dependency, JWT/HMAC token issue & verify, `POST /auth/switch-role`, `GET /auth/me`)
- `app/api/validation.py` (5-step §12 validator: auth -> role -> payload -> resource/precondition -> state transition)
- `app/api/routes/read.py` (`GET /services`, `GET /slo`, `PUT /slo/{service}`, `GET /observations`, `GET /incidents`, `GET /incidents/{id}`, `PATCH /incidents/{id}`, `GET /history/{entity_id}`, `GET /events`)
- `app/api/routes/health.py` (`GET /health/live`, `GET /health/ready` checking Postgres + worker heartbeat)
- `infra/haproxy/haproxy.cfg` and `compose.yml` updates for `api-1`, `api-2`, `lb`
- `tests/contract/test_api_rbac_and_read_routes.py`

## Interface
- Routers mounted at `/` behind HAProxy (`:8000` / `:8080`).
- Uses `app/core/` domain engines (`B01`, `B03`) and `app/adapters/storage/` (`B02`) via dependency injection configured in `app/bootstrap/`.

## Tasks
- [x] Implement `app/api/auth.py` with 6 seeded roles (`sre`, `platform_engineer`, `service_owner`, `engineering_manager`, `viewer`, `security_reviewer`), token signing/verification, `POST /auth/switch-role`, and `GET /auth/me`.
- [x] Implement `app/api/validation.py` and global exception handlers producing exact §12 `{ "error": ..., "message": ..., "detail": ... }` envelopes (`401`, `403`, `404`, `409`, `422`, `503`).
- [x] Implement `app/api/routes/read.py`: `GET /services`, `GET /slo` (with exclusions, overlaps, counterfactuals, 4 paired burn tiers), `PUT /slo/{service}` (recomputes from stored data without re-ingestion), `GET /observations`, `GET /incidents`, `GET /incidents/{id}`, `PATCH /incidents/{id}`, `GET /history/{entity_id}`, `GET /events?after={seq}`.
- [x] Implement `app/api/routes/health.py` (`/health/live`, `/health/ready` returning `503` if Postgres is down).
- [x] Configure `infra/haproxy/haproxy.cfg` balancing `api-1` and `api-2` using `option httpchk GET /health/ready`.
- [x] Write `tests/contract/test_api_rbac_and_read_routes.py` verifying all RBAC matrix rules (`viewer` `403` on writes, `401` unauthenticated, `404` unknown ID, `PUT /slo/{service}` recomputation) and unskipping applicable `tests/contract/test_mandated_api.py` checks.

## Done when
- `uv run pytest tests/architecture tests/contract/test_api_rbac_and_read_routes.py` passes `100%`
- `uv run mypy app extensions` and `uv run ruff check app extensions tests` exit `0`
- `GET /health/live` and `GET /health/ready` respond cleanly on both API replicas behind HAProxy

## Tests
- Unauthenticated request to `/incidents` returns `401`; `viewer` calling `PATCH /incidents/{id}` returns `403`.
- `PUT /slo/payments-api` changing objective `99.9% -> 99%` updates remaining error budget immediately without re-ingesting telemetry.
- Validation order returns `401` before `403` before `422` before `404` before `409`.

## Handled elsewhere
- Attribution & revisions routes (`POST /incidents/{id}/attribution`, `GET /revisions`): `B09`
- Plans, approvals, actions, verification, closure routes: `B10`
- Self-observability `/metrics`, `/alerts`: `B12`
- `/replay`, `/agent/control`: `B14`
