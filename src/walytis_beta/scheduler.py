"""Custom scheduler for efficiently and effectively managing parallelism.

The scheduler must also work when libfaketime is in use, as that is used
in some tests.
"""

from __future__ import annotations

import heapq
import os
import sys
import threading
import time
import traceback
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

        self._lock = threading.Lock()
        self._wakeup = threading.Event()
        self._shutdown = False

        # libfaketime intercepts CLOCK_REALTIME (and optionally MONOTONIC),
        # which corrupts the kernel-level deadline that Condition/Event.wait
        # passes to sem_timedwait/sem_clockwait. Fall back to a cooperative
        # poll loop using time.sleep, which libfaketime handles correctly.
        self._use_polling = bool(os.environ.get("FAKETIME")) or (
            "faketime" in os.environ.get("LD_PRELOAD", "")
        )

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
            name:
                Label for logging.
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
        # logger.debug(f"{self._executor._work_queue.qsize()} "
        # f"Adding task {name}")
        if not self._scheduler_thread.is_alive():
            logger.error("SCHEDULER IS DEAD!!!")

        scheduled_task = _ScheduledTask(
            name=name,
            run_at=time.monotonic() + delay_sec,
            priority=next(self._counter),
            task=task,
            args=args,
        )

        with self._lock:
            if self._shutdown:
                raise RuntimeError("Scheduler has been terminated")

            heapq.heappush(self._tasks, scheduled_task)
        self._wakeup.set()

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
            name:
                Label for logging.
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

        with self._lock:
            if self._shutdown:
                raise RuntimeError("Scheduler has been terminated")

            heapq.heappush(self._tasks, scheduled_task)
        self._wakeup.set()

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
        with self._lock:
            self._shutdown = True
            self._tasks.clear()
        self._wakeup.set()

        self._scheduler_thread.join()
        self._executor.shutdown(wait=True)

    def _wait_with_timeout(self, timeout: float) -> None:
        """Wait until `timeout` seconds elapse or `self._wakeup` is set.

        In polling mode (libfaketime detected), use `time.sleep` in small
        chunks instead of `Event.wait(timeout=...)`, since the latter ends
        up handing the kernel a faked absolute deadline that the kernel
        evaluates against the real clock.
        """
        if self._use_polling:
            deadline = time.monotonic() + timeout
            while not self._wakeup.is_set():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                time.sleep(min(remaining, 0.05))
        else:
            self._wakeup.wait(timeout=timeout)
        self._wakeup.clear()

    def _scheduler_loop(self) -> None:
        """Run the main scheduler loop running in a background thread."""
        logger.info("Starting scheduler...")
        while True:
            next_task: Optional[_ScheduledTask] = None
            while next_task is None:
                wait_time: Optional[float] = None
                with self._lock:
                    if self._shutdown:
                        return
                    if self._tasks:
                        head = self._tasks[0]
                        delay = head.run_at - time.monotonic()
                        if delay <= 0:
                            next_task = heapq.heappop(self._tasks)
                            continue
                        wait_time = delay

                # Wait outside the lock so producers can push tasks.
                if wait_time is None:
                    self._wakeup.wait()
                    self._wakeup.clear()
                else:
                    self._wait_with_timeout(wait_time)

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
                continue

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
                # logger.debug(
                #     f"Scheduler {
                #         self._executor._work_queue.qsize()
                #     } : rescheduling task {scheduled_task.name} for "
                #     f"{scheduled_task.interval_sec}..."
                # )
                rescheduled_task = _ScheduledTask(
                    name=scheduled_task.name,
                    run_at=time.monotonic() + scheduled_task.interval_sec,
                    priority=next(self._counter),
                    task=scheduled_task.task,
                    args=scheduled_task.args,
                    recurring=True,
                    interval_sec=scheduled_task.interval_sec,
                )

                notify = False
                with self._lock:
                    if not self._shutdown:
                        heapq.heappush(self._tasks, rescheduled_task)
                        notify = True
                if notify:
                    self._wakeup.set()
            # else:
            #     logger.debug(
            #         "Scheduler {self._executor._work_queue.qsize()}: ending "
            #         "recurrance {task.name}"
            #     )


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
