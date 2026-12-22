#!/bin/bash
# Bootstrap a camera Pi from this laptop, then deploy to it. Safe to rerun:
# every step checks before it changes anything, and data is never touched.
#
# Usage: scripts/setup-pi.sh host   (normally via `make setup-pi HOST=host`)
set -euo pipefail

HOST="${1:?usage: scripts/setup-pi.sh host}"
DEPLOY_USER="${DEPLOY_USER:-michael}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

REPO_URL="$(git remote get-url origin)"
APT_PACKAGES="$(sed -n 's/^APT_PACKAGES := //p' Makefile)"

echo "==> Setting up $HOST"
# Quoted heredoc: everything below runs on the Pi, with the two values passed
# as arguments rather than interpolated into the script.
ssh -o BatchMode=yes "$DEPLOY_USER@$HOST" bash -s -- "$REPO_URL" "$APT_PACKAGES" <<'REMOTE'
set -euo pipefail
REPO_URL="$1"
APT_PACKAGES="$2"
APP_DIR="$HOME/dev/cam-pi"
export PATH="$HOME/.local/bin:$PATH"

echo "==> apt packages"
sudo apt-get update -qq
# shellcheck disable=SC2086  # word splitting is the point
sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq git make curl $APT_PACKAGES

# A Pi has no RTC, so after a reboot its clock is wherever fake-hwclock left
# it. Its DNS is Tailscale's, which a stale clock breaks (TLS to the control
# server fails), and then NTP cannot resolve a hostname to fix the clock.
# Servers given by IP need no DNS, which breaks that loop.
echo "==> Time sync by IP"
TIMESYNC_CONF=/etc/systemd/timesyncd.conf.d/catcam.conf
TIMESYNC_WANT=$'[Time]\nNTP=162.159.200.1 162.159.200.123\nFallbackNTP=time.cloudflare.com pool.ntp.org'
if [[ "$(cat "$TIMESYNC_CONF" 2>/dev/null)" != "$TIMESYNC_WANT" ]]; then
  sudo mkdir -p "$(dirname "$TIMESYNC_CONF")"
  printf '%s\n' "$TIMESYNC_WANT" | sudo tee "$TIMESYNC_CONF" >/dev/null
  sudo systemctl restart systemd-timesyncd
fi

if ! command -v uv >/dev/null; then
  echo "==> Installing uv"
  curl -LsSf https://astral.sh/uv/install.sh | sh
fi

# The repo is public, but it is cloned over SSH (the laptop's origin URL), and
# GitHub requires a key for SSH, so this Pi needs its own deploy key.
if [[ ! -d "$APP_DIR/.git" ]]; then
  if ! ssh -o BatchMode=yes -o StrictHostKeyChecking=accept-new -T git@github.com 2>&1 |
    grep -q "successfully authenticated"; then
    [[ -f "$HOME/.ssh/id_ed25519.pub" ]] || ssh-keygen -q -t ed25519 -N "" -f "$HOME/.ssh/id_ed25519"
    echo >&2
    echo "This Pi cannot reach GitHub. Add this key as a deploy key on the repo" >&2
    echo "(GitHub > cam-pi > Settings > Deploy keys), then rerun setup:" >&2
    echo >&2
    cat "$HOME/.ssh/id_ed25519.pub" >&2
    exit 1
  fi
  echo "==> Cloning into $APP_DIR"
  mkdir -p "$(dirname "$APP_DIR")"
  git clone "$REPO_URL" "$APP_DIR"
fi

cd "$APP_DIR"
if [[ -d backend/.venv ]]; then
  echo "==> Syncing backend packages"
  make install-backend
else
  echo "==> Creating backend environment"
  make install-backend-pi
fi

echo "==> Detection model"
make download-models

echo "==> Installing service"
./scripts/install-service.sh
REMOTE

"$ROOT/scripts/deploy.sh" "$HOST"

echo
echo "$HOST is set up. If it is new, add it to jupiter's /srv/catcam/config.json 'cameras' block (with upload_from)"
echo "and give it an 'upload' block in its own backend/config.json."
