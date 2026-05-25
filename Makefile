VENV := backend/.venv
PIP  := $(VENV)/bin/pip

.PHONY: help install install-backend install-frontend download-models run run-no-build run-camera dev-backend dev-frontend svc-start svc-start-camera svc-stop svc-restart logs

help:
	@echo "  make install            Create venv and install all dependencies"
	@echo "  make install-backend    Create venv and install Python packages"
	@echo "  make install-frontend   Install npm packages"
	@echo "  make download-models    Download MobileNet-SSD model files for subject detection"
	@echo "  make run                Build frontend and start hub server"
	@echo "  make run-no-build       Start hub server without rebuilding frontend"
	@echo "  make run-camera         Start camera-only server (no frontend)"
	@echo "  make svc-start          Install deps and start systemd service"
	@echo "  make svc-start-camera   Install deps and start camera-only systemd service"
	@echo "  make svc-stop           Stop and remove systemd service"
	@echo "  make svc-restart        Stop and reinstall systemd service"
	@echo "  make dev-backend        Start backend server in development mode"
	@echo "  make dev-frontend       Start frontend server in development mode"
	@echo "  make logs               Tail service logs"

install: install-backend install-frontend

install-backend:
	python -m venv $(VENV) --system-site-packages
	$(PIP) install -r backend/requirements.txt

install-frontend:
	cd frontend && npm install

download-models:
	bash scripts/download_models.sh

run:
	@trap 'kill 0' EXIT; \
	cd frontend && npm run build -- --watch & \
	cd backend && ../.venv/bin/uvicorn main:app --host 0.0.0.0 --port 8000 --reload & \
	wait

run-no-build:
	SKIP_BUILD=1 ./scripts/run.sh

run-camera:
	./scripts/run-camera.sh

dev-backend:
	cd backend && .venv/bin/uvicorn main:app --host 0.0.0.0 --port 8000 --reload

dev-frontend:
	cd frontend && npm run dev

svc-start: install
	./scripts/install-service.sh

svc-start-camera: install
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

logs:
	sudo journalctl -u catcam -f --no-pager
