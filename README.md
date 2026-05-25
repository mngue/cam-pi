# Pi Monitor Cam

Raspberry Pi security camera ("Cat Cam") with motion-triggered recording. FastAPI backend controls a picamera2 camera through a state machine, React frontend provides live MJPEG viewing and recording playback.

## Setup

After cloning, download the MobileNet-SSD model files (~23 MB) needed for subject detection:

```bash
bash scripts/download_models.sh
```

Then build and run normally:

```bash
./run.sh
```
