#!/bin/bash
# Deploy origin/main to camera Pis: build the frontend once here, ship the same
# dist to every host, then run `make update` on each in turn.
#
# Usage: scripts/deploy.sh host [host...]   (normally via `make deploy`)
set -uo pipefail

DEPLOY_USER="${DEPLOY_USER:-michael}"
REMOTE_DIR="dev/cam-pi"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT" || exit 1

if (($# == 0)); then
  echo "usage: scripts/deploy.sh host [host...]" >&2
  exit 2
fi

# The Pis pull origin/main, so ship a build of exactly that commit.
git fetch --quiet origin main || { echo "git fetch failed" >&2; exit 1; }
if [[ -n "$(git status --porcelain)" ]]; then
  echo "Working tree has uncommitted changes; commit and push first." >&2
  exit 1
fi
if [[ "$(git rev-parse HEAD)" != "$(git rev-parse origin/main)" ]]; then
  echo "HEAD is not origin/main. Push, or check out main and pull, before deploying." >&2
  exit 1
fi

echo "==> Building frontend at $(git rev-parse --short HEAD)"
(cd frontend && pnpm install --frozen-lockfile && pnpm run build) || {
  echo "Frontend build failed" >&2
  exit 1
}

results=()
failed=0
for host in "$@"; do
  echo
  echo "==> $host"
  target="$DEPLOY_USER@$host"
  # jupiter runs from a production checkout owned by the catcam user, not
  # from ~/dev/cam-pi, and restarts catcam-server, not catcam. The build is
  # staged in the deploy user's home (the only place rsync can write) and
  # `make update-jupiter` moves it into the checkout as catcam.
  if [[ "$host" == jupiter* ]]; then
    if ! rsync -a --delete frontend/dist/ "$target:dist-staging/"; then
      results+=("$host|FAILED copying frontend")
      failed=1
      continue
    fi
    out="$(mktemp)"
    # The recipe runs from the production checkout, not ~/dev/cam-pi: the
    # dev checkout may sit on any branch with any state, and its Makefile
    # may not be main's. /opt/catcam is pulled to main first by the recipe.
    ssh -o BatchMode=yes "$target" \
      "make -C /opt/catcam update-jupiter DIST_STAGING=\$HOME/dist-staging" 2>&1 |
      while IFS= read -r l; do printf '[%s] %s\n' "$host" "$l"; done | tee "$out"
    status=${PIPESTATUS[0]}
    rm -f "$out"
    if ((status != 0)); then
      failed=1
      results+=("$host|FAILED (exit $status, see output above)")
    else
      results+=("$host|updated")
    fi
    continue
  fi
  if ! rsync -a --delete frontend/dist/ "$target:$REMOTE_DIR/frontend/dist.new/"; then
    results+=("$host|FAILED copying frontend")
    failed=1
    continue
  fi
  out="$(mktemp)"
  # Same steps as `make update`, spelled out so a Pi whose checkout predates
  # that target still updates: the pull brings in update.sh.
  ssh -o BatchMode=yes "$target" \
    "cd $REMOTE_DIR && old=\$(git rev-parse HEAD) && git pull --ff-only && ./scripts/update.sh \$old" 2>&1 |
    while IFS= read -r l; do printf '[%s] %s\n' "$host" "$l"; done | tee "$out"
  status=${PIPESTATUS[0]}
  line="$(grep -o 'RESULT .*' "$out" | tail -1 | sed 's/^RESULT //')"
  rm -f "$out"
  if ((status != 0)); then
    failed=1
    results+=("$host|FAILED ${line:-(exit $status, see output above)}")
  else
    results+=("$host|$line")
  fi
done

echo
echo "==> Summary"
for r in "${results[@]}"; do
  printf '  %-10s %s\n' "${r%%|*}" "${r#*|}"
done
exit "$failed"
