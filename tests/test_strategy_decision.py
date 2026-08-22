"""StrategyTracker driven by the planner's StrategyDecision."""

import sys
import os

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from src.models.decisions import Action, RaceMode, StrategyDecision
from src.strategy.strategy_tracker import StrategyTracker
from tests.test_strategy import _event, _race_state


def _decision(action, **kwargs):
    return StrategyDecision(
        action=action,
        rationale=kwargs.get("rationale", "test"),
        compound=kwargs.get("compound", "Hard"),
        pit_lap=kwargs.get("pit_lap"),
        mode=kwargs.get("mode", RaceMode.NOMINAL),
    )


class TestDecisionPath:
    def test_pit_now_from_planner(self):
        tracker = StrategyTracker()
        tracker._initial_brief_done = True
        state = _race_state({"lap": 20, "laps_remaining": 30})
        triggers = tracker.evaluate(state, _event(), _decision(Action.PIT_NOW, pit_lap=20))
        assert "PIT_NOW" in triggers

    def test_sc_stay_not_opportunity(self):
        tracker = StrategyTracker()
        tracker._initial_brief_done = True
        state = _race_state({"lap": 15, "laps_remaining": 30, "track_status": "safety_car"})
        ev = _event({"safety_car": True})
        triggers = tracker.evaluate(state, ev, _decision(Action.SC_STAY))
        assert triggers == ["SC_STAY"]

    def test_sc_pit_is_opportunity(self):
        tracker = StrategyTracker()
        tracker._initial_brief_done = True
        state = _race_state({"lap": 15, "laps_remaining": 30, "track_status": "safety_car"})
        ev = _event({"safety_car": True})
        triggers = tracker.evaluate(state, ev, _decision(Action.SC_PIT, compound="Hard"))
        assert triggers == ["SC_OPPORTUNITY"]

    def test_finish_from_planner(self):
        tracker = StrategyTracker()
        tracker._initial_brief_done = True
        state = _race_state({"lap": 48, "laps_remaining": 5})
        triggers = tracker.evaluate(state, _event({"race_phase": "endgame"}), _decision(Action.FINISH))
        assert "FINISH_RACE" in triggers
