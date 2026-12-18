"""
TelemetryController — proxy over any start()/stop()/get_snapshot() source.

INVARIANT:
Live UDP and FastF1 are source of truth. We never overwrite compound, wear,
or tyre age for those sources. The game already reports the real car.

The pit FSM overlay exists ONLY for sources that set `emulates_pits = True`
(the Python simulator). Those sources have no idea we boxed, so we emulate
the stop locally. The F1 24 UDP stream does know — it sends pitStatus,
new compound, and reset tyre age when the player actually pits.
"""

from __future__ import annotations

import logging
import threading

from src.telemetry.pit_state_machine import PitStateMachine

log = logging.getLogger("race_engineer.telemetry")

_POST_PIT_WEAR_RATE = 3.5  # simulator-only overlay


class TelemetryController:
    def __init__(self, source):
        self._source = source
        self._pit = PitStateMachine()
        self._lock = threading.Lock()
        self.on_pit_complete = None
        self._was_pitting = False
        self._post_pit = None
        # True only for the Python simulator. UDP / FastF1 must stay honest.
        self.emulates_pits = bool(getattr(source, "emulates_pits", False))
        self._observed_in_pits = False

    def start(self):
        self._source.start()

    def stop(self):
        self._source.stop()

    def get_snapshot(self) -> dict:
        raw = self._source.get_snapshot()
        raw.setdefault("source", getattr(self._source, "source_name", "unknown"))

        if raw.get("udp_missing") or raw.get("track_status") == "formation":
            return raw

        if not self.emulates_pits:
            # Truthful path. Detect a real pit from telemetry, fire callback
            # once when the car leaves the pit lane / tyre age resets.
            in_pits = bool(raw.get("pit_status", 0)) or bool(raw.get("in_pits", False))
            pit_this = bool(raw.get("pit_this_lap", False))
            if (in_pits or pit_this) and not self._observed_in_pits:
                self._observed_in_pits = True
                log.info("Observed pit activity (pit_status=%s pit_this_lap=%s)",
                         raw.get("pit_status"), pit_this)
            if self._observed_in_pits and not in_pits and not pit_this:
                self._observed_in_pits = False
                self._fire_pit_complete()
            return raw

        # ---------- simulator-only overlay ----------
        with self._lock:
            self._pit.tick()
            currently_pitting = self._pit.is_pitting
            if self._was_pitting and not currently_pitting:
                self._post_pit = {
                    "compound": self._pit.new_compound,
                    "at_lap": raw.get("lap", 0),
                    "wear_rate": _POST_PIT_WEAR_RATE,
                }
                self._fire_pit_complete()
            self._was_pitting = currently_pitting
            overrides = self._pit.get_overrides()
            post_pit = self._post_pit if not currently_pitting else None

        if overrides:
            raw.update(overrides)
        elif post_pit:
            laps_since_pit = max(0, raw.get("lap", 0) - post_pit["at_lap"])
            current_wear = max(0.0, 100.0 - laps_since_pit * post_pit["wear_rate"])
            raw["tire_compound"] = post_pit["compound"]
            raw["tire_wear"] = round(current_wear, 1)
            raw["tire_age_laps"] = laps_since_pit
        return raw

    def trigger_pit(self, current_compound: str) -> bool:
        """
        Record a box call.

        Simulator: starts the FSM overlay.
        Live UDP / FastF1: does NOT mutate telemetry. The driver either boxes
        or they don't; we wait for pitStatus / pit_this_lap.
        """
        if not self.emulates_pits:
            log.info("Box call recorded (live source) — waiting for observed pit")
            return False

        with self._lock:
            result = self._pit.trigger_pit(current_compound)
            if result:
                self._post_pit = None
            return result

    def _fire_pit_complete(self) -> None:
        cb = self.on_pit_complete
        if not callable(cb):
            return
        # Run inline. Spawning a third thread raced StrategyTracker.
        try:
            cb()
        except Exception:
            log.exception("on_pit_complete failed")

    @property
    def is_pitting(self) -> bool:
        if not self.emulates_pits:
            return self._observed_in_pits
        return self._pit.is_pitting

    @property
    def new_compound(self) -> str:
        return self._pit.new_compound
