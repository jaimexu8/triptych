.PHONY: setup check full lint typecheck test web-build e2e image

PY_STAMP := .venv/.synced
WEB_STAMP := web/node_modules/.installed

$(PY_STAMP): pyproject.toml uv.lock
	uv sync --frozen
	@touch $@

$(WEB_STAMP): web/package.json web/package-lock.json
	cd web && npm ci --no-audit --no-fund
	@touch $@

setup: $(PY_STAMP) $(WEB_STAMP)

lint: setup
	uv run ruff format --check server tests
	uv run ruff check server tests
	cd web && npm run --silent lint

typecheck: setup
	uv run pyright
	cd web && npm run --silent typecheck

test: setup
	uv run pytest -q -n auto
	cd web && npm run --silent test

check: lint typecheck test

web-build: setup
	cd web && npx vite build

e2e: setup
	cd web && npx playwright test

image:
	docker build --target app -t triptych:check .

full: check web-build e2e
	uv run pytest -q -m slow
	$(MAKE) image
