"""Release the camera while no dashboard is watching.

The pipeline otherwise keeps the camera open (and its privacy light on) for as long as the
server runs, even after every window is closed. ``IdleCamera`` counts connected streams; once
none remain for ``timeout_s`` it stops the runner, which closes the camera, and discards the
findings so the next viewer starts clean. The next connection restarts it.
"""
from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
import logging
from typing import Protocol

logger = logging.getLogger(__name__)


class Pausable(Protocol):
    def start(self) -> None: ...
    def stop(self) -> None: ...
    def reset(self) -> None: ...


class IdleCamera:
    def __init__(self, runner: Callable[[], Pausable], timeout_s: float,
                 sleep: Callable[[float], Awaitable[None]] = asyncio.sleep) -> None:
        if timeout_s < 0:
            raise ValueError("timeout_s must be nonnegative")
        self._runner = runner
        self._timeout_s = timeout_s
        self._sleep = sleep
        self._viewers = 0
        self._paused = False
        self._lock = asyncio.Lock()
        self._timer: asyncio.Task[None] | None = None

    @property
    def enabled(self) -> bool:
        return self._timeout_s > 0

    @property
    def paused(self) -> bool:
        return self._paused

    async def acquire(self) -> None:
        """A viewer connected: cancel any pending pause and make sure the camera runs."""
        self._viewers += 1
        self._cancel_timer()
        await self.ensure_running()

    async def release(self) -> None:
        """A viewer left; start the countdown once nobody is watching."""
        self._viewers = max(0, self._viewers - 1)
        if self._viewers == 0:
            self.schedule()

    def schedule(self) -> None:
        if not self.enabled or self._viewers or self._paused:
            return
        self._cancel_timer()
        self._timer = asyncio.create_task(self._pause_later())

    async def ensure_running(self) -> None:
        """Restart a paused runner. Raises if the camera cannot be reopened."""
        # Shielded like the pause: a caller cancelled mid warm-up (page closed) must not leave a
        # started camera recorded as paused, which would keep it open with no countdown.
        await asyncio.shield(self._resume())

    async def _resume(self) -> None:
        async with self._lock:
            if not self._paused:
                return
            await asyncio.to_thread(self._runner().start)
            self._paused = False
            logger.info("Camera resumed")
        if not self._viewers:  # resumed for an input switch, or its viewer already left
            self.schedule()

    async def shutdown(self) -> None:
        self._cancel_timer()

    def _cancel_timer(self) -> None:
        if self._timer is not None and not self._timer.done():
            self._timer.cancel()
        self._timer = None

    async def _pause_later(self) -> None:
        await self._sleep(self._timeout_s)
        # A viewer arriving mid-pause cancels this task; shielding lets the stop finish and
        # record ``paused`` so that viewer's ensure_running() (waiting on the lock) restarts it.
        await asyncio.shield(self._pause())

    async def _pause(self) -> None:
        async with self._lock:
            if self._viewers or self._paused:
                return
            runner = self._runner()
            try:
                await asyncio.to_thread(runner.stop)
            except Exception:
                logger.exception("Could not pause the idle camera")
                return
            # Stopped means paused, even if clearing findings fails: the next viewer must restart it.
            self._paused = True
            try:
                await asyncio.to_thread(runner.reset)
            except Exception:
                logger.exception("Could not clear findings for the idle camera")
        logger.info("No dashboard connected for %.0f s; camera released until one reconnects",
                    self._timeout_s)
