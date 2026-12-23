"""进程内单工作线程 FIFO 队列（DESIGN §5.5）。

- `queue.Queue[str]` 存 job_id + 1 个 daemon 工作线程，并发 1。
- 每个 JobQueue 实例绑定一个 data_dir（每次 create_app 独立），便于测试隔离。
"""

from __future__ import annotations

import logging
import queue
import threading
from pathlib import Path

from . import pipeline

logger = logging.getLogger("callscribe.queue")

_SENTINEL = None  # 停止信号


class JobQueue:
    def __init__(self, data_dir: str | Path) -> None:
        self.data_dir = Path(data_dir)
        self._queue: "queue.Queue[str | None]" = queue.Queue()
        self._thread: threading.Thread | None = None
        self._stop_event = threading.Event()

    # ----- 生命周期 -----
    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run, name="callscribe-worker", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        self._queue.put(_SENTINEL)
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=2.0)
        self._thread = None

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    # ----- 入队 -----
    def enqueue(self, job_id: str) -> None:
        self._queue.put(job_id)

    # ----- 工作线程主体 -----
    def _run(self) -> None:
        while True:
            job_id = self._queue.get()
            if job_id is _SENTINEL:
                if self._stop_event.is_set():
                    break
                continue
            if self._stop_event.is_set():
                # 正在停止：不再开始新的任务
                break
            try:
                pipeline.run_job(job_id, self.data_dir)
            except Exception:  # pragma: no cover - run_job 自身不抛异常，双保险
                logger.exception("worker caught unexpected error for job %s", job_id)
