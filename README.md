# Cat Cam

A home security camera system I built to keep an eye on my cat. Raspberry Pis record when they see
motion and push each clip to a home server, which archives it, finds the cat (or a person) in it
and serves a web UI for live view and playback over Tailscale.

## How it works

- **Camera Pis** (`backend/catcam/`): a FastAPI service drives a picamera2 camera through a
  streaming / monitoring / recording state machine. OpenCV frame differencing triggers recording,
  with ignore zones drawn in the UI. Clips include a few seconds of video and audio from before the
  motion, kept in a circular H.264 buffer and an `arecord` PCM ring.
- **Push to the archive** (`catcam/upload/`): each finished clip is hashed, streamed to the server
  and committed. Uploads pause while someone is watching the live view, and retry with backoff.
  A Pi deletes a local clip only after the server confirms it has it.
- **Home server** (`catcam/archive/`, `catcam/server/`): the server stores clips under a SQLite
  index, runs YOLO11n (ONNX) on each one, picks the best frame as the thumbnail, sends a phone
  notification when the cat shows up, and prunes by age and size. It also relays each Pi's MJPEG
  stream.
- **Web UI** (`frontend/`): React 19, TypeScript, Vite, Tailwind and shadcn/ui. It has a camera
  dashboard, live view, an infinite-scroll recordings feed across cameras, and detection strips.
- **Ops**: systemd units, one-command deploys from the laptop that wait for a recording to finish
  before restarting, and an IP allowlist limited to the tailnet instead of passwords. Design docs
  for each phase are in `docs/superpowers/`.

The Pis serve only an API on :8000. If the server is down, `http://<pi>:8000/stream` still shows a
Pi's live view in a browser. In the rest of this README the server is called by its hostname,
jupiter.

## Deploy

From the laptop, after pushing to `main`:

```bash
make deploy                   # every host in DEPLOY_HOSTS (Makefile)
make deploy HOSTS=officepi    # one host, or HOSTS="officepi venus"
make deploy HOSTS=jupiter     # builds the frontend and ships it to jupiter
```

Each Pi pulls the new code, updates only what changed, waits for any recording in progress to
finish, restarts, and checks that it is healthy. Each host gets a summary line: `restarted,healthy`,
`up-to-date`, `deferred` or `FAILED`.

If a deploy fails partway, the Pi already has the new code, so the next deploy sees nothing to pull
and skips the restart. Run `cd backend && uv sync` and `sudo systemctl restart catcam` on the Pi, and
`make install-apt` too if the change touched `APT_PACKAGES`.

## Adding a camera Pi

1. **Hardware**
   - Use a proper 5.1 V / 3 A USB-C supply. A weak one throttles the CPU and can crash the Pi.
     `vcgencmd get_throttled` should print `throttled=0x0`.
   - Connect the camera ribbon.
   - Plug a USB mic into a black USB 2.0 port. Keep the blue USB 3.0 ports free for a Coral.
2. **OS**
   - Flash Raspberry Pi OS with user `michael`, SSH enabled, and the laptop's SSH key.
   - Join Tailscale, then turn off key expiry for the Pi in the Tailscale admin console.
   - Prefer 5 GHz Wi-Fi (`Terps-5-1`) or Ethernet. Keep `Terps-2` as a lower-priority fallback so
     the Pi can reconnect if 5 GHz drops:
     ```bash
     sudo nmcli con add type wifi ifname wlan0 con-name Terps-2 ssid Terps-2 \
       wifi-sec.key-mgmt wpa-psk wifi-sec.psk '<password>' connection.autoconnect-priority -10
     ```
3. **Install**: run `make setup-pi HOST=<name>` from the laptop. The repo is private, so the first
   run stops and prints the Pi's SSH key. Add it under GitHub → cam-pi → Settings → Deploy keys, and
   run the command again. Setup installs into `~/dev/cam-pi`, sets up time sync, and deploys. It is
   safe to rerun.
4. **Register**
   - Add the Pi to `DEPLOY_HOSTS` in the `Makefile`.
   - On jupiter, add it to the `cameras` list in `/srv/catcam/config.json` (`sudoedit`), then run
     `sudo systemctl restart catcam-server`:
     ```json
     {"id": "<name>", "name": "<Display name>", "url": "http://<name>:8000", "upload_from": "<tailscale ip -4 <name>>"}
     ```
   - On the Pi, add a top-level `upload` block to `~/dev/cam-pi/backend/config.json` and set
     `"inference_enabled": false` in its `settings` (jupiter does detection). Then run
     `sudo systemctl restart catcam`:
     ```json
     "upload": {"enabled": true, "url": "http://jupiter:8100", "camera_id": "<name>"}
     ```
   - Check: `curl http://<name>:8000/status` shows `upload.enabled: true` and no `last_error`.

## jupiter

jupiter keeps every camera's clips in `/srv/catcam`. It runs detection on each clip within a minute
and alerts once a day when a camera stops pushing. Each Pi keeps its own copy too, unless you turn
on `delete_after_upload`. To install, run this with `sudo` from a checkout on jupiter:

```bash
make install-jupiter
sudoedit /srv/catcam/config.json   # the cameras list plus {"archive": {}} is enough to start
make archive-stats                 # clips, bytes and status per camera
```

`make update-jupiter` on jupiter pulls new code without a frontend build.
`make server-logs`, `make archive-logs` and `make analyze-logs` follow the three services.

The design docs are in `docs/superpowers/specs/`:
- `2026-10-27-jupiter-main-store-design.md`: the archive
- `2026-10-29-jupiter-server-design.md`: the UI
- `2026-10-29-jupiter-detection-design.md`: detection
- `2026-10-29-jupiter-push-design.md`: the Pis pushing clips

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

## Development

```bash
make dev-server     # jupiter's UI server on :8000 with a seeded fake archive (no real footage)
make dev-frontend   # Vite on :3000, talking to :8000
make dev            # on a Pi: the camera API with reload
make test           # backend tests
make lint           # ESLint and Prettier check
```

`make export-config` backs up a node's `settings` to `backend/catcam-config.json`. It doesn't copy
the `upload` block, so re-add that by hand when restoring a Pi.
