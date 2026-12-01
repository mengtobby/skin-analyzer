"""The app releases the camera when no dashboard is connected and restarts it on demand."""
import time

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from skin_analyzer.api.app import create_app
from skin_analyzer.config import Settings
from tests.test_api import FakeRunner, SettingsRunner, ready, stream, wait_for

pytestmark = pytest.mark.integration


class RestartableRunner(FakeRunner):
    def __init__(self) -> None:
        super().__init__()
        self.calls: list[str] = []
        self.fail_start = False

    def start(self) -> None:
        self.calls.append("start")
        if self.fail_start:
            raise RuntimeError("camera busy")
        self.started, self.stopped = True, False

    def stop(self) -> None:
        self.calls.append("stop")
        super().stop()


class RestartableSettingsRunner(SettingsRunner, RestartableRunner):
    def __init__(self) -> None:
        SettingsRunner.__init__(self)
        self.calls, self.fail_start = [], False

    def switch_source(self, spec):
        self.calls.append("switch")
        super().switch_source(spec)


def client_for(runner, timeout_s=0.05, **settings):
    return TestClient(create_app(Settings(idle_timeout_s=timeout_s, **settings), runner),
                      headers={"host": "localhost"}, base_url="http://localhost",
                      client=("127.0.0.1", 50000))


def test_releases_the_camera_without_viewers_and_resumes_for_the_next():
    runner = RestartableRunner()
    with client_for(runner) as client:
        wait_for(lambda: runner.calls == ["start", "stop"])  # nobody ever connected
        wait_for(lambda: client.get("/api/health").json()["data"]["status"] == "idle")
        wait_for(lambda: runner.resets == 1)  # findings are cleared just after the stop
        with stream(client) as socket:
            ready(socket)
            assert runner.calls == ["start", "stop", "start"] and runner.is_running
            assert client.get("/api/health").json()["data"]["status"] == "ok"
        wait_for(lambda: runner.calls == ["start", "stop", "start", "stop"])
        wait_for(lambda: runner.resets == 2)


def test_keeps_the_camera_while_a_viewer_stays_connected():
    runner = RestartableRunner()
    with client_for(runner, timeout_s=0.2) as client:
        with stream(client) as socket:
            ready(socket)
            time.sleep(0.5)
            assert runner.calls == ["start"] and runner.is_running


def test_zero_timeout_never_releases_the_camera():
    runner = RestartableRunner()
    with client_for(runner, timeout_s=0) as client:
        with stream(client) as socket:
            ready(socket)
        time.sleep(0.2)
        assert runner.calls == ["start"]
        assert client.get("/api/health").json()["data"]["status"] == "ok"


def test_restarts_a_paused_camera_before_switching_inputs(tmp_path):
    runner = RestartableSettingsRunner()
    with client_for(runner, settings_file=tmp_path / "s.json") as client:
        wait_for(lambda: client.app.state.idle.paused)
        response = client.post("/api/settings/source", json={"kind": "camera", "index": 1})
        assert response.status_code == 200
        assert runner.calls[-2:] == ["start", "switch"]


def test_a_camera_that_cannot_reopen_rejects_the_viewer_and_stays_idle():
    runner = RestartableRunner()
    with client_for(runner) as client:
        wait_for(lambda: client.app.state.idle.paused)
        runner.fail_start = True
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect("/ws/stream") as socket:
                socket.receive_json()
        wait_for(lambda: client.app.state.active_streams == 0)
        assert client.get("/api/health").json()["data"]["status"] == "idle"
        runner.fail_start = False
        with stream(client) as socket:
            ready(socket)
            assert runner.is_running
