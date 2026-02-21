VENV := backend/.venv
PIP  := $(VENV)/bin/pip

.PHONY: help install install-backend install-frontend run run-no-build service uninstall logs

help:
	@echo "  make install          Create venv and install all dependencies"
	@echo "  make install-backend  Create venv and install Python packages"
	@echo "  make install-frontend Install npm packages"
	@echo "  make run              Build frontend and start server"
	@echo "  make run-no-build     Start server without rebuilding frontend"
	@echo "  make service          Install and start systemd service"
	@echo "  make uninstall        Remove systemd service"
	@echo "  make logs             Tail service logs"

install: install-backend install-frontend

install-backend: $(VENV)
	$(PIP) install -r backend/requirements.txt

$(VENV):
	python -m venv $(VENV) --system-site-packages

install-frontend:
	cd frontend && npm install

run:
	./scripts/run.sh

run-no-build:
	SKIP_BUILD=1 ./scripts/run.sh

service:
	./scripts/install-service.sh

uninstall:
	@SERVICE=catcam; \
	echo "Stopping and disabling $$SERVICE..."; \
	sudo systemctl stop $$SERVICE 2>/dev/null || true; \
	sudo systemctl disable $$SERVICE 2>/dev/null || true; \
	sudo rm -f /etc/systemd/system/$$SERVICE.service; \
	sudo systemctl daemon-reload; \
	echo "Done."

logs:
	sudo journalctl -u catcam -f --no-pager
