"""Wait until a database backend is blocked on a lock, instead of sleeping and hoping it is."""

from __future__ import annotations

import time


def wait_until_blocked(engine, pid: int, *, timeout: float = 20.0) -> None:
    """Return once backend ``pid`` is waiting on a heavyweight lock.

    Raises ``AssertionError`` if it has not blocked within ``timeout`` seconds: a test that relies on the wait
    must fail when the code under test never reaches it, not pass having exercised something else.
    """
    deadline = time.monotonic() + timeout
    with engine.connect() as probe:
        while time.monotonic() < deadline:
            waiting = probe.exec_driver_sql(
                "SELECT wait_event_type = 'Lock' FROM pg_stat_activity WHERE pid = %s",
                (pid,),
            ).scalar()
            probe.rollback()
            if waiting:
                return
            time.sleep(0.005)
    raise AssertionError(f"backend {pid} never blocked on a lock")
