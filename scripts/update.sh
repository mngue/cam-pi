#!/bin/bash
# Apply an already-pulled update on this Pi. Run through `make update`, which
# pulls first so this is always the new copy of the script, never the file git
# is replacing underneath a running shell.
#
# Usage: scripts/update.sh <rev-before-pull>
#
# Does only the work the pulled changes need, waits for any recording in
# progress to finish, restarts the service, and checks it comes back. The last
# line is always "RESULT ..." for scripts/deploy.sh to collect.
set -euo pipefail

OLD_REV="${1:?usage: scripts/update.sh <rev-before-pull>}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
# deploy.sh runs this over non-interactive SSH, which skips .bashrc, so the
# uv installer's location is not on PATH.
export PATH="$HOME/.local/bin:$PATH"

STATUS_URL="http://127.0.0.1:8000/status"
IDLE_TIMEOUT=300
HEALTH_TIMEOUT=150

NEW_REV="$(git rev-parse HEAD)"
REVS="${OLD_REV:0:7}->${NEW_REV:0:7}"
[[ "$OLD_REV" == "$NEW_REV" ]] && REVS="${NEW_REV:0:7}"
steps=()

result() {
  local what="${steps[*]:-}"
  echo "RESULT $REVS ${what:+$what }$1"
}

changed() {
  [[ "$OLD_REV" != "$NEW_REV" ]] && ! git diff --quiet "$OLD_REV" "$NEW_REV" -- "$@"
}

if [[ "$OLD_REV" != "$NEW_REV" ]] &&
  git diff "$OLD_REV" "$NEW_REV" -- Makefile | grep -q '^[-+]APT_PACKAGES'; then
  echo "==> apt packages changed, installing"
  make install-apt
  steps+=("apt")
fi

if [[ "$OLD_REV" != "$NEW_REV" ]]; then
  echo "==> Syncing backend packages"
  make install-backend
  changed backend/pyproject.toml backend/uv.lock && steps+=("deps")
fi

if changed scripts/install-service.sh; then
  echo "==> Service definition changed, reinstalling"
  ./scripts/install-service.sh
  steps+=("service")
fi

# scripts/deploy.sh ships the laptop's build here. Identical to what is being
# served means there is nothing to swap, so drop it rather than restart.
if [[ -d frontend/dist.new ]]; then
  if [[ -d frontend/dist ]] && diff -rq frontend/dist frontend/dist.new >/dev/null; then
    rm -rf frontend/dist.new
  else
    steps+=("frontend")
  fi
fi

if [[ "$OLD_REV" == "$NEW_REV" && ! -d frontend/dist.new ]] &&
  systemctl is-active --quiet catcam; then
  result "up-to-date"
  exit 0
fi

# Paths the running service never reads. Frontend source is here because its
# build arrives separately as dist.new. Anything not listed restarts, so a new
# runtime file errs towards a needless restart, never a stale service.
restart_free() {
  case "$1" in
    *.md | docs/* | .github/* | .claude/* | .gitignore | backend/tests/* | backend/scripts/* | frontend/*) return 0 ;;
    scripts/deploy.sh | scripts/setup-pi.sh | scripts/update.sh | scripts/export_edgetpu_model.sh) return 0 ;;
    scripts/download_models.sh) return 0 ;;
    *) return 1 ;;
  esac
}

if [[ "$OLD_REV" != "$NEW_REV" && ! -d frontend/dist.new ]] &&
  systemctl is-active --quiet catcam; then
  needs_restart=0
  while IFS= read -r path; do
    restart_free "$path" || { needs_restart=1; break; }
  done < <(git diff --name-only "$OLD_REV" "$NEW_REV")
  if ((needs_restart == 0)); then
    result "no-restart-needed"
    exit 0
  fi
fi

mode() {
  curl -s -m 5 "$STATUS_URL" |
    python3 -c 'import json, sys; print(json.load(sys.stdin)["mode"])' 2>/dev/null || true
}

# Restarting mid-recording kills FFmpeg before it finishes the clip.
waited=0
while [[ "$(mode)" == "recording" ]]; do
  if ((waited >= IDLE_TIMEOUT)); then
    echo "Still recording after ${IDLE_TIMEOUT}s; not restarting." >&2
    result "deferred"
    exit 1
  fi
  ((waited == 0)) && echo "==> Recording in progress, waiting for it to finish"
  sleep 5
  waited=$((waited + 5))
done

if [[ -d frontend/dist.new ]]; then
  echo "==> Swapping in new frontend build"
  rm -rf frontend/dist.old
  [[ -d frontend/dist ]] && mv frontend/dist frontend/dist.old
  mv frontend/dist.new frontend/dist
  rm -rf frontend/dist.old
fi

echo "==> Restarting catcam"
sudo systemctl restart catcam
# The Pis have lost freshly written files to power cuts before.
sync

waited=0
until [[ "$(curl -s -o /dev/null -m 5 -w '%{http_code}' "$STATUS_URL")" == "200" ]]; do
  if ((waited >= HEALTH_TIMEOUT)); then
    echo "catcam did not answer ${STATUS_URL} within ${HEALTH_TIMEOUT}s:" >&2
    sudo journalctl -u catcam -n 20 --no-pager >&2 || true
    result "restarted,unhealthy"
    exit 1
  fi
  sleep 3
  waited=$((waited + 3))
done

result "restarted,healthy"
