from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from typing import AsyncIterator


class ConcurrencyLocks:
    """严格限制本机并发：同一时刻最多 1 个 GPU/转写/渲染任务 + 1 个浏览器发布实例。"""

    def __init__(self) -> None:
        self.gpu_lock = asyncio.Semaphore(1)
        self.browser_lock = asyncio.Semaphore(1)
        self.running_tasks: set[int] = set()

    def try_start_task(self, task_id: int) -> bool:
        """任务级防并发重入：同一 task_id 正在运行中时返回 False。"""
        if task_id in self.running_tasks:
            return False
        self.running_tasks.add(task_id)
        return True

    def finish_task(self, task_id: int) -> None:
        self.running_tasks.discard(task_id)

    @asynccontextmanager
    async def acquire_gpu(self, timeout_sec: float = 120.0) -> AsyncIterator[None]:
        """带超时的 GPU 锁获取，避免异常/卡死任务导致后续任务无限停留在 10%。"""
        acquired = False
        try:
            await asyncio.wait_for(self.gpu_lock.acquire(), timeout=timeout_sec)
            acquired = True
        except asyncio.TimeoutError as exc:
            raise TimeoutError(
                f"等待 GPU 锁超时（{int(timeout_sec)}s），可能存在未释放的转写/渲染任务，请重启桌面端后重试"
            ) from exc
        try:
            yield
        finally:
            if acquired:
                self.gpu_lock.release()

    def status(self) -> dict[str, bool]:
        return {
            "gpu_busy": self.gpu_lock.locked(),
            "browser_busy": self.browser_lock.locked(),
        }


locks = ConcurrencyLocks()
