"""Desktop service command line entry point."""
from __future__ import annotations

import argparse
from dataclasses import replace
import json
import logging
import os
from pathlib import Path
import shutil
import socket
import subprocess  # nosec B404 - only launches the local Edge binary (list args, no shell)
import threading
import time
import urllib.parse
import urllib.request
import webbrowser

import uvicorn

from .api.app import _loopback, create_app
from .config import Settings
from .download_models import ensure_models
from .user_settings import UserSettingsStore

logger = logging.getLogger(__name__)


def _open_browser(url: str) -> None:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    for _ in range(120):
        try:
            with opener.open(url + "/api/health", timeout=1):
                break
        except OSError:
            time.sleep(0.5)
    else:
        logger.error("Server did not become ready; browser was not opened")
        return
    edge = shutil.which("msedge")
    if edge is None:
        for variable in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
            candidate = Path(os.environ.get(variable, "")) / "Microsoft/Edge/Application/msedge.exe"
            if candidate.is_file():
                edge = str(candidate)
                break
    try:
        if edge:
            # nosec B603: fixed Edge path found on disk + our own loopback URL; no shell
            subprocess.Popen([edge, f"--app={url}"],  # nosec B603
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        else:
            webbrowser.open(url)
    except OSError:
        logger.exception("Could not launch Edge; opening default browser")
        webbrowser.open(url)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m skin_analyzer", description="Real-time skin analysis desktop service. "
        "Every flag also has a SKIN_* environment variable (for example SKIN_PORT); the flag wins.")
    parser.add_argument("--source", metavar="SPEC", help="input: camera:<index>, file:<video or image> "
                        "or url:<http|https|rtsp stream> (default: the input saved in Settings, else camera:0)")
    parser.add_argument("--host", help="address to serve on (default 127.0.0.1; other addresses expose "
                        "the camera to the network)")
    parser.add_argument("--port", type=int, help="port to serve on (default 8000)")
    parser.add_argument("--detector", choices=("auto", "classical", "onnx"),
                        help="lesion detector; auto uses the ONNX model when present (default auto)")
    parser.add_argument("--preprocess", choices=("auto", "cpu", "cuda"),
                        help="colour preprocessing backend (default auto)")
    sizes = {"width": "capture width to request (default 1280)",
             "height": "capture height to request (default 720)",
             "fps": "capture frame rate to request (default 30)",
             "jpeg-quality": "JPEG quality of the streamed frames, 1-100 (default 75)",
             "max-frame-side": "downscale frames whose long side exceeds this; 0 disables (default 1280)"}
    for name, text in sizes.items():
        parser.add_argument(f"--{name}", type=int, metavar="N", help=text)
    parser.add_argument("--report-interval-s", type=float, metavar="SECONDS",
                        help="how often findings are regenerated (default 1.0)")
    parser.add_argument("--idle-timeout-s", type=float, metavar="SECONDS",
                        help="release the camera after this long with no dashboard open; 0 keeps it "
                        "open (default 60)")
    parser.add_argument("--extra-origins", metavar="ORIGINS", type=lambda raw: tuple(
        x.strip() for x in raw.split(",") if x.strip()), help="extra trusted browser origins, comma-separated")
    parser.add_argument("--dev", action="store_true", default=None,
                        help="development mode: also trust the Vite dev server origin")
    parser.add_argument("--no-mirror", action="store_true", help="show the camera unmirrored")
    parser.add_argument("--open", action="store_true", dest="open_browser",
                        help="open the dashboard in an Edge app window once the server is ready")
    return parser


def _browser_url(host: str, port: int) -> str:
    # A wildcard bind is reached through loopback; this only builds a URL and binds nothing.
    host = "127.0.0.1" if host in {"0.0.0.0", "::"} else host  # nosec B104
    return f"http://[{host}]:{port}" if ":" in host else f"http://{host}:{port}"


def _port_open(url: str) -> bool:
    parts = urllib.parse.urlsplit(url)
    try:
        with socket.create_connection((parts.hostname, parts.port), timeout=0.5):
            return True
    except OSError:
        return False


def _is_skin_analyzer(url: str) -> bool:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(url + "/api/health", timeout=2) as response:
            body = json.loads(response.read(65536))
    except (OSError, ValueError):
        return False
    data = body.get("data") if isinstance(body, dict) else None
    return isinstance(data, dict) and "landmarker" in data and "detector" in data


def _existing_server(url: str) -> str:
    """'free' when nothing listens at url, 'ours' for a running Skin Analyzer, else 'other'."""
    if not _port_open(url):
        return "free"
    return "ours" if _is_skin_analyzer(url) else "other"


def main() -> None:
    args = _parser().parse_args()
    overrides = {key: getattr(args, key) for key in
                 ("dev", "source", "host", "port", "detector", "preprocess", "width", "height",
                  "fps", "max_frame_side", "jpeg_quality", "report_interval_s", "idle_timeout_s",
                  "extra_origins") if getattr(args, key) is not None}
    if args.no_mirror:
        overrides["mirror"] = False
    settings = replace(Settings.from_env(), **overrides)
    logging.basicConfig(level=logging.INFO)
    url = _browser_url(settings.host, settings.port)
    existing = _existing_server(url)
    if existing == "ours":
        logger.info("Skin Analyzer is already running at %s", url)
        if args.open_browser:
            _open_browser(url)
        return
    if existing == "other":
        suggestion = settings.port + 1 if settings.port < 65535 else 8001
        raise SystemExit(f"Port {settings.port} is already in use by another program. Start on another "
                         f"port with --port {suggestion} (or start.ps1 -Port {suggestion}).")
    if args.source is None and "SKIN_SOURCE" not in os.environ:
        saved = UserSettingsStore(settings.settings_file).load().source
        if saved is not None:
            settings = replace(settings, source=saved)
            logger.info("Using saved camera input (%s)", saved.split(":", 1)[0])
    if not _loopback(settings.host):
        logger.warning("CAMERA EXPOSED: binding to non-loopback host %s without authentication", settings.host)
    if settings.landmarker_model == Settings().landmarker_model:
        ensure_models(settings.landmarker_model.parent)
    if args.open_browser:
        threading.Thread(target=_open_browser, args=(url,), daemon=True).start()
    uvicorn.run(create_app(settings), host=settings.host, port=settings.port)


if __name__ == "__main__":
    main()
