"""
Non-blocking radio path.

The race loop never waits on GPT or TTS. It enqueues a RadioMessage.
A worker speaks one message at a time. Urgent messages preempt.
Stale low-priority messages are dropped.
"""

from __future__ import annotations

import logging
import queue
import threading
import time
from dataclasses import dataclass, field
from enum import IntEnum

log = logging.getLogger("race_engineer.radio")


class Priority(IntEnum):
    CRITICAL = 0   # BOX, SC
    HIGH = 1       # plan change, tyre cliff
    NORMAL = 2     # push, position
    LOW = 3        # DRS, colour


@dataclass(order=True)
class RadioMessage:
    priority: int
    created_at: float = field(compare=True)
    trigger: str = field(compare=False, default="")
    prompt: str = field(compare=False, default="")
    created_lap: int = field(compare=False, default=0)
    ttl_laps: int = field(compare=False, default=2)
    droppable: bool = field(compare=False, default=True)
    direct_text: str = field(compare=False, default="")
    comm_mode: str = field(compare=False, default="")


class RadioQueue:
    def __init__(self) -> None:
        self._q: queue.PriorityQueue[RadioMessage] = queue.PriorityQueue()
        self._lock = threading.Lock()
        self.speaking = threading.Event()

    def put(self, msg: RadioMessage) -> None:
        self._q.put(msg)

    def get(self, timeout: float = 0.4) -> RadioMessage | None:
        try:
            return self._q.get(timeout=timeout)
        except queue.Empty:
            return None

    def drop_stale(self, current_lap: int) -> int:
        """Drop droppable messages older than their TTL. Keep CRITICAL."""
        kept: list[RadioMessage] = []
        dropped = 0
        while True:
            msg = self.get(timeout=0)
            if msg is None:
                break
            age = current_lap - msg.created_lap
            if msg.droppable and msg.priority > Priority.CRITICAL and age > msg.ttl_laps:
                dropped += 1
                continue
            kept.append(msg)
        for m in kept:
            self._q.put(m)
        return dropped

    def clear_lower_than(self, priority: int) -> None:
        kept: list[RadioMessage] = []
        while True:
            msg = self.get(timeout=0)
            if msg is None:
                break
            if msg.priority > priority and msg.droppable:
                continue
            kept.append(msg)
        for m in kept:
            self._q.put(m)


class RadioWorker(threading.Thread):
    """Consumes RadioQueue: GPT then TTS. Never runs on the telemetry thread."""

    def __init__(self, radio: RadioQueue, speak_fn, ask_fn, stop_event: threading.Event,
                 get_context):
        super().__init__(daemon=True, name="RadioWorker")
        self.radio = radio
        self._speak = speak_fn
        self._ask = ask_fn
        self._stop_event = stop_event
        self._context = get_context  # callable → (race_state, history_list, history_lock)

    def run(self) -> None:
        while not self._stop_event.is_set():
            msg = self.radio.get(timeout=0.4)
            if msg is None:
                continue
            if msg.direct_text:
                # The listener already printed it. Skip late speech and never call GPT.
                if time.time() - msg.created_at <= 4:
                    self.radio.speaking.set()
                    try:
                        self._speak(msg.direct_text)
                    except Exception:
                        log.exception("Incident speech failed")
                    finally:
                        self.radio.speaking.clear()
                continue
            state, history, hist_lock = self._context()
            if state is None:
                continue
            if state.lap - msg.created_lap > msg.ttl_laps and msg.droppable:
                log.debug("Dropped stale radio %s", msg.trigger)
                continue
            self.radio.speaking.set()
            try:
                with hist_lock:
                    reply, new_hist = self._ask(msg, state, history)
                    history[:] = new_hist
                print(f"\n📻 Engineer ({msg.trigger}): {reply}\n")
                self._speak(reply)
            except Exception:
                log.exception("Radio worker failed on %s", msg.trigger)
            finally:
                self.radio.speaking.clear()
