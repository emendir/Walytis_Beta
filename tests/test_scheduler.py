import _auto_run_with_pytest  # noqa
import threading
import time
from typing import List

import pytest

from walytis_beta.scheduler import Scheduler


def test_add_task_executes() -> None:
    """
    Verify that a scheduled one-time task executes successfully.
    """
    scheduler = Scheduler(max_threads=2)

    results: List[int] = []
    completed = threading.Event()

    def task(value: int) -> None:
        results.append(value)
        completed.set()

    scheduler.add_task("", task, (123,))

    assert completed.wait(timeout=1.0)
    assert results == [123]

    scheduler.terminate()


def test_delayed_task_waits_before_execution() -> None:
    """
    Verify that delayed tasks do not execute too early.
    """
    scheduler = Scheduler(max_threads=1)

    completed = threading.Event()
    execution_time: List[float] = []

    start = time.perf_counter()

    def task() -> None:
        execution_time.append(time.perf_counter())
        completed.set()

    scheduler.add_task("", task, (), delay_sec=0.25)

    assert completed.wait(timeout=1.0)

    elapsed = execution_time[0] - start

    assert elapsed >= 0.20

    scheduler.terminate()


def test_recurring_task_repeats_until_true() -> None:
    """
    Verify that recurring tasks stop once they return True.
    """
    scheduler = Scheduler(max_threads=2)

    counter = 0
    completed = threading.Event()

    def recurring() -> bool:
        nonlocal counter

        counter += 1

        if counter >= 3:
            completed.set()
            return True

        return False

    scheduler.add_recurring_task(
        "",
        recurring,
        (),
        interval_sec=0.05,
    )

    assert completed.wait(timeout=2.0)
    assert counter == 3

    scheduler.terminate()


def test_terminate_cancels_pending_tasks() -> None:
    """
    Verify that pending delayed tasks are cancelled during termination.
    """
    scheduler = Scheduler(max_threads=1)

    executed = threading.Event()

    def task() -> None:
        executed.set()

    scheduler.add_task("", task, (), delay_sec=5.0)

    scheduler.terminate()

    assert not executed.is_set()


def test_terminate_is_speedy() -> None:
    """
    Verify that terminate() returns quickly even with pending tasks.
    """
    scheduler = Scheduler(max_threads=1)

    def task() -> None:
        pass

    for _ in range(100):
        scheduler.add_task("", task, (), delay_sec=60.0)

    start = time.perf_counter()

    scheduler.terminate()

    elapsed = time.perf_counter() - start

    assert elapsed < 1.0


def test_no_threads_left_dangling_after_terminate() -> None:
    """
    Verify that scheduler-owned threads are cleaned up properly.
    """
    before_threads = {thread.ident for thread in threading.enumerate()}

    scheduler = Scheduler(max_threads=2)

    completed = threading.Event()

    def task() -> None:
        completed.set()

    scheduler.add_task("", task, ())

    assert completed.wait(timeout=1.0)

    scheduler.terminate()

    # Give Python a brief moment to clean up worker threads.
    time.sleep(0.2)

    after_threads = {thread.ident for thread in threading.enumerate()}

    new_threads = after_threads - before_threads

    assert not new_threads


def test_add_task_after_termination_raises() -> None:
    """
    Verify that tasks cannot be added after termination.
    """
    scheduler = Scheduler(max_threads=1)

    scheduler.terminate()

    with pytest.raises(RuntimeError):
        scheduler.add_task("", lambda: None, ())


def test_add_recurring_task_after_termination_raises() -> None:
    """
    Verify that recurring tasks cannot be added after termination.
    """
    scheduler = Scheduler(max_threads=1)

    scheduler.terminate()

    with pytest.raises(RuntimeError):
        scheduler.add_recurring_task("", lambda: True, ())


def test_task_execution_order_by_delay_then_insertion() -> None:
    """
    Verify that tasks execute first in order of earliest runnable time,
    and second in the order they were added when delays match.
    """
    scheduler = Scheduler(max_threads=1)

    execution_order: List[str] = []
    lock = threading.Lock()
    completed = threading.Event()
    expected_count = 6

    def task(name: str) -> None:
        with lock:
            execution_order.append(name)
            if len(execution_order) == expected_count:
                completed.set()

    # Use a startup delay that's large enough for all tasks to be
    # enqueued before any becomes runnable, so the heap — not the
    # scheduler thread's wake-up timing — decides ordering.
    base = 0.30

    # Inserted in a deliberately scrambled order. Pairs share a delay
    # so the insertion-order tiebreaker is exercised.
    scheduler.add_task("", task, ("late_1",), delay_sec=base + 0.20)
    scheduler.add_task("", task, ("early_1",), delay_sec=base + 0.00)
    scheduler.add_task("", task, ("mid_1",), delay_sec=base + 0.10)
    scheduler.add_task("", task, ("late_2",), delay_sec=base + 0.20)
    scheduler.add_task("", task, ("early_2",), delay_sec=base + 0.00)
    scheduler.add_task("", task, ("mid_2",), delay_sec=base + 0.10)

    assert completed.wait(timeout=3.0)
    assert execution_order == [
        "early_1",
        "early_2",
        "mid_1",
        "mid_2",
        "late_1",
        "late_2",
    ]

    scheduler.terminate()
