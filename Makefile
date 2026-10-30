UV ?= uv
PNPM ?= pnpm
PYTHON ?= /usr/bin/python3
BACKEND_DIR := backend
VENV := $(BACKEND_DIR)/.venv
UV_CACHE_DIR ?= $(BACKEND_DIR)/.uv-cache
APT_PACKAGES := python3-picamera2 python3-libcamera ffmpeg alsa-utils
# Coral Edge TPU runtime (feranick's maintained libedgetpu builds; Google's apt
# repo stops at bullseye). Once libedgetpu is installed, every backend sync
# keeps the coral group, since uv sync removes packages it was not asked for.
LIBEDGETPU_TAG := 16.0TF2.19.1-1
LIBEDGETPU_DEB := libedgetpu1-std_16.0tf2.19.1-1.$(shell . /etc/os-release 2>/dev/null && echo $$VERSION_CODENAME)_arm64.deb
CORAL_GROUP := $(if $(shell /sbin/ldconfig -p 2>/dev/null | grep libedgetpu.so.1),--group coral)
# Camera Pis for `make deploy`; override with HOSTS="officepi venus".
DEPLOY_HOSTS ?= pi4cam officepi venus
HOSTS ?= $(DEPLOY_HOSTS)
export DEPLOY_USER ?= michael

.PHONY: help install install-backend install-backend-pi install-apt install-coral install-frontend build download-models export-config run dev dev-backend dev-frontend dev-server test test-backend lint format svc-start svc-stop svc-restart logs clean-backend-venv deploy update setup-pi install-jupiter update-jupiter archive-stats archive-maintain archive-analyze archive-logs analyze-logs server-logs

help:
	@echo "  make install             Install backend and frontend dependencies"
	@echo "  make install-backend     Sync backend Python packages with uv"
	@echo "  make install-backend-pi  Install Pi apt packages, then create uv venv with system site packages"
	@echo "  make install-apt         Install Raspberry Pi apt packages for picamera2/libcamera"
	@echo "  make install-coral       Install the Coral Edge TPU runtime (libedgetpu + ai-edge-litert)"
	@echo "  make install-frontend    Install frontend packages with pnpm"
	@echo "  make build               Build frontend assets served by the backend"
	@echo "  make download-models     Download model files for subject detection"
	@echo "  make export-config       Back up settings and cameras from config.json"
	@echo "  make run                 Start the camera node API on :8000 (no UI: that is jupiter's)"
	@echo "  make dev                 On a Pi: the camera node API with reload on :8000"
	@echo "  make dev-backend         Same as dev"
	@echo "  make dev-frontend        Vite on :3000; point it at a dev-server or a real jupiter"
	@echo "  make dev-server          jupiter's UI server on :8000 against a seeded fake archive"
	@echo "  make test                Run backend tests"
	@echo "  make lint                Lint and format-check the frontend"
	@echo "  make format              Format the frontend with Prettier"
	@echo "  make deploy              Build the frontend and update every Pi (HOSTS=\"a b\" for some)"
	@echo "  make setup-pi HOST=name  Bootstrap a new camera Pi, then deploy to it"
	@echo "  make update              On a Pi: pull and apply the update (used by deploy)"
	@echo "  make install-jupiter     On jupiter (sudo): install the archive service, user and checkout"
	@echo "  make update-jupiter      On jupiter: pull /opt/catcam and sync its deps (the timer picks it up)"
	@echo "  make archive-stats       On jupiter: what the archive holds, per camera"
	@echo "  make archive-maintain    On jupiter: reconcile, check the cameras and prune now (ARGS=\"--camera venus\")"
	@echo "  make archive-analyze     On jupiter: run detection by hand (ARGS=\"--compare --since 2026-10-29\", \"--force\")"
	@echo "  make archive-logs        On jupiter: tail the archive maintenance logs"
	@echo "  make analyze-logs        On jupiter: tail the detection logs"
	@echo "  make server-logs         On jupiter: tail the UI server logs"
	@echo "  make svc-start           Install deps and start full app systemd service"
	@echo "  make svc-stop            Stop and remove systemd service"
	@echo "  make svc-restart         Stop and reinstall systemd service"
	@echo "  make clean-backend-venv  Remove backend uv venv"
	@echo "  make logs                Tail service logs"

install: install-backend install-frontend

install-backend:
	cd $(BACKEND_DIR) && UV_CACHE_DIR=.uv-cache $(UV) sync --dev $(CORAL_GROUP)

install-backend-pi: install-apt
	cd $(BACKEND_DIR) && UV_CACHE_DIR=.uv-cache $(UV) venv --python $(PYTHON) --system-site-packages
	cd $(BACKEND_DIR) && UV_CACHE_DIR=.uv-cache $(UV) sync --dev $(CORAL_GROUP)
	cd $(BACKEND_DIR) && UV_CACHE_DIR=.uv-cache $(UV) run python -c "from picamera2 import Picamera2; print(Picamera2.global_camera_info())"

install-coral:
	@tmp=$$(mktemp -d) && \
	curl -fsSL -o $$tmp/$(LIBEDGETPU_DEB) \
		https://github.com/feranick/libedgetpu/releases/download/$(LIBEDGETPU_TAG)/$(LIBEDGETPU_DEB) && \
	sudo apt install -y $$tmp/$(LIBEDGETPU_DEB); \
	status=$$?; rm -rf $$tmp; exit $$status
	sudo usermod -aG plugdev $$USER
	cd $(BACKEND_DIR) && UV_CACHE_DIR=.uv-cache $(UV) sync --dev --group coral

install-apt:
	sudo apt update
	sudo apt install -y $(APT_PACKAGES)

install-frontend:
	cd frontend && $(PNPM) install --frozen-lockfile

build:
	cd frontend && $(PNPM) run build

download-models:
	bash scripts/download_models.sh

export-config:
	cd $(BACKEND_DIR) && UV_CACHE_DIR=.uv-cache $(UV) run python scripts/export_config.py

test: test-backend

test-backend:
	cd $(BACKEND_DIR) && UV_CACHE_DIR=.uv-cache $(UV) run pytest -v

lint:
	cd frontend && $(PNPM) run lint && $(PNPM) run format:check

format:
	cd frontend && $(PNPM) run format

run:
	./scripts/run.sh

dev:
	cd $(BACKEND_DIR) && UV_CACHE_DIR=.uv-cache $(UV) run uvicorn catcam.app:app --host 0.0.0.0 --port 8000 --reload

dev-backend: dev

# Frontend development without footage: seed backend/.dev-archive with
# synthetic clips (and the real cameras' URLs, so the relayed routes reach the
# Pis), then serve the UI from it on :8000, where Vite expects the API.
dev-server:
	cd $(BACKEND_DIR) && UV_CACHE_DIR=.uv-cache $(UV) run python scripts/seed_dev_archive.py .dev-archive \
		&& CATCAM_DATA_DIR=.dev-archive UV_CACHE_DIR=.uv-cache $(UV) run uvicorn catcam.server.app:app --host 0.0.0.0 --port 8000 --reload

dev-frontend:
	cd frontend && $(PNPM) run dev

svc-start: export UV_VENV_CLEAR=1
svc-start: install-backend-pi
	./scripts/install-service.sh

svc-restart: svc-stop svc-start

deploy:
	./scripts/deploy.sh $(HOSTS)

setup-pi:
	@test -n "$(HOST)" || { echo "usage: make setup-pi HOST=name"; exit 2; }
	./scripts/setup-pi.sh $(HOST)

# Pull first, then run the new update.sh, never the copy git is replacing.
update:
	old=$$(git rev-parse HEAD) && git pull --ff-only && ./scripts/update.sh $$old

# jupiter runs the archive from its own checkout under the catcam user, not
# from this one. No restart: the next timer run picks up the new code.
JUPITER_CHECKOUT := /opt/catcam
JUPITER_PY := $(JUPITER_CHECKOUT)/backend/.venv/bin/python
# sudo keeps the caller's cwd, which catcam cannot read, and uv searches the
# cwd for config, so every command changes directory *as catcam* (inside the
# sudo) before running. git and uv run from catcam's home; python from the
# backend dir, where the catcam package lives (pyproject has package = false,
# so it is not installed into the venv).
AS_CATCAM := sudo -H -u catcam env PATH=/usr/local/bin:/usr/bin:/bin CATCAM_DATA_DIR=/srv/catcam sh -c
ARCHIVE := $(AS_CATCAM) 'cd $(JUPITER_CHECKOUT)/backend && exec $(JUPITER_PY) -m catcam.archive "$$@"' --

install-jupiter:
	sudo ./scripts/install-jupiter.sh

# A frontend build to install comes from one of two places: DIST_STAGING, as
# shipped by `make deploy HOSTS=jupiter` from the laptop into the deploy
# user's home (consumed after install), or BUILD=1, which builds it here in
# the dev checkout (jupiter has pnpm; the Pis don't) and installs that.
# Either way it is copied in as root (catcam can't read the caller's home)
# and then owned by catcam.
ifdef BUILD
DIST_STAGING := $(CURDIR)/frontend/dist
endif
update-jupiter:
ifdef BUILD
	cd frontend && $(PNPM) install --frozen-lockfile && $(PNPM) run build
endif
	@$(AS_CATCAM) 'cd /var/lib/catcam \
		&& old=$$(git -C $(JUPITER_CHECKOUT) rev-parse HEAD) \
		&& git -C $(JUPITER_CHECKOUT) pull --ff-only \
		&& UV_CACHE_DIR=/var/lib/catcam/.cache/uv /usr/local/bin/uv sync --python 3.13 --project $(JUPITER_CHECKOUT)/backend --no-dev \
		&& if git -C $(JUPITER_CHECKOUT) diff --quiet $$old HEAD -- scripts/install-jupiter.sh; then exit 0; else exit 3; fi' \
	|| { rc=$$?; [ $$rc -eq 3 ] || exit $$rc; echo "install-jupiter.sh changed; re-running it"; sudo $(JUPITER_CHECKOUT)/scripts/install-jupiter.sh; }
	@if [ -n "$(DIST_STAGING)" ] && [ -d "$(DIST_STAGING)" ]; then \
		echo "installing frontend build from $(DIST_STAGING)"; \
		sudo rm -rf $(JUPITER_CHECKOUT)/frontend/dist.new \
		&& sudo cp -a "$(DIST_STAGING)" $(JUPITER_CHECKOUT)/frontend/dist.new \
		&& sudo chown -R catcam:catcam $(JUPITER_CHECKOUT)/frontend/dist.new \
		&& sudo rm -rf $(JUPITER_CHECKOUT)/frontend/dist \
		&& sudo mv $(JUPITER_CHECKOUT)/frontend/dist.new $(JUPITER_CHECKOUT)/frontend/dist \
		&& if [ -z "$(BUILD)" ]; then rm -rf "$(DIST_STAGING)"; fi; \
	fi
	@if systemctl is-enabled --quiet catcam-server 2>/dev/null; then \
		echo "restarting catcam-server"; sudo systemctl restart catcam-server; \
	fi

archive-stats:
	@$(ARCHIVE) stats

archive-maintain:
	@$(ARCHIVE) maintain $(ARGS)

archive-analyze:
	@$(ARCHIVE) analyze $(ARGS)

archive-logs:
	journalctl -u catcam-archive -f --no-pager

analyze-logs:
	journalctl -u catcam-analyze -f --no-pager

server-logs:
	journalctl -u catcam-server -f --no-pager

svc-stop:
	@SERVICE=catcam; \
	echo "Stopping and disabling $$SERVICE..."; \
	sudo systemctl stop $$SERVICE 2>/dev/null || true; \
	sudo systemctl disable $$SERVICE 2>/dev/null || true; \
	sudo rm -f /etc/systemd/system/$$SERVICE.service; \
	sudo systemctl daemon-reload; \
	echo "Done."

clean-backend-venv:
	rm -rf $(VENV)

logs:
	sudo journalctl -u catcam -f --no-pager
