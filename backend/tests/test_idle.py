import asyncio

import pytest

from skin_analyzer.api.idle import IdleCamera

pytestmark = pytest.mark.unit


class Runner:
    def __init__(self, fail_start: bool = False) -> None:
        self.calls: list[str] = []
        self.fail_start = fail_start

    def start(self) -> None:
        self.calls.append("start")
        if self.fail_start:
            raise RuntimeError("camera busy")

    def stop(self) -> None:
        self.calls.append("stop")

    def reset(self) -> None:
        self.calls.append("reset")


class ManualSleep:
    """Each sleep blocks until the test calls ``fire``."""

    def __init__(self) -> None:
        self.waiting: list[asyncio.Future[None]] = []
        self.durations: list[float] = []

    async def __call__(self, seconds: float) -> None:
        self.durations.append(seconds)
        future = asyncio.get_running_loop().create_future()
        self.waiting.append(future)
        await future

    async def fire(self) -> None:
        pending, self.waiting = self.waiting, []
        for future in pending:
            if not future.done():
                future.set_result(None)
        for _ in range(20):  # let the woken task and its to_thread calls finish
            await asyncio.sleep(0.01)


def run(coro):
    return asyncio.run(coro)


def test_pauses_after_the_last_viewer_and_resumes_on_the_next():
    async def scenario():
        runner, sleep = Runner(), ManualSleep()
        idle = IdleCamera(lambda: runner, 60, sleep)
        await idle.acquire()
        await idle.release()
        await asyncio.sleep(0)
        assert sleep.durations == [60] and runner.calls == []
        await sleep.fire()
        assert idle.paused and runner.calls == ["stop", "reset"]
        await idle.acquire()
        assert not idle.paused and runner.calls == ["stop", "reset", "start"]
    run(scenario())


def test_a_returning_viewer_cancels_the_countdown():
    async def scenario():
        runner, sleep = Runner(), ManualSleep()
        idle = IdleCamera(lambda: runner, 60, sleep)
        idle.schedule()  # server start with nobody connected yet
        await asyncio.sleep(0)
        await idle.acquire()
        await sleep.fire()
        assert not idle.paused and runner.calls == []
        await idle.shutdown()
    run(scenario())


def test_stays_running_while_any_viewer_remains():
    async def scenario():
        runner, sleep = Runner(), ManualSleep()
        idle = IdleCamera(lambda: runner, 60, sleep)
        await idle.acquire()
        await idle.acquire()
        await idle.release()
        await asyncio.sleep(0)
        assert sleep.durations == []
        await idle.release()
        await asyncio.sleep(0)
        assert sleep.durations == [60]
        await idle.shutdown()
    run(scenario())


def test_zero_timeout_disables_pausing():
    async def scenario():
        runner, sleep = Runner(), ManualSleep()
        idle = IdleCamera(lambda: runner, 0, sleep)
        idle.schedule()
        await idle.acquire()
        await idle.release()
        await asyncio.sleep(0)
        assert not idle.enabled and sleep.durations == [] and runner.calls == []
    run(scenario())


def test_failed_resume_stays_paused_and_can_retry():
    async def scenario():
        runner, sleep = Runner(fail_start=True), ManualSleep()
        idle = IdleCamera(lambda: runner, 5, sleep)
        idle.schedule()
        await asyncio.sleep(0)
        await sleep.fire()
        assert idle.paused
        with pytest.raises(RuntimeError, match="camera busy"):
            await idle.acquire()
        assert idle.paused
        await idle.release()
        runner.fail_start = False
        await idle.acquire()
        assert not idle.paused and runner.calls == ["stop", "reset", "start", "start"]
    run(scenario())


def test_a_failed_reset_still_counts_as_paused():
    async def scenario():
        runner, sleep = Runner(), ManualSleep()

        def broken_reset() -> None:
            raise RuntimeError("reset failed")
        runner.reset = broken_reset
        idle = IdleCamera(lambda: runner, 5, sleep)
        idle.schedule()
        await asyncio.sleep(0)
        await sleep.fire()
        assert idle.paused and runner.calls == ["stop"]
    run(scenario())


def test_rejects_negative_timeout():
    with pytest.raises(ValueError):
        IdleCamera(lambda: Runner(), -1)


def test_a_viewer_arriving_mid_pause_gets_a_running_camera():
    async def scenario():
        import threading
        release_stop = threading.Event()
        runner, sleep = Runner(), ManualSleep()
        original_stop = runner.stop

        def slow_stop() -> None:
            original_stop()
            release_stop.wait(2)
        runner.stop = slow_stop
        idle = IdleCamera(lambda: runner, 5, sleep)
        idle.schedule()
        await asyncio.sleep(0)
        sleep.waiting.pop().set_result(None)
        for _ in range(20):
            await asyncio.sleep(0.01)
            if runner.calls:
                break
        assert runner.calls == ["stop"]  # stop is in progress
        viewer = asyncio.create_task(idle.acquire())
        await asyncio.sleep(0.05)
        release_stop.set()
        await asyncio.wait_for(viewer, 2)
        assert not idle.paused and runner.calls == ["stop", "reset", "start"]
    run(scenario())


def test_a_viewer_leaving_during_warm_up_still_gets_the_camera_released():
    async def scenario():
        import threading
        release_start = threading.Event()
        runner, sleep = Runner(), ManualSleep()
        original_start = runner.start

        def slow_start() -> None:
            original_start()
            release_start.wait(2)
        runner.start = slow_start
        idle = IdleCamera(lambda: runner, 5, sleep)
        idle.schedule()
        await asyncio.sleep(0)
        await sleep.fire()
        assert idle.paused
        viewer = asyncio.create_task(idle.acquire())
        await asyncio.sleep(0.05)
        viewer.cancel()  # page closed while the camera warms up
        await idle.release()
        release_start.set()
        for _ in range(50):
            await asyncio.sleep(0.01)
            if sleep.waiting:
                break
        assert not idle.paused and len(sleep.waiting) == 1  # running, and the countdown is armed
        await sleep.fire()
        assert idle.paused and runner.calls == ["stop", "reset", "start", "stop", "reset"]
    run(scenario())


def test_a_resume_without_viewers_re_arms_the_countdown():
    async def scenario():
        runner, sleep = Runner(), ManualSleep()
        idle = IdleCamera(lambda: runner, 5, sleep)
        idle.schedule()
        await asyncio.sleep(0)
        await sleep.fire()
        await idle.ensure_running()  # e.g. an input switch from the REST API
        await asyncio.sleep(0)
        assert not idle.paused and len(sleep.waiting) == 1
        await sleep.fire()
        assert idle.paused
    run(scenario())
