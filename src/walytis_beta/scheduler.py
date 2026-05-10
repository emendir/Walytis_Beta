"""Custom scheduler for efficiently and effectively managing parallelism."""

from __future__ import annotations
import traceback

import heapq
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from itertools import count
from typing import Any, Callable, List, Optional, Tuple

from walytis_beta_tools.log import logger

TaskCallable = Callable[..., Any]
RecurringTaskCallable = Callable[..., bool]


@dataclass(order=True)
class _ScheduledTask:
    """Internal representation of a scheduled task."""

    name: str = field(compare=False)
    run_at: float
    priority: int
    task: Callable[..., Any] = field(compare=False)
    args: Tuple[Any, ...] = field(compare=False)
    recurring: bool = field(default=False, compare=False)
    interval_sec: float = field(default=0.0, compare=False)


class Scheduler:
    """A thread-based task scheduler.

    Tasks can be scheduled for delayed execution or recurring execution.
    Scheduled tasks are executed on worker threads managed by a
    `ThreadPoolExecutor`.

    Recurring tasks are automatically rescheduled after completion until
    the task returns `True`.

    """

    def __init__(self, max_threads: int) -> None:
        """Initialize the scheduler.

        Args:
            max_threads:
                Maximum number of worker threads used for executing tasks.

        Raises:
            ValueError:
                If `max_threads` is less than 1.
        """
        if max_threads < 1:
            raise ValueError("max_threads must be at least 1")

        self._executor = ThreadPoolExecutor(max_workers=max_threads)
        self._tasks: List[_ScheduledTask] = []
        self._counter = count()

        self._condition = threading.Condition()
        self._shutdown = False

        self._scheduler_thread = threading.Thread(
            target=self._scheduler_loop,
            name="SchedulerThread",
            daemon=True,
        )
        self._scheduler_thread.start()

    def add_task(
        self,
        name: str,
        task: TaskCallable,
        args: Tuple[Any, ...],
        delay_sec: float = 0,
    ) -> None:
        """Schedule a one-time task for execution.

        Args:
            task:
                Callable to execute.

            args:
                Positional arguments passed to the callable.

            delay_sec:
                Minimum delay in seconds before the task may execute.

        Raises:
            RuntimeError:
                If the scheduler has already been terminated.

            ValueError:
                If `delay_sec` is negative.
        """
        if delay_sec < 0:
            raise ValueError("delay_sec cannot be negative")
        # logger.debug(f"{self._executor._work_queue.qsize()} Adding task {name}")
        if not self._scheduler_thread.is_alive():
            logger.error("SCHEDULER IS DEAD!!!")

        scheduled_task = _ScheduledTask(
            name=name,
            run_at=time.monotonic() + delay_sec,
            priority=next(self._counter),
            task=task,
            args=args,
        )

        with self._condition:
            if self._shutdown:
                raise RuntimeError("Scheduler has been terminated")

            heapq.heappush(self._tasks, scheduled_task)
            self._condition.notify()

    def add_recurring_task(
        self,
        name: str,
        task: RecurringTaskCallable,
        args: Tuple[Any, ...],
        interval_sec: float = 0,
    ) -> None:
        """Schedule a recurring task.

        The task will be executed repeatedly. After each execution,
        if the callable returns `True`, the recurring task stops.
        Otherwise, it is rescheduled automatically.

        Args:
            task:
                Callable returning a boolean value.

                - `True`:
                  stop recurring execution.
                - `False`:
                  continue recurring execution.

            args:
                Positional arguments passed to the callable.

            interval_sec:
                Minimum delay in seconds between consecutive executions.

        Raises:
            RuntimeError:
                If the scheduler has already been terminated.

            ValueError:
                If `interval_sec` is negative.
        """
        if interval_sec < 0:
            raise ValueError("interval_sec cannot be negative")
        # logger.debug(
        #     f"{self._executor._work_queue.qsize()} Adding recurring task "
        #     f"{name}"
        # )
        if not self._scheduler_thread.is_alive():
            logger.error("SCHEDULER IS DEAD!!!")
        scheduled_task = _ScheduledTask(
            name=name,
            run_at=time.monotonic() + interval_sec,
            priority=next(self._counter),
            task=task,
            args=args,
            recurring=True,
            interval_sec=interval_sec,
        )

        with self._condition:
            if self._shutdown:
                raise RuntimeError("Scheduler has been terminated")

            heapq.heappush(self._tasks, scheduled_task)
            self._condition.notify()

    def terminate(self) -> None:
        """Terminate the scheduler.

        This method:
            - Stops accepting new tasks.
            - Cancels all tasks that have not yet started.
            - Waits for the scheduler thread to exit.
            - Shuts down the thread pool executor.

        Running tasks are allowed to complete.
        """
        logger.info("Stopping scheduler...")
        with self._condition:
            self._shutdown = True
            self._tasks.clear()
            self._condition.notify_all()

        self._scheduler_thread.join()
        self._executor.shutdown(wait=True)

    def _scheduler_loop(self) -> None:
        """Run the main scheduler loop running in a background thread."""
        logger.info("Starting scheduler...")
        while True:
            with self._condition:
                while True:
                    if self._shutdown:
                        return

                    if not self._tasks:
                        self._condition.wait()
                        continue

                    now = time.monotonic()
                    next_task = self._tasks[0]

                    delay = next_task.run_at - now

                    if delay <= 0:
                        heapq.heappop(self._tasks)
                        break

                    # Sleep only until the next task is due,
                    # but wake early if a newer earlier task is added.
                    self._condition.wait(timeout=delay)

            try:
                fut = self._executor.submit(self._execute_task, next_task)
            except Exception:
                logger.exception("Failed to submit task to executor")
                logger.error(
                    "submit failed: "
                    "pid=%s "
                    "main_alive=%s "
                    "active=%s "
                    "sys_meta=%s",
                    os.getpid(),
                    threading.main_thread().is_alive(),
                    [t.name for t in threading.enumerate()],
                    sys.meta_path is not None,
                )

            fut.add_done_callback(
                lambda f: f.exception()
                and logger.error("task failed", exc_info=f.exception())
            )

    def _execute_task(self, scheduled_task: _ScheduledTask) -> None:
        """Execute a scheduled task and reschedule recurring tasks if needed.

        Args:
            scheduled_task:
                The task to execute.
        """
        # logger.debug(
        #     f"{self._executor._work_queue.qsize()} Executing task "
        #     f"{scheduled_task.name}"
        # )
        try:
            result = scheduled_task.task(*scheduled_task.args)
        except Exception as e:
            # Prevent worker thread crashes due to unhandled exceptions.
            logger.error(
                f"\nScheduled task {scheduled_task.name} failed:"
                f"{e}"
                f"{traceback.format_exc()}"
                f"Scheduled task {scheduled_task.name} failed.\n"
            )
            return

        if scheduled_task.recurring:
            if result is not True:
                logger.debug(
                    f"Scheduler {
                        self._executor._work_queue.qsize()
                    } : rescheduling task {scheduled_task.name} for "
                    f"{scheduled_task.interval_sec}..."
                )
                rescheduled_task = _ScheduledTask(
                    name=scheduled_task.name,
                    run_at=time.monotonic() + scheduled_task.interval_sec,
                    priority=next(self._counter),
                    task=scheduled_task.task,
                    args=scheduled_task.args,
                    recurring=True,
                    interval_sec=scheduled_task.interval_sec,
                )

                with self._condition:
                    if not self._shutdown:
                        heapq.heappush(self._tasks, rescheduled_task)
                        self._condition.notify()
            else:
                logger.debug(
                    "Scheduler {self._executor._work_queue.qsize()}: ending recurrance {task.name}"
                )


_GLOBAL_SCHEDULER_MAX_THREADS = 50
_global_scheduler: Optional[Scheduler] = None
_global_scheduler_lock = threading.Lock()


def get_scheduler() -> Scheduler:
    """Get the process-wide scheduler, creating it on first access."""
    global _global_scheduler
    with _global_scheduler_lock:
        if _global_scheduler is None:
            _global_scheduler = Scheduler(
                max_threads=_GLOBAL_SCHEDULER_MAX_THREADS
            )
        return _global_scheduler


def terminate_scheduler() -> None:
    """Terminate the process-wide scheduler if it has been started."""
    global _global_scheduler
    with _global_scheduler_lock:
        scheduler = _global_scheduler
        _global_scheduler = None
    if scheduler is not None:
        scheduler.terminate()
