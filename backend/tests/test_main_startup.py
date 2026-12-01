"""Startup when the port is taken, and the --help text."""
import json
import sys
import threading
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from skin_analyzer import __main__ as cli
from skin_analyzer.config import Settings
from tests.conftest import REAL_EXISTING_SERVER

pytestmark = pytest.mark.unit


def _serve(body: bytes, status: int = 200):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(status)
            self.send_header("content-type", "application/json")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass
    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


def test_detects_a_running_skin_analyzer_and_other_programs():
    ours = json.dumps({"success": True, "data": {"status": "ok", "landmarker": "m", "detector": "d"}})
    for body, expected in ((ours.encode(), "ours"), (b"<html>not us</html>", "other"),
                           (b'{"data": {"status": "ok"}}', "other")):
        server, url = _serve(body)
        try:
            assert REAL_EXISTING_SERVER(url) == expected
        finally:
            server.shutdown()
            server.server_close()
    assert REAL_EXISTING_SERVER(url) == "free"  # closed port


@pytest.mark.parametrize("host,url", [("127.0.0.1", "http://127.0.0.1:8000"),
                                      ("0.0.0.0", "http://127.0.0.1:8000"),  # nosec B104
                                      ("::", "http://127.0.0.1:8000"),
                                      ("::1", "http://[::1]:8000"),
                                      ("localhost", "http://localhost:8000")])
def test_browser_url(host, url):
    assert cli._browser_url(host, 8000) == url


def _main(monkeypatch, tmp_path, existing, argv=()):
    calls = []
    monkeypatch.setattr(Settings, "from_env", lambda: replace(Settings(), settings_file=tmp_path / "s.json"))
    monkeypatch.setattr(sys, "argv", ["skin-analyzer", *argv])
    monkeypatch.setattr(cli, "_existing_server", lambda url: calls.append(("probe", url)) or existing)
    monkeypatch.setattr(cli, "_open_browser", lambda url: calls.append(("open", url)))
    monkeypatch.setattr(cli, "ensure_models", lambda path: calls.append(("models",)))
    monkeypatch.setattr(cli, "create_app", lambda settings: object())
    monkeypatch.setattr(cli.uvicorn, "run", lambda *a, **kw: calls.append(("run",)))
    cli.main()
    return calls


@pytest.mark.parametrize("argv,opened", [((), False), (("--open",), True)])
def test_already_running_reuses_the_existing_server(monkeypatch, tmp_path, caplog, argv, opened):
    caplog.set_level("INFO")
    calls = _main(monkeypatch, tmp_path, "ours", argv)
    url = "http://127.0.0.1:8000"
    assert calls == [("probe", url)] + ([("open", url)] if opened else [])
    assert f"already running at {url}" in caplog.text


def test_port_taken_by_another_program_exits_with_a_suggestion(monkeypatch, tmp_path):
    with pytest.raises(SystemExit) as exc:
        _main(monkeypatch, tmp_path, "other", ("--port", "8123"))
    assert "Port 8123 is already in use" in str(exc.value.code)
    assert "--port 8124" in str(exc.value.code) and "start.ps1 -Port 8124" in str(exc.value.code)


def test_free_port_starts_normally(monkeypatch, tmp_path):
    assert _main(monkeypatch, tmp_path, "free") == [("probe", "http://127.0.0.1:8000"), ("models",), ("run",)]


def test_idle_timeout_flag_reaches_settings(monkeypatch, tmp_path):
    built = []
    monkeypatch.setattr(Settings, "from_env", lambda: replace(Settings(), settings_file=tmp_path / "s.json"))
    monkeypatch.setattr(sys, "argv", ["skin-analyzer", "--idle-timeout-s", "0"])
    monkeypatch.setattr(cli, "ensure_models", lambda path: None)
    monkeypatch.setattr(cli, "create_app", lambda settings: built.append(settings) or object())
    monkeypatch.setattr(cli.uvicorn, "run", lambda *a, **kw: None)
    cli.main()
    assert built[0].idle_timeout_s == 0


def test_every_flag_is_documented(capsys):
    parser = cli._parser()
    undocumented = [action.dest for action in parser._actions if not action.help]
    assert undocumented == []
    with pytest.raises(SystemExit):
        parser.parse_args(["--help"])
    assert "SKIN_" in capsys.readouterr().out
