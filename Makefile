.PHONY: bootstrap smoke test lint typecheck arch-test scenarios chaos

UV := uv

bootstrap:
	$(UV) sync --extra dev

lint:
	$(UV) run ruff check app extensions tests

typecheck:
	$(UV) run mypy app extensions

arch-test:
	$(UV) run pytest tests/architecture

test:
	$(UV) run pytest tests/architecture tests/unit tests/contract

smoke:
	$(UV) run pytest tests/architecture tests/unit -q

scenarios:
	$(UV) run pytest tests/scenarios

chaos:
	$(UV) run pytest tests/chaos
