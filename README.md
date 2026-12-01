# Skin Analyzer

Real-time, on-device skin analysis from your laptop camera. The app tracks facial skin features live (inflamed lesions, red marks, pigmentation, texture, fine lines, oiliness), scores them per facial zone, explains the likely causes, and suggests ingredients and example products.

> **Cosmetic guidance only — not a medical diagnosis.** Camera-based analysis is approximate. See a dermatologist for persistent, painful or changing lesions.

Everything runs locally. No frames leave the machine.

![Results step: a captured face with clickable blemish markers and the selected area's explanation](docs/images/results.png)

## Quick start (Windows)

```powershell
.\start.ps1                 # opens saved input (camera:0 on first run); sets up on first run
.\start.ps1 -Source camera:1   # pick another camera
.\start.ps1 -Dev            # backend + Vite dev server with hot reload (http://localhost:5173)
```

Requirements: Python 3.12, Node 20+, a webcam. On first start the MediaPipe face model (~3.7 MB) is downloaded and verified against a pinned SHA-256.

`start.ps1` keeps itself up to date: it reinstalls Python or frontend dependencies when `backend\requirements.txt` or `frontend\package-lock.json` changes, and rebuilds the dashboard when any frontend source is newer than the last build (for example after a `git pull`).

Manual setup:

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -r backend\requirements.txt
npm --prefix frontend ci
npm --prefix frontend run build
cd backend
..\.venv\Scripts\python -m skin_analyzer --open
```

**For good results:** face a window or lamp so the light falls evenly on your face from the front. Sit about an arm's length from the camera, look straight ahead, and keep hair off your forehead.

The app checks every analysed frame for brightness, even lighting, face size and head pose. When a frame isn't usable, analysis pauses and the live view says what to fix (for example *Too dark — face a window or lamp*), rather than reporting shadows as skin findings.

## Using the guided analysis

1. **Start:** review the lighting and positioning tips, then select **Start analyzing**.
2. **Camera:** wait for a face and passing capture quality, then select **Analyze my skin**. Hold still for the three-second scan; you can cancel at any time with **Cancel scan** or Esc. The app waits briefly for a fresh report before continuing. If the camera stops sending frames (covered, unplugged or taken by another app), the status badge shows **No camera frames** and scanning is paused until frames return.
3. **Results:** select a highlighted blemish to explore its cosmetic guidance. Open **Scores by area** to compare forehead, nose, cheeks and chin. Retake the image or continue to treatments.
4. **Treatments:** review suggested ingredients and morning/evening routines. **Start a new analysis** clears the capture and findings and resets tracking.

| Start | Camera | Treatments | Phone |
|---|---|---|---|
| ![Start step](docs/images/start.png) | ![Camera step](docs/images/camera.png) | ![Treatments step](docs/images/treatments.png) | ![Results on a phone-sized screen](docs/images/results-mobile.png) |

Use the progress bar to revisit completed steps. Your captured image stays in memory only, until replaced, cleared or the page is closed; it is never saved to disk. Changing the input in Settings clears the capture and report.

## Settings

Open **Settings** in the header to choose a local camera or enter a phone/network stream URL (HTTP, HTTPS or RTSP). Switching inputs discards current findings, tracks and scores. The choice is saved to `~/.skin-analyzer/settings.json` and restored on restart. `--source` (including `start.ps1 -Source`) and `SKIN_SOURCE` override the saved choice; the command-line flag wins over the environment. Set `SKIN_SETTINGS_FILE` to use a different settings file. On Windows, the saved source (including any password) is encrypted with Windows DPAPI for the current user. Elsewhere it is stored in plain text with owner-only permissions (0600). A password passed via `--source` or `start.ps1 -Source` is visible in the process list, so prefer the Settings tab. Settings is its own page, separate from the analysis flow.

![Settings: choose a local camera or a phone stream](docs/images/settings.png)

The local server blocks cross-site requests and sends anti-framing and Content-Security-Policy headers. Use `--dev` or `SKIN_DEV=1` only for development: it also trusts the Vite dev origin (`http://localhost:5173`). `start.ps1 -Dev` sets this mode.

## How it works

```
camera ─► capture thread (latest frame only)
            │
            ▼
  MediaPipe Face Landmarker (478 pts) ─► One-Euro smoothing
            │
            ▼
  canonical face frame: roll-corrected, scale-normalised analysis canvas
  + anatomical zones (forehead / nose / cheeks / chin)
  − always-shaded anatomy (nostrils, nasal sidewalls, nasal root), eyes, brows, lips
            │
            ▼
  preprocessing: white balance · glare suppression · sRGB → CIELAB
  (CPU backend, or a fused CUDA kernel via CuPy)
            │
            ▼
  capture-quality gate: brightness · evenness · face size · yaw/pitch
  (failing frames pause analysis and show guidance)
            │
            ▼
  detection: classical CIELAB detector  (+ YOLOv8-seg via ONNX Runtime if a model is present)
            │
            ▼
  tracking: per-lesion Kalman filters in face coordinates (stable IDs, no jitter)
  metrics:  redness · texture · oiliness · pigmentation per zone (0–100, smoothed)
            │
            ▼
  knowledge engine: findings → root-cause insights → ingredient & product matching
            │
            ▼
  FastAPI ─ WebSocket (binary JPEG + JSON header per frame, report ~1 Hz) ─► React dashboard
```

- **Face-relative coordinates.** Tracking and thresholds work in a coordinate frame tied to the eyes, with one unit equal to the distance between the outer eye corners (~90 mm). Head movement doesn't break tracks, and detector thresholds don't depend on how far you sit from the camera.
- **Contrast against your own skin.** Every feature is detected as a difference from your face's own local baseline in CIELAB: a* for inflammation, L* for pigment, high-pass energy for texture, and a Hessian ridge filter for fine lines. Fixed colour thresholds would break across skin tones and lighting; local contrast doesn't. On the nose, dark spots are also compared with the skin directly above and below them, so a shadow or highlight running down the nose under side light isn't reported as pigment.
- **Calibrated on real frames.** Detector thresholds and score ranges were tuned on live webcam frames: false detections were measured on the real face as captured, and sensitivity by injecting realistic synthetic lesions into those same frames. Spots are seeded at a strict threshold and measured at half their own peak, so faint spots keep their true size and strong lesions aren't inflated by their surrounding redness.
- **Analysis cadence.** Heavy analysis runs every second frame; in between, tracked lesions are re-projected through the face landmarks, so overlays stay locked to the face at full frame rate.
- **Privacy.** Frames are never written to disk. The camera stream and reset endpoint only accept the app's own pages (origin and host checks). When the face has been gone for more than 1.5 s, all findings, tracks and scores are discarded, so the next person never sees earlier results. The camera is released (its light goes off), and the server's findings discarded, once no dashboard window has been open for 60 s. A window that stays minimised for 10 s disconnects and counts as closed. Opening or restoring a window restarts the camera within a few seconds; a capture already on the Results or Treatments page is kept.
- **Hardware acceleration.** ONNX Runtime uses the best available execution provider in this order: TensorRT → CUDA → DirectML → OpenVINO → CPU. On Intel Arc or other non-NVIDIA laptops, DirectML is used. The CUDA preprocessing kernel only activates when CuPy and an NVIDIA GPU are present.

The wire format is specified in [docs/PROTOCOL.md](docs/PROTOCOL.md).

## Configuration

`python -m skin_analyzer --help` lists all flags. Each flag also has a `SKIN_*` environment variable, for example `SKIN_SOURCE` or `SKIN_PORT`.

| Flag | Default | Notes |
|------|---------|-------|
| `--source` | saved input or `camera:0` | `camera:<index>`, `file:<video or image>`, or `url:<http\|https\|rtsp stream>` |
| `--detector` | `auto` | `classical`, `onnx`, or `auto` (ONNX model if present) |
| `--preprocess` | `auto` | `cpu`, `cuda`, or `auto` |
| `--width/--height/--fps` | 1280×720 @ 30 | capture request |
| `--max-frame-side` | 1280 | `0` = off; larger incoming frames (including 1080p and 4K phone streams) are downscaled. Analysis quality does not improve above this because the face is analysed on a fixed-size canvas. |
| `--no-mirror` | off | the selfie mirror view is the default |
| `--host/--port` | 127.0.0.1:8000 | binding to a non-loopback host exposes your camera to the network; the server warns |
| `--extra-origins` | — | extra trusted browser origins (comma-separated) |
| `--idle-timeout-s` | 60 | release the camera after this long with no dashboard open; `0` keeps it open |
| `--open` | off | open the dashboard in an Edge app window |

If the port is already taken by a running Skin Analyzer, a second launch doesn't start another server: it reports the address and, with `--open` (as `start.ps1` uses), opens a window on the running one. If another program holds the port, startup stops and suggests a free `--port`.

### Using a phone as the camera

Install an IP-camera app on your phone and keep the phone and laptop on the same Wi-Fi. Start the stream in the app, then enter its URL in Settings. To override the saved input for a launch, run:

```powershell
.\start.ps1 -Source url:http://<phone-ip>:<port>/video
```

Phone streams are capped at a 1280 px long side by default; use `--max-frame-side` or `SKIN_MAX_FRAME_SIDE` to change it (`0` disables).

The exact stream path depends on the app. The HTTP stream is unencrypted over the local network, so use it only on trusted Wi-Fi. A password in the URL (`user:password@` or query parameters such as `?token=`) is shown as `***` in logs and on `/api/health`. Apps exposing the phone as a virtual webcam work as `camera:<index>` instead.

## Optional: learned lesion model

Without a model, the classical detector is used. To add a YOLOv8-seg model trained on a skin-lesion dataset in Ultralytics format:

```powershell
pip install ultralytics          # separate environment recommended (pulls in PyTorch)
python tools\train_yolo_seg.py --data path\to\data.yaml --epochs 100
```

The script exports the model to `backend/models/skin_yolov8_seg.onnx`. `--detector auto` then uses it for papules, pustules, comedones and nodules, and keeps the classical detector for redness, pigmentation, texture and fine lines.

## Development

```powershell
.venv\Scripts\python -m pytest -q backend   # backend tests (no camera or model needed)
npm --prefix frontend test                  # frontend unit/component tests
npm --prefix frontend run build             # strict type-check + production build
npm --prefix frontend run e2e               # Playwright end-to-end (headless Edge, no camera; failure traces go to %TEMP%\skin-analyzer-playwright)
npm --prefix frontend run coverage          # frontend coverage report
.venv\Scripts\python -m pytest -q backend --cov=skin_analyzer   # backend coverage (needs pytest-cov)
.venv\Scripts\python -m bandit -r backend\skin_analyzer          # security scan
```

The end-to-end suite starts the real backend on a still image with no face in it (`frontend/e2e/fixtures/no-face.png`), so it runs without a camera.

The README screenshots come from a synthetic face (no camera). After UI changes, regenerate them with:

```powershell
$env:DOCS_SCREENSHOTS = "1"; npm --prefix frontend run e2e -- docs-screenshots; Remove-Item Env:DOCS_SCREENSHOTS
```

Layout:

```
backend/skin_analyzer/
  preprocessing/   white balance, glare suppression, CIELAB (CPU + CUDA backends)
  face/            landmarker, canonical geometry & zones, quality gate, smoothing, skin mask
  detection/       classical CIELAB detector, YOLOv8-seg ONNX detector
  tracking/        Kalman lesion tracker
  metrics/         per-zone skin scores + temporal smoothing
  knowledge/       conditions, ingredients, products (JSON) + analysis & recommender
  capture/         threaded camera / video sources
  pipeline/        frame analyzer, runner thread, wire protocol
  api/             FastAPI app (REST + WebSocket, origin-locked)
frontend/src/      React guided analysis (Start, Camera, Results, Treatments) and Settings
frontend/e2e/      Playwright end-to-end specs + no-face fixture
tools/             model training / export
```

## Limitations

- Scores are heuristic and not clinically calibrated. Treat them as relative indicators to track over time under similar lighting.
- A webcam can't see depth. Raised lesions are told apart from flat marks by colour contrast alone, so a learned model trained on labelled data does better.
- Calibration so far comes from one person in one lighting setup. Because every feature is measured against the person's own skin it should transfer, but other skin tones and cameras haven't been verified yet.
- Oiliness has not been calibrated. It measures visible shine (specular highlights), which only appears under a fairly direct light; in soft, diffuse light even oily or moisturised skin shows none, so a score of 0 is shown as *No shine visible in this light* rather than as dry skin.
- The nose tip, nostrils and nasal sidewalls are excluded from spot detection: on a webcam their shadows are indistinguishable from pigmented spots.
- The named products are examples of formulations that contain the suggested ingredients, not endorsements.
