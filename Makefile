# Run these targets from the repo root.

# Pick up SPOTIFY_CACHE_PATH (and the rest) from .env when it exists.
-include .env
SPOTIFY_CACHE_PATH ?= .cache
# For make help: the track limit from .env, or the script's default.
TRACK_LIMIT_NOW = $(if $(TRACK_LIMIT),the $(TRACK_LIMIT) set in .env,the default 3)
MARKET_NOW = $(if $(MARKET),the $(MARKET) set in .env,the default US)
SKIP_REMIXES_NOW = $(if $(filter 1,$(SKIP_REMIXES)),skipped in .env,kept by default)

.DEFAULT_GOAL := help
.PHONY: help install ocr review playlist test lint ocr-score clean

help:
	@echo "make install                              Install Python deps and create .env (on macOS, also tesseract and uv)"
	@echo "make ocr IMAGE=poster.jpg [LINEUP=x.txt]  Extract text from a poster, then review it"
	@echo "    add AUTO_CROP=1                       ...try extra views for posters with busy artwork"
	@echo "make review LINEUP=x.txt                  Review and correct an existing lineup file"
	@echo "make playlist NAME=\"...\" LINEUP=x.txt     Create or update a Spotify playlist from a lineup file"
	@echo "    add DRY_RUN=1                         ...or only list what it would do, with no Spotify requests"
	@echo "    add TRACK_LIMIT=N                     ...tracks per artist, instead of $(TRACK_LIMIT_NOW)"
	@echo "    add MARKET=GB                         ...country whose catalog to search, instead of $(MARKET_NOW)"
	@echo "    add SKIP_REMIXES=1                    ...leave out remixes (0 keeps them; now $(SKIP_REMIXES_NOW))"
	@echo "    add PHOTO=poster.jpg                  ...cover image for a new playlist (default: none, Spotify makes one)"
	@echo "    add DESCRIPTION=\"...\"                 ...description for a new playlist, up to 300 characters (default: \"playlist generated from github.com/santannajade/lineup\")"
	@echo "    add RESUME=1 or DISCARD=1             ...answer the resume prompt for an interrupted run in advance"
	@echo "make test                                 Run the test suite (no Spotify requests; ignores your .env and login)"
	@echo "    add UPDATE_FIXTURES=1                 ...re-record the OCR fixture from real Tesseract first (review with git diff)"
	@echo "make lint                                 Check the code with ruff (lint, formatting) and mypy (types)"
	@echo "make ocr-score                            Score OCR on the sample posters with known lineups (needs Tesseract)"
	@echo "make clean                                Remove .venv, Python and test caches, the saved Spotify login and interrupted runs"

install:
	@if command -v brew >/dev/null 2>&1; then \
		echo "brew bundle install --file=Brewfile --no-upgrade"; \
		brew bundle install --file=Brewfile --no-upgrade; \
	else \
		missing=""; \
		for tool in tesseract uv; do command -v $$tool >/dev/null 2>&1 || missing="$$missing $$tool"; done; \
		if [ -n "$$missing" ]; then \
			echo "Not installed:$$missing. Install what's missing first: see Prerequisites in README.md."; \
			exit 1; \
		fi; \
	fi
	uv sync
	@if [ -f .env ]; then \
		echo ".env already exists, leaving it unchanged."; \
	else \
		cp .env.example .env; \
		echo "Created .env from .env.example. Set SPOTIFY_CLIENT_ID in it before running the playlist script."; \
	fi

ocr:
	@test -n "$(IMAGE)" || { echo "Usage: make ocr IMAGE=path/to/poster.jpg [LINEUP=path/to/lineup.txt]"; exit 1; }
	uv run ocr.py "$(IMAGE)" $(if $(LINEUP),--output "$(LINEUP)") $(if $(filter 1,$(AUTO_CROP)),--auto-crop)

review:
	@test -n "$(LINEUP)" || { echo "Usage: make review LINEUP=path/to/lineup.txt"; exit 1; }
	uv run review.py "$(LINEUP)"

playlist:
	@test -n "$(NAME)" && test -n "$(LINEUP)" || { echo "Usage: make playlist NAME=\"Playlist name\" LINEUP=path/to/lineup.txt"; exit 1; }
	$(if $(TRACK_LIMIT),TRACK_LIMIT="$(TRACK_LIMIT)") $(if $(MARKET),MARKET="$(MARKET)") $(if $(SKIP_REMIXES),SKIP_REMIXES="$(SKIP_REMIXES)") uv run playlist.py --playlist "$(NAME)" --lineup "$(LINEUP)" $(if $(PHOTO),--photo "$(PHOTO)") $(if $(DESCRIPTION),--description "$$DESCRIPTION") $(if $(DRY_RUN),--dry-run) $(if $(RESUME),--resume) $(if $(DISCARD),--discard)

test:
	$(if $(UPDATE_FIXTURES),UPDATE_FIXTURES=1) uv run pytest

lint:
	uv run ruff check .
	uv run ruff format --check .
	uv run mypy

ocr-score:
	uv run score_ocr.py --missed

clean:
	rm -rf .venv
	rm -f "$(SPOTIFY_CACHE_PATH)"
	rm -rf .runs .pytest_cache
	find . -type d -name __pycache__ -prune -exec rm -rf {} +
