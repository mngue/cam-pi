#!/bin/bash
# Install the recordings archive on jupiter: a production checkout under a
# dedicated system user, a uv-managed Python, the UI server (which also takes
# the Pis' pushed clips), `catcam.archive maintain` every 30 minutes and
# `catcam.archive analyze` every minute.
#
# Run with sudo from the dev checkout:  sudo scripts/install-jupiter.sh
# Idempotent: re-run after changing it. Never touches /srv/catcam contents.
#
# Specs: docs/superpowers/specs/2026-10-27-jupiter-main-store-design.md
# ("Running on jupiter") and 2026-10-29-jupiter-push-design.md (phase 4).
set -euo pipefail

[[ $EUID -eq 0 ]] || { echo "Run with sudo." >&2; exit 1; }

SERVICE_USER=catcam
SERVICE_HOME=/var/lib/catcam
DATA_DIR=/srv/catcam
CHECKOUT=/opt/catcam
PYTHON_VERSION=3.13
REPO="${CATCAM_REPO:-git@github.com:mngue/cam-pi.git}"
BRANCH="${CATCAM_BRANCH:-main}"
UV=/usr/local/bin/uv

log() { printf '\n==> %s\n' "$*"; }

as_catcam() {
    # A clean environment: the service user's own HOME, PATH and uv config,
    # never the invoking user's. Runs from $SERVICE_HOME, because sudo keeps
    # the caller's working directory (the dev checkout under /home, which
    # catcam cannot read) and uv searches it for config before anything else.
    (cd "$SERVICE_HOME" && sudo -H -u "$SERVICE_USER" env PATH="/usr/local/bin:/usr/bin:/bin" HOME="$SERVICE_HOME" "$@")
}

# -- user and directories ---------------------------------------------------

if id "$SERVICE_USER" &>/dev/null; then
    log "User $SERVICE_USER exists"
else
    log "Creating system user $SERVICE_USER"
    useradd --system --home-dir "$SERVICE_HOME" --create-home --shell /usr/sbin/nologin "$SERVICE_USER"
fi
install -d -o "$SERVICE_USER" -g "$SERVICE_USER" -m 750 "$SERVICE_HOME"

if [[ -d $DATA_DIR ]]; then
    log "Data dir $DATA_DIR exists (left as is)"
else
    log "Creating $DATA_DIR"
    install -d -o "$SERVICE_USER" -g "$SERVICE_USER" -m 750 "$DATA_DIR"
fi

install -d -o "$SERVICE_USER" -g "$SERVICE_USER" -m 755 "$CHECKOUT"

# -- uv, restricted to its own Pythons ----------------------------------------

if [[ ! -x $UV ]]; then
    log "Installing uv to /usr/local/bin"
    # The installer puts uv under the invoking user's ~/.local/bin; move it.
    tmp=$(mktemp -d)
    curl -LsSf https://astral.sh/uv/install.sh | env UV_INSTALL_DIR="$tmp" sh >/dev/null
    install -m 755 "$tmp/uv" "$UV"
    rm -rf "$tmp"
fi
log "uv $($UV --version | cut -d' ' -f2) at $UV"

install -d -o "$SERVICE_USER" -g "$SERVICE_USER" -m 700 "$SERVICE_HOME/.config/uv"
# Ubuntu's /usr/bin/python3 is 3.10 and must never be used; neither may any
# interpreter in /home, which ProtectHome= hides from the service anyway.
cat > "$SERVICE_HOME/.config/uv/uv.toml" <<'EOF'
# Written by scripts/install-jupiter.sh. Only uv-managed interpreters.
python-preference = "only-managed"
EOF
chown "$SERVICE_USER:$SERVICE_USER" "$SERVICE_HOME/.config/uv/uv.toml"

# -- the checkout ----------------------------------------------------------------

if [[ -d $CHECKOUT/.git ]]; then
    log "Checkout at $CHECKOUT exists; pulling $BRANCH"
    as_catcam git -C "$CHECKOUT" fetch -q origin
    as_catcam git -C "$CHECKOUT" checkout -q "$BRANCH"
    as_catcam git -C "$CHECKOUT" pull -q --ff-only
else
    log "Cloning $REPO into $CHECKOUT"
    install -d -o "$SERVICE_USER" -g "$SERVICE_USER" -m 700 "$SERVICE_HOME/.ssh"
    if [[ ! -f $SERVICE_HOME/.ssh/id_ed25519 ]]; then
        as_catcam ssh-keygen -q -t ed25519 -N "" -C "catcam@jupiter" -f "$SERVICE_HOME/.ssh/id_ed25519"
    fi
    if ! as_catcam git clone -q --branch "$BRANCH" \
            -c core.sshCommand="ssh -o StrictHostKeyChecking=accept-new" "$REPO" "$CHECKOUT"; then
        cat >&2 <<EOF

The clone failed. The repo is cloned over SSH, which needs a key even though
it is public, so $SERVICE_USER needs a read-only deploy key (or set
CATCAM_REPO=https://github.com/mngue/cam-pi.git to clone without one). Add this public key at
https://github.com/mngue/cam-pi/settings/keys and re-run:

$(cat "$SERVICE_HOME/.ssh/id_ed25519.pub")

EOF
        exit 1
    fi
fi
as_catcam git -C "$CHECKOUT" config core.sshCommand "ssh -o StrictHostKeyChecking=accept-new"

# -- Python and dependencies ----------------------------------------------------

log "Installing uv-managed Python $PYTHON_VERSION for $SERVICE_USER"
as_catcam "$UV" python install "$PYTHON_VERSION"
log "Syncing dependencies (numpy builds from source the first time; a few minutes)"
as_catcam env UV_CACHE_DIR="$SERVICE_HOME/.cache/uv" "$UV" sync --python "$PYTHON_VERSION" \
    --project "$CHECKOUT/backend" --no-dev

# Phase 3: detection on jupiter needs the YOLO model (~10 MB, public). The
# archive unit's ProtectSystem=strict leaves the checkout readable, which
# is all the analyzer needs. Skipped when already present.
if [[ ! -f "$CHECKOUT/backend/models/yolo11n.onnx" ]]; then
    log "Downloading the detection model"
    as_catcam env PATH="/usr/local/bin:/usr/bin:/bin" bash "$CHECKOUT/scripts/download_models.sh"
fi

# -- systemd ---------------------------------------------------------------------------

log "Writing catcam-archive and catcam-analyze services and timers"
# ProtectSystem=strict makes everything but ReadWritePaths read-only, which is
# why the checkout gets no .pyc files (PYTHONDONTWRITEBYTECODE) and the
# venv was built above rather than at run time.
cat > /etc/systemd/system/catcam-archive.service <<EOF
[Unit]
Description=Cat Cam recordings archive: reconcile, check the cameras, prune
After=network-online.target
Wants=network-online.target

[Service]
Type=oneshot
User=$SERVICE_USER
Group=$SERVICE_USER
WorkingDirectory=$CHECKOUT/backend
Environment=CATCAM_DATA_DIR=$DATA_DIR
Environment=PYTHONDONTWRITEBYTECODE=1
Environment=PYTHONUNBUFFERED=1
# NTFY_TOPIC=... so a broken config.json can still alert. Optional.
EnvironmentFile=-$DATA_DIR/archive.env
ExecStart=$CHECKOUT/backend/.venv/bin/python -m catcam.archive maintain
TimeoutStartSec=30min
Nice=10
CPUWeight=50
IOSchedulingClass=idle
MemoryMax=2G

ProtectSystem=strict
ProtectHome=yes
ReadWritePaths=$DATA_DIR
PrivateTmp=yes
NoNewPrivileges=yes
ProtectKernelTunables=yes
ProtectControlGroups=yes
RestrictSUIDSGID=yes
EOF

# Phase 4: detection on pushed clips, a bounded batch a minute. Same user,
# hardening and priority as maintain; they share archive.lock.
cat > /etc/systemd/system/catcam-analyze.service <<EOF
[Unit]
Description=Cat Cam archive: detect cats and people in newly pushed clips

[Service]
Type=oneshot
User=$SERVICE_USER
Group=$SERVICE_USER
WorkingDirectory=$CHECKOUT/backend
Environment=CATCAM_DATA_DIR=$DATA_DIR
Environment=PYTHONDONTWRITEBYTECODE=1
Environment=PYTHONUNBUFFERED=1
EnvironmentFile=-$DATA_DIR/archive.env
ExecStart=$CHECKOUT/backend/.venv/bin/python -m catcam.archive analyze
TimeoutStartSec=30min
Nice=10
CPUWeight=50
IOSchedulingClass=idle
MemoryMax=2G

ProtectSystem=strict
ProtectHome=yes
ReadWritePaths=$DATA_DIR
PrivateTmp=yes
NoNewPrivileges=yes
ProtectKernelTunables=yes
ProtectControlGroups=yes
RestrictSUIDSGID=yes
EOF

# Phase 2: the UI, served from the archive, with the camera routes relayed.
# Same user and hardening as the archive job; long-running, so it restarts
# on failure. Port 8100 because `make dev` owns 8000; the firewall keeps it
# tailnet-only. A restart mid-stream drops the viewer's <img>, which the
# browser reconnects.
cat > /etc/systemd/system/catcam-server.service <<EOF
[Unit]
Description=Cat Cam UI on jupiter, served from the recordings archive
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=$SERVICE_USER
Group=$SERVICE_USER
WorkingDirectory=$CHECKOUT/backend
Environment=CATCAM_DATA_DIR=$DATA_DIR
Environment=PYTHONDONTWRITEBYTECODE=1
Environment=PYTHONUNBUFFERED=1
EnvironmentFile=-$DATA_DIR/archive.env
ExecStart=$CHECKOUT/backend/.venv/bin/uvicorn catcam.server.app:app --host 0.0.0.0 --port 8100
Restart=on-failure
RestartSec=5
MemoryMax=2G

ProtectSystem=strict
ProtectHome=yes
ReadWritePaths=$DATA_DIR
PrivateTmp=yes
NoNewPrivileges=yes
ProtectKernelTunables=yes
ProtectControlGroups=yes
RestrictSUIDSGID=yes

[Install]
WantedBy=multi-user.target
EOF

cat > /etc/systemd/system/catcam-archive.timer <<'EOF'
[Unit]
Description=Run Cat Cam archive maintenance every 30 minutes

[Timer]
OnBootSec=5min
OnUnitActiveSec=30min
RandomizedDelaySec=30s

[Install]
WantedBy=timers.target
EOF

cat > /etc/systemd/system/catcam-analyze.timer <<'EOF'
[Unit]
Description=Analyze newly pushed Cat Cam clips every minute

[Timer]
OnBootSec=2min
OnUnitActiveSec=1min

[Install]
WantedBy=timers.target
EOF

systemctl daemon-reload
sync
systemctl enable --now catcam-archive.timer
systemctl enable --now catcam-analyze.timer
# The server needs frontend/dist in the checkout, which `make deploy
# HOSTS=jupiter` ships from the laptop; until then it serves the API only.
systemctl enable --now catcam-server.service
systemctl restart catcam-server.service

cat <<EOF

Done. The timer is enabled; each run exits 2 until $DATA_DIR/config.json
has "cameras" and an "archive" block (see the spec's Configuration section):

  sudoedit $DATA_DIR/config.json

Useful commands (from the dev checkout):
  make archive-stats
  make archive-maintain
  make archive-logs
  make analyze-logs

By hand, python must run from $CHECKOUT/backend (the catcam package lives
there and is not installed into the venv):
  cd $CHECKOUT/backend && sudo -u $SERVICE_USER CATCAM_DATA_DIR=$DATA_DIR .venv/bin/python -m catcam.archive stats
EOF
