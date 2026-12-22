# Cat Cam

A home security camera system I built to keep an eye on my cat. Raspberry Pis record when they see
motion and push each clip to a home server, which archives it, finds the cat (or a person) in it
and serves a web UI for live view and playback over Tailscale.

> **Note:** this is a personal project built for my own cameras and home server. It assumes my
> hostnames, user and Tailscale network, so it won't run as-is elsewhere :)

<p align="center">
  <img src="docs/screenshots/live.jpg" alt="Live view of the Office camera" width="98%">
</p>

<p align="center">
  <img src="docs/screenshots/dashboard.jpg" alt="Dashboard: the last cat sighting and a card per camera" width="49%">
  <img src="docs/screenshots/recordings.jpg" alt="One camera's recordings with cat and person badges" width="49%">
</p>

<sub>Not my cats.</sub>

## How it works

```mermaid
flowchart LR
    subgraph pi["Camera Pi ×3"]
        rec["Recorder<br/>picamera2 + USB mic<br/>motion → pre-roll → FFmpeg MP4"]
        up["Upload worker<br/>check · PUT · commit"]
        api["Node API :8000<br/>/stream · /status · /settings"]
        rec --> up
        rec --> api
    end

    subgraph jup["jupiter · home server"]
        ingest["Ingest API"]
        store[("Archive<br/>clips + archive.db")]
        analyze["Detection<br/>YOLO11n, every minute"]
        maintain["Maintenance<br/>retention · health checks"]
        server["UI server :8100"]
        ingest --> store
        store --> analyze
        store --> maintain
        store --> server
    end

    browser["Browser<br/>React UI"]
    phone["Phone<br/>ntfy alerts"]

    up -- "clips" --> ingest
    api -- "live MJPEG" --> server
    api -. "/status" .-> maintain
    server -- "Tailscale" --> browser
    analyze -- "cat spotted" --> phone
    maintain -. "camera down" .-> phone
```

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
  before restarting, and an IP allowlist limited to the tailnet instead of passwords.

## Highlights

- **Pre-roll.** Clips start 5 seconds before the motion that triggered them. The camera keeps
  encoding H.264 into a circular buffer, and a separate `arecord` ring holds the audio. On motion,
  FFmpeg writes out the buffer, keeps recording, then muxes in the matching audio and moves the
  index to the front so playback starts instantly.
- **Thumbnails that show the cat.** After recording, 10 frames are sampled and ranked by how
  prominent a cat or person is (confidence × √box area), falling back to sharpness. The motion
  frame competes too, so the thumbnail can only get better. It is swapped in atomically and cached
  forever behind a version key.
- **Motion ignore zones.** Drag rectangles over a camera snapshot to ignore a swaying plant
  or a TV. Zones are masked before the blur, so motion inside a zone can't smear across its edge
  and trigger a clip.
- **Optional Coral Edge TPU.** A Pi can run detection itself on a Coral USB Accelerator: plug it
  in and restart, and if anything goes wrong it falls back to ONNX on the CPU. The Edge TPU compiler
  is x86-only, so a GitHub Actions workflow builds the int8 model in an amd64 container. At 320 px
  the whole network runs on the TPU (~100 ms a frame against ~600 ms on the CPU); at 640 px it
  splits across the TPU and CPU but still catches distant people. Detection now runs on jupiter,
  so this is a fallback rather than the default.
- **Uploads that stay out of the way.** A Pi pauses its upload queue while anyone is watching its
  live view, and aborts a transfer mid-file if a viewer shows up. Every file is checked against its
  SHA-256, and a clip deleted on the server is never re-uploaded.
- **Nothing is lost to cleanup.** A Pi's disk cleanup deletes only clips the server has confirmed,
  unless the card is nearly full. Clips you star are never deleted by cleanup or retention.
- **Deploys that don't cut a clip short.** `make deploy` waits for a recording in progress to
  finish before restarting a Pi, then checks it came back healthy.

The server is called jupiter throughout the code and docs.

## Running it

```bash
make deploy                 # from the laptop: update every Pi, build and ship the UI to jupiter
make deploy HOSTS=officepi  # or just one host
make setup-pi HOST=newpi    # bootstrap a new camera Pi
```

Adding a camera is in [docs/adding-a-camera.md](docs/adding-a-camera.md), and running jupiter and
fixing a stuck Pi are in [docs/operations.md](docs/operations.md).

## Development

```bash
make dev-server     # jupiter's UI server on :8000 with a seeded fake archive
make dev-frontend   # Vite on :3000
make test           # backend tests
make lint           # ESLint and Prettier
```

Each phase of the project has a design spec and plan in [docs/superpowers/](docs/superpowers/).

## License

[MIT](LICENSE)
