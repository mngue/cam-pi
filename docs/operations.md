# Operations

## Deploy notes

Each Pi gets a summary line from `make deploy`: `restarted,healthy`, `up-to-date`, `deferred` or
`FAILED`. A Pi defers its restart while a recording is in progress.

If a deploy fails partway, the Pi already has the new code, so the next deploy sees nothing to pull
and skips the restart. Run `cd backend && uv sync` and `sudo systemctl restart catcam` on the Pi, and
`make install-apt` too if the change touched `APT_PACKAGES`.

## jupiter

```bash
make install-jupiter               # once, with sudo, from a checkout on jupiter
sudoedit /srv/catcam/config.json   # the cameras list plus {"archive": {}} is enough to start
make update-jupiter                # pull new code, no frontend build
make archive-stats                 # clips, bytes and status per camera
make server-logs                   # also archive-logs, analyze-logs
```

Each Pi keeps its own copy of every clip until `delete_after_upload` is turned on in its `upload`
block.

## Backups

`make export-config` backs up a node's `settings` to `backend/catcam-config.json`. It doesn't copy
the `upload` block, so re-add that by hand when restoring a Pi.

## Troubleshooting

**A Pi shows offline in Tailscale.** Check its clock first. A Pi has no hardware clock, so after a
reboot it can come back weeks behind. With a stale clock, Tailscale can't log in, and the Pi's DNS
(which goes through Tailscale) can't resolve NTP servers to fix the clock. `setup-pi` breaks this
loop by syncing time from servers given by IP, in `/etc/systemd/timesyncd.conf.d/catcam.conf`. If
a Pi is stuck anyway, find it on the LAN (`ip neigh` on jupiter) and run this from the laptop:

```bash
ssh -t michael@<lan ip> "sudo date -s @$(date +%s) && sudo tailscale up"
```

**A Pi isn't archiving.** `curl http://<name>:8000/status` and look at `upload`. No `upload` block
means the Pi is on old code or has no upload config. `last_error: forbidden` means its tailnet address doesn't
match `upload_from` on jupiter. Fix that entry and restart `catcam-server`, then restart the Pi's
`catcam`, because a refused Pi stops trying.

**`git pull` on a Pi refuses because of local changes.** Run `git stash` to keep them, or
`git reset --hard origin/main` to drop them. Both leave `backend/config.json` and the recordings
alone, because git ignores them.
