"""Dedicated single-thread COM/UIA executor with DPI awareness setup."""

from __future__ import annotations

import asyncio
import concurrent.futures
import ctypes
import logging
import queue
import threading
from typing import Any, Callable, TypeVar

logger = logging.getLogger(__name__)

T = TypeVar("T")

_DPI_INITIALIZED = False
_DPI_LOCK = threading.Lock()


def enable_dpi_awareness() -> None:
    """Ensure 1:1 physical pixel alignment across UIA, Win32, OCR, and screenshots."""
    global _DPI_INITIALIZED
    with _DPI_LOCK:
        if _DPI_INITIALIZED:
            return
        try:
            # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = (DPI_AWARENESS_CONTEXT)-4
            user32 = ctypes.windll.user32
            user32.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
            user32.SetProcessDpiAwarenessContext.restype = ctypes.c_bool
            if user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
                _DPI_INITIALIZED = True
                return
        except Exception:
            pass

        try:
            # PROCESS_PER_MONITOR_DPI_AWARE = 2
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
            _DPI_INITIALIZED = True
            return
        except Exception:
            pass

        try:
            ctypes.windll.user32.SetProcessDPIAware()
            _DPI_INITIALIZED = True
        except Exception as exc:
            logger.warning("Unable to enable DPI awareness: %s", exc)


class _WorkItem:
    __slots__ = ("fn", "args", "kwargs", "future")

    def __init__(
        self,
        fn: Callable[..., Any],
        args: tuple[Any, ...],
        kwargs: dict[str, Any],
        future: concurrent.futures.Future[Any],
    ) -> None:
        self.fn = fn
        self.args = args
        self.kwargs = kwargs
        self.future = future


class COMWorker:
    """Dedicated single-thread worker owning COM/UIA initialization and execution.

    All UIA tree walks, COM Pattern invocations, clipboard writes, and mouse/key
    actions execute serially on this thread, eliminating cross-apartment COM crashes
    and concurrent focus/clipboard races across asyncio MCP clients.
    """

    def __init__(self, search_timeout_sec: float = 1.5) -> None:
        self._search_timeout_sec = search_timeout_sec
        self._queue: queue.Queue[_WorkItem | None] = queue.Queue()
        self._ready = threading.Event()
        self._stopped = threading.Event()
        self._init_error: BaseException | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        enable_dpi_awareness()
        self._ready.clear()
        self._stopped.clear()
        self._init_error = None
        self._thread = threading.Thread(
            target=self._run_loop,
            name="win-uia-com-worker",
            daemon=True,
        )
        self._thread.start()
        if not self._ready.wait(timeout=10.0):
            raise RuntimeError("COMWorker thread failed to initialize within 10s")
        if self._init_error is not None:
            raise RuntimeError(
                f"COMWorker COM initialization failed: {self._init_error}"
            ) from self._init_error

    def _run_loop(self) -> None:
        import uiautomation as auto

        try:
            auto.SetGlobalSearchTimeout(self._search_timeout_sec)
            initializer = auto.UIAutomationInitializerInThread(debug=False)
        except BaseException as exc:
            self._init_error = exc
            self._ready.set()
            return

        with initializer:
            self._ready.set()
            while True:
                item = self._queue.get()
                if item is None:
                    self._queue.task_done()
                    break
                if item.future.cancelled():
                    self._queue.task_done()
                    continue
                try:
                    result = item.fn(*item.args, **item.kwargs)
                except BaseException as exc:
                    if not item.future.done():
                        item.future.set_exception(exc)
                else:
                    if not item.future.done():
                        item.future.set_result(result)
                finally:
                    self._queue.task_done()

        self._stopped.set()

    def submit(
        self, fn: Callable[..., T], *args: Any, **kwargs: Any
    ) -> concurrent.futures.Future[T]:
        if self._thread is None or not self._thread.is_alive():
            self.start()
        future: concurrent.futures.Future[T] = concurrent.futures.Future()
        self._queue.put(_WorkItem(fn, args, kwargs, future))
        return future

    def run_sync(
        self, fn: Callable[..., T], *args: Any, timeout: float = 15.0, **kwargs: Any
    ) -> T:
        future = self.submit(fn, *args, **kwargs)
        try:
            return future.result(timeout=timeout)
        except concurrent.futures.TimeoutError as exc:
            future.cancel()
            raise TimeoutError(
                f"COM worker task timed out after {timeout:.1f}s"
            ) from exc

    async def run(
        self, fn: Callable[..., T], *args: Any, timeout: float = 15.0, **kwargs: Any
    ) -> T:
        future = self.submit(fn, *args, **kwargs)
        wrapped = asyncio.wrap_future(future)
        try:
            return await asyncio.wait_for(wrapped, timeout=timeout)
        except asyncio.TimeoutError as exc:
            future.cancel()
            raise TimeoutError(
                f"COM worker task timed out after {timeout:.1f}s"
            ) from exc

    def stop(self, timeout: float = 3.0) -> None:
        if self._thread is None or not self._thread.is_alive():
            return
        self._queue.put(None)
        self._stopped.wait(timeout=timeout)
        self._thread = None
