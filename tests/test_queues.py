"""Non-blocking radio queue: priority, stale drop, preemption."""

import sys
import os
import time

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from src.runtime.queues import Priority, RadioMessage, RadioQueue


def _msg(priority, lap, trigger="X", droppable=True, ttl=2):
    return RadioMessage(
        priority=int(priority),
        created_at=time.time(),
        trigger=trigger,
        prompt=trigger,
        created_lap=lap,
        ttl_laps=ttl,
        droppable=droppable,
    )


class TestRadioQueue:
    def test_critical_comes_out_first(self):
        q = RadioQueue()
        q.put(_msg(Priority.LOW, 10, "DRS"))
        q.put(_msg(Priority.CRITICAL, 10, "PIT_NOW"))
        q.put(_msg(Priority.NORMAL, 10, "PUSH"))
        first = q.get(timeout=0.1)
        assert first.trigger == "PIT_NOW"

    def test_drop_stale_keeps_critical(self):
        q = RadioQueue()
        q.put(_msg(Priority.LOW, 10, "DRS", ttl=1))
        q.put(_msg(Priority.CRITICAL, 10, "BOX", droppable=False, ttl=1))
        dropped = q.drop_stale(current_lap=14)
        assert dropped == 1
        remaining = q.get(timeout=0.1)
        assert remaining.trigger == "BOX"
        assert q.get(timeout=0.05) is None

    def test_clear_lower_than_keeps_urgent(self):
        q = RadioQueue()
        q.put(_msg(Priority.CRITICAL, 10, "BOX", droppable=False))
        q.put(_msg(Priority.LOW, 10, "DRS"))
        q.put(_msg(Priority.NORMAL, 10, "PUSH"))
        q.clear_lower_than(int(Priority.HIGH))
        kept = []
        while True:
            m = q.get(timeout=0.05)
            if m is None:
                break
            kept.append(m.trigger)
        assert kept == ["BOX"]
