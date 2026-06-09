UV ?= uv
PNPM ?= pnpm
PYTHON ?= /usr/bin/python3
BACKEND_DIR := backend
VENV := $(BACKEND_DIR)/.venv
UV_CACHE_DIR ?= $(BACKEND_DIR)/.uv-cache
APT_PACKAGES := python3-picamera2 python3-libcamera

.PHONY: help install install-backend install-backend-pi install-apt install-frontend download-models run run-no-build run-camera dev-backend dev-frontend test test-backend svc-start svc-start-camera svc-stop svc-restart logs clean-backend-venv

help:
	@echo "  make install             Create backend uv venv and install all dependencies"
	@echo "  make install-backend     Sync backend Python packages with uv"
	@echo "  make install-backend-pi  Install Pi apt packages, then create uv venv with system site packages"
	@echo "  make install-apt         Install Raspberry Pi apt packages for picamera2/libcamera"
	@echo "  make install-frontend    Install frontend packages with pnpm"
	@echo "  make download-models     Download model files for subject detection"
	@echo "  make test                Run backend tests"
	@echo "  make run                 Start backend and frontend dev servers"
	@echo "  make run-no-build        Start hub server without rebuilding frontend"
	@echo "  make run-camera          Start camera-only server (no frontend)"
	@echo "  make svc-start           Install deps and start systemd service"
	@echo "  make svc-start-camera    Install deps and start camera-only systemd service"
	@echo "  make svc-stop            Stop and remove systemd service"
	@echo "  make svc-restart         Stop and reinstall systemd service"
	@echo "  make dev-backend         Start backend server in development mode"
	@echo "  make dev-frontend        Start frontend server in development mode"
	@echo "  make clean-backend-venv  Remove backend uv venv"
	@echo "  make logs                Tail service logs"

install: install-backend install-frontend

install-backend:
	cd $(BACKEND_DIR) && UV_CACHE_DIR=.uv-cache $(UV) sync --dev

install-backend-pi: install-apt
	cd $(BACKEND_DIR) && UV_CACHE_DIR=.uv-cache $(UV) venv --python $(PYTHON) --system-site-packages
	cd $(BACKEND_DIR) && UV_CACHE_DIR=.uv-cache $(UV) sync --dev
	cd $(BACKEND_DIR) && UV_CACHE_DIR=.uv-cache $(UV) run python -c "from picamera2 import Picamera2; print(Picamera2.global_camera_info())"

install-apt:
	sudo apt update
	sudo apt install -y $(APT_PACKAGES)

install-frontend:
	cd frontend && $(PNPM) install --frozen-lockfile

download-models:
	bash scripts/download_models.sh

test: test-backend

test-backend:
	cd $(BACKEND_DIR) && UV_CACHE_DIR=.uv-cache $(UV) run pytest -v

run:
	@trap 'kill 0' EXIT; \
	cd backend && UV_CACHE_DIR=.uv-cache $(UV) run uvicorn main:app --host 0.0.0.0 --port 8000 --reload & \
	cd frontend && $(PNPM) run dev & \
	wait

run-no-build:
	SKIP_BUILD=1 ./scripts/run.sh

run-camera:
	./scripts/run-camera.sh

dev-backend:
	cd $(BACKEND_DIR) && UV_CACHE_DIR=.uv-cache $(UV) run uvicorn main:app --host 0.0.0.0 --port 8000 --reload

dev-frontend:
	cd frontend && $(PNPM) run dev

svc-start: install-backend-pi install-frontend
	./scripts/install-service.sh

svc-start-camera: install-backend-pi
	CAMERA_ONLY=1 ./scripts/install-service.sh

svc-restart: svc-stop svc-start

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
