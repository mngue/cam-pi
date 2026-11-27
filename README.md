# Cat Cam

Raspberry Pi security camera with motion-triggered recording. Each Pi records and pushes its clips
to jupiter, the home server, which keeps the archive, runs detection and serves the web UI with the
live MJPEG stream relayed from each Pi.

## Run

```bash
make install-backend-pi
make run
```

## Deploy

From the laptop, after pushing to `main`:

```bash
make deploy                   # every Pi in DEPLOY_HOSTS (Makefile)
make deploy HOSTS=officepi    # just one, or HOSTS="officepi venus"
```

The frontend is built once on the laptop for jupiter. Each Pi pulls code only, updates what
changed, waits for any recording in progress to finish, restarts, and checks it is healthy. Each Pi
gets a summary line (`restarted,healthy`, `up-to-date`, `deferred`, or `FAILED`).

If a deploy fails partway on a Pi, its code is already pulled and the next deploy only looks at
changes since then. The backend always resyncs, but if the failed deploy changed `APT_PACKAGES`, run
`make install-apt` on that Pi.

## Adding a new camera Pi

1. **Hardware**
   - Use a proper 5.1 V / 3 A USB-C supply. A weak one throttles the CPU to 600 MHz and can crash the
     Pi. Check with `vcgencmd get_throttled`; it should print `throttled=0x0`.
   - Connect the camera ribbon.
   - Plug a USB mic into one of the black USB 2.0 ports. Keep the blue USB 3.0 ports free for a Coral.
2. **OS**
   - Flash Raspberry Pi OS with user `michael`, SSH enabled, and the laptop's SSH key.
   - Join Tailscale.
   - Prefer 5 GHz Wi-Fi (`Terps-5-1`) or Ethernet, and keep `Terps-2` as a lower-priority fallback so
     the Pi can still reconnect if 5 GHz drops:
     ```bash
     sudo nmcli con add type wifi ifname wlan0 con-name Terps-2 ssid Terps-2 \
       wifi-sec.key-mgmt wpa-psk wifi-sec.psk '<password>' connection.autoconnect-priority -10
     ```
   - Confirm `ssh michael@<name>` works from the laptop.
3. **Install**: run `make setup-pi HOST=<name>` from the laptop. The repo is private, so the first
   run stops and prints the Pi's SSH key. Add it under GitHub → cam-pi → Settings → Deploy keys, then
   run the same command again. It installs everything into `~/dev/cam-pi` and deploys. It is safe to
   rerun.
4. **Register**
   - Add the Pi to `DEPLOY_HOSTS` in the `Makefile`.
   - Add it to jupiter's `/srv/catcam/config.json` `cameras` list (`sudoedit`), with its tailnet
     name as `url` (`http://<name>:8000`) and its tailnet address (`tailscale ip -4 <name>`) as
     `upload_from`, then `sudo systemctl restart catcam-server`.
   - Add an `upload` block to the Pi's `backend/config.json` over SSH:
     `{"enabled": true, "url": "http://jupiter:8100", "camera_id": "<name>"}`, and restart its
     service. Its clips start arriving on jupiter within a minute.

## The archive on jupiter

jupiter (the home server) keeps every camera's clips, plus anything saved, in `/srv/catcam`. Each Pi
pushes a clip the moment it is finished, jupiter runs detection on it within a minute, and the Pi
keeps its own copy until you turn `delete_after_upload` on. Install once with `sudo` from a checkout
on jupiter, then put the camera list and an `archive` block in `/srv/catcam/config.json`:

```bash
make install-jupiter
sudoedit /srv/catcam/config.json      # cameras + {"archive": {}} is enough to start
make archive-stats
```

jupiter also serves the Cat Cam UI at `http://jupiter:8100` (tailnet only), with every camera's
recordings from the archive, live streams relayed from the Pis, and an "All cameras" feed. Ship the
frontend to it from the laptop with `make deploy HOSTS=jupiter`; code-only updates are
`make update-jupiter` on jupiter. The design, config keys and rollout steps are in
`docs/superpowers/specs/2026-10-27-jupiter-main-store-design.md` (the archive) and
`docs/superpowers/specs/2026-10-29-jupiter-server-design.md` (the UI) and
`docs/superpowers/specs/2026-10-29-jupiter-detection-design.md` (detection on jupiter, so the Pis
can turn `inference_enabled` off) and `docs/superpowers/specs/2026-10-29-jupiter-push-design.md`
(the Pis push, the pull is gone, and the Pis serve no UI).

The Pis themselves serve only an API on :8000; `http://<pi>:8000/` is a one-line page pointing at
jupiter. If jupiter is ever down, `http://<pi>:8000/stream` still shows the live MJPEG in a browser.

## Development

```bash
make dev-server   # jupiter's UI server on :8000 against a seeded fake archive (no footage)
make dev-frontend # Vite on :3000, talking to :8000
make dev          # on a Pi: the camera node API with reload
```

Back up the current node settings and optional camera registry:

```bash
make export-config
```

This writes `backend/catcam-config.json`. Pass `--output` directly to
`backend/scripts/export_config.py` when a different destination is needed.
The backup carries only the `settings` and `cameras` blocks, so a leftover
`auth` block from an older install is never copied between machines.

Backend tests:

```bash
cd backend
uv run pytest -v
```

Frontend build:

```bash
cd frontend
pnpm run build
```
