# Run these targets from the festival-ocr/ folder.

# Pick up SPOTIFY_CACHE_PATH (and the rest) from .env when it exists.
-include .env
SPOTIFY_CACHE_PATH ?= .cache

.DEFAULT_GOAL := help
.PHONY: help install ocr review playlist clean

help:
	@echo "make install                            Install tesseract, uv and Python deps; create .env"
	@echo "make ocr IMAGE=poster.jpg [OUT=x.txt]   Extract text from a poster, then review it"
	@echo "make review FILE=lineup.txt             Review and correct an existing lineup file"
	@echo "make playlist NAME=\"...\" ARTISTS=x.txt  Create or update a Spotify playlist from a lineup file"
	@echo "    add DRY_RUN=1                       ...or only list what it would do, with no Spotify requests"
	@echo "    add TRACK_LIMIT=5                   ...tracks per artist, overriding TRACK_LIMIT_PER_ARTIST in .env"
	@echo "    add RESUME=1 or DISCARD=1           ...answer the resume prompt for an interrupted run in advance"
	@echo "make clean                              Remove .venv, Python caches, the saved Spotify login and interrupted runs"

install:
	brew bundle install --file=Brewfile --no-upgrade
	uv sync
	@if [ -f .env ]; then \
		echo ".env already exists, leaving it unchanged."; \
	else \
		cp .env.example .env; \
		echo "Created .env from .env.example. Set SPOTIFY_CLIENT_ID in it before running the playlist script."; \
	fi

ocr:
	@test -n "$(IMAGE)" || { echo "Usage: make ocr IMAGE=path/to/poster.jpg [OUT=path/to/output.txt]"; exit 1; }
	uv run festival_ocr.py "$(IMAGE)" $(if $(OUT),--output "$(OUT)")

review:
	@test -n "$(FILE)" || { echo "Usage: make review FILE=path/to/lineup.txt"; exit 1; }
	uv run lineup_review.py "$(FILE)"

playlist:
	@test -n "$(NAME)" && test -n "$(ARTISTS)" || { echo "Usage: make playlist NAME=\"Playlist name\" ARTISTS=path/to/lineup.txt"; exit 1; }
	$(if $(TRACK_LIMIT),TRACK_LIMIT_PER_ARTIST="$(TRACK_LIMIT)") uv run headliner_playlist_create.py --playlist "$(NAME)" --artists "$(ARTISTS)" $(if $(DRY_RUN),--dry-run) $(if $(RESUME),--resume) $(if $(DISCARD),--discard)

clean:
	rm -rf .venv
	rm -f "$(SPOTIFY_CACHE_PATH)"
	rm -rf .runs
	find . -type d -name __pycache__ -prune -exec rm -rf {} +
