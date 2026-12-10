.PHONY: test coverage lint format run dev build build-browser ci changelog bump release docs docs-build docs-screenshots compare-ui

ci:
	uv run ruff check review_app/ tests/
	uv run ruff format --check review_app/ tests/
	uv run pytest tests/

test:
	uv run pytest tests/

coverage:
	uv run pytest tests/ --cov=review_app/backend --cov-report=term-missing

lint:
	uv run ruff check review_app/ tests/ --fix

format:
	uv run ruff format review_app/ tests/ scripts/

run:
	uv run python -m review_app.app.entry_point

dev:
	uv run python -m review_app.app.entry_point --dev

build:
	uv run pyinstaller video_annotation.spec --clean --noconfirm

build-browser:
	pnpm --dir frontend install --frozen-lockfile
	pnpm --dir frontend run build --outDir ../build/browser-frontend --emptyOutDir
	uv run pyinstaller video_annotation.spec --workpath build/browser-desktop --clean --noconfirm -- --browser

changelog:
	uvx git-cliff --unreleased

bump:
	$(eval VERSION ?= $(shell uvx git-cliff --bumped-version 2>/dev/null | sed 's/^v//'))
	@[ -n "$(VERSION)" ] || (echo "Could not determine next version from commits" && exit 1)
	sed -i 's/__version__ = ".*"/__version__ = "$(VERSION)"/' review_app/__init__.py
	@echo "Version bumped to $(VERSION)"

docs:
	uv run --group docs mkdocs serve

docs-build:
	uv run --group docs mkdocs build --strict

# Regenerate userdocs/img/*.jpg: drives the first-run wizard (empty DB) and the
# main pages (seeded demo DB) headlessly. Requires ffmpeg + chromium +
# chromedriver on PATH. The real user data dir is never touched.
docs-screenshots:
	bash scripts/screenshots/capture.sh

# Launch NiceGUI and the TypeScript rewrite against isolated copies of the same DB,
# then capture side-by-side screenshots for their overlapping workflows.
compare-ui:
	uv run --with selenium --with pillow python scripts/screenshots/compare.py $(COMPARE_UI_ARGS)

release:
	$(eval VERSION ?= $(shell uvx git-cliff --bumped-version 2>/dev/null | sed 's/^v//'))
	@[ -n "$(VERSION)" ] || (echo "Could not determine next version from commits" && exit 1)
	sed -i 's/__version__ = ".*"/__version__ = "$(VERSION)"/' review_app/__init__.py
	git add review_app/__init__.py
	git commit -m "chore: release $(VERSION)"
	git tag "v$(VERSION)"
	@echo "Tagged v$(VERSION) — push with: git push origin main v$(VERSION)"
