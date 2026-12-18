"""
Race engine: telemetry → state → perception → planner → radio queue.

This loop never calls GPT or TTS. Those live on RadioWorker.
"""

from __future__ import annotations

import logging
import threading
import time

from src.communication.mode import mode_for_trigger
from src.events.event_detector import get_event
from src.models.decisions import StrategyDecision
from src.perception.degradation import DegradationTracker
from src.perception.rivals import classify
from src.race_state.state_manager import build_race_state
from src.runtime.queues import Priority, RadioMessage, RadioQueue
from src.session.memory import RaceMemory
from src.session.transcript import Transcript
from src.strategy.planner import StrategyPlanner, effective_pit_loss
from src.strategy.strategy_tracker import StrategyTracker

log = logging.getLogger("race_engineer.engine")

TRIGGER_PRIORITY = {
    "PIT_NOW": Priority.CRITICAL,
    "SC_OPPORTUNITY": Priority.CRITICAL,
    "SC_STAY": Priority.CRITICAL,
    "VSC_OPPORTUNITY": Priority.HIGH,
    "VSC_STAY": Priority.HIGH,
    "FINISH_RACE": Priority.HIGH,
    "ENDGAME_MANAGE": Priority.HIGH,
    "PLAN_CHANGED": Priority.HIGH,
    "PIT_APPROACHING": Priority.HIGH,
    "FUEL_SAVE": Priority.HIGH,
    "PUSH_MODE": Priority.NORMAL,
    "ERS_MODE": Priority.NORMAL,
    "FASTEST_LAP": Priority.NORMAL,
    "INITIAL_BRIEF": Priority.NORMAL,
    "POSITION_LOST": Priority.NORMAL,
    "POSITION_GAINED": Priority.LOW,
    "DRS_ENABLED": Priority.LOW,
}


class RaceEngine:
    def __init__(self, controller, radio: RadioQueue, transcript: Transcript | None = None):
        self.controller = controller
        self.radio = radio
        self.transcript = transcript
        self.tracker = StrategyTracker()
        self.planner = StrategyPlanner()
        self.deg = DegradationTracker()
        self.memory = RaceMemory()
        self._lock = threading.Lock()
        self.latest_state = None
        self.latest_decision: StrategyDecision | None = None
        self.latest_event = None
        self._missing_udp = None
        self._race_finished = False
        self._last_spoken_lap = -1
        self._last_observed_pit_lap = -1

    def reset_stint(self) -> None:
        with self._lock:
            self.tracker.reset_pit()
            self.planner.reset_stint()
            self.deg.reset()

    def tick(self) -> None:
        raw = self.controller.get_snapshot()
        if "udp_missing" in raw:
            missing = raw["udp_missing"]
            if not missing and raw.get("track_status") == "formation":
                missing = ["formation lap — waiting for race start"]
            elif not missing and not raw.get("lap"):
                missing = ["waiting for lap 1"]
            if missing != self._missing_udp:
                self._missing_udp = missing
                if missing:
                    print("Waiting for F1 24 UDP: " + ", ".join(missing), flush=True)
                else:
                    print(f"Receiving F1 24 UDP from {raw.get('udp_sender')} | Lap {raw['lap']} | P{raw['position']}", flush=True)
            if missing:
                with self._lock:
                    self.latest_state = self.latest_decision = self.latest_event = None
                return
        state = build_race_state(raw)
        event_dict = get_event(state)
        deg = self.deg.observe(state)
        event_dict["deg_trend"] = deg.trend
        event_dict["deg_s_per_lap"] = deg.rate_s_per_lap
        event_dict["laps_left_on_tyre"] = deg.predicted_laps_left or event_dict["laps_left_on_tyre"]

        picture = classify(state, effective_pit_loss(state))
        decision = self.planner.evaluate(state, deg, picture)
        self.memory.observe(state, decision)

        with self._lock:
            self.latest_state = state
            self.latest_decision = decision
            self.latest_event = event_dict

        if not self._race_finished and state.laps_remaining == 0:
            self._race_finished = True
            self.radio.put(RadioMessage(
                priority=Priority.CRITICAL,
                created_at=time.time(),
                trigger="CHEQUERED",
                prompt=(
                    f"[ENGINEER BRIEFING] Chequered flag. We finished P{state.position}. "
                    f"One short sentence. No strategy."
                ),
                created_lap=state.lap,
                ttl_laps=20,
                droppable=False,
                comm_mode=mode_for_trigger("CHEQUERED").value,
            ))
            if self.transcript:
                self.transcript.record("chequered", position=state.position, lap=state.lap)
            return

        if self._race_finished:
            return

        if (state.pit_this_lap or state.car.in_pits) and not self.controller.emulates_pits:
            if state.lap != self._last_observed_pit_lap:
                self._last_observed_pit_lap = state.lap
                self.reset_stint()
                if self.transcript:
                    self.transcript.record(
                        "pit_observed", lap=state.lap, compound=state.tyres.compound,
                    )

        if self.controller.is_pitting:
            return

        triggers = self.tracker.evaluate(state, event_dict, decision)
        for trigger in triggers:
            if state.lap == self._last_spoken_lap and trigger != "PIT_NOW":
                continue
            self._last_spoken_lap = state.lap
            prompt = self.tracker.build_prompt(trigger, state, event_dict)
            # Ground the prompt in the planner rationale.
            prompt = (
                f"{prompt}\n"
                f"Authoritative decision: {decision.action.value}. "
                f"{decision.rationale} "
                f"Do not contradict this."
            )
            pri = TRIGGER_PRIORITY.get(trigger, Priority.NORMAL)
            self.radio.put(RadioMessage(
                priority=int(pri),
                created_at=time.time(),
                trigger=trigger,
                prompt=prompt,
                created_lap=state.lap,
                ttl_laps=1 if pri >= Priority.NORMAL else 3,
                droppable=pri >= Priority.NORMAL,
                comm_mode=mode_for_trigger(trigger).value,
            ))
            self.memory.note_radio(trigger, state, decision)
            if pri <= Priority.HIGH:
                self.radio.clear_lower_than(int(pri))
            if self.transcript:
                self.transcript.record(
                    "decision",
                    lap=state.lap,
                    trigger=trigger,
                    action=decision.action.value,
                    rationale=decision.rationale,
                    pit_lap=decision.pit_lap,
                    compound=decision.compound,
                    mode=decision.mode.value,
                    comm_mode=mode_for_trigger(trigger).value,
                    confidence=decision.confidence,
                    ers=decision.ers.mode.value if decision.ers else None,
                    ers_store=state.car.ers_percent,
                    position=state.position,
                    tyre=f"{state.tyres.compound} {state.tyres.life_remaining:.0f}% age {state.tyres.age_laps}",
                    deg=f"{deg.rate_s_per_lap:.3f} {deg.trend}",
                )

            # Simulator-only: physically emulate the stop when the planner boxes.
            if (
                trigger in ("PIT_NOW", "SC_OPPORTUNITY")
                and self.controller.emulates_pits
                and not self.controller.is_pitting
            ):
                self.controller.trigger_pit(state.tyres.compound)

        if self.transcript and state.lap % 5 == 0:
            self.transcript.record(
                "state",
                lap=state.lap,
                position=state.position,
                action=decision.action.value,
                plan_pit=decision.pit_lap,
            )


def monitor_loop(engine: RaceEngine, stop_event: threading.Event, interval: float = 1.0) -> None:
    while not stop_event.is_set():
        try:
            engine.tick()
        except Exception:
            log.exception("Race loop tick failed")
        stop_event.wait(timeout=interval)
