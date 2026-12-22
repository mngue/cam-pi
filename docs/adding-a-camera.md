# Adding a camera Pi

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
3. **Install**: run `make setup-pi HOST=<name>` from the laptop. Setup clones over SSH, which needs a
   GitHub key even though the repo is public, so the first run stops and prints the Pi's SSH key. Add it under GitHub → cam-pi → Settings → Deploy keys, and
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
