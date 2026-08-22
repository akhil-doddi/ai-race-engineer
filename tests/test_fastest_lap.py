"""Fastest-lap opportunity — last stint, real session best only. No invention."""

import sys
import os

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from src.models.decisions import Action, StrategyDecision
from src.perception.pace import fastest_lap_opportunity
from src.strategy.planner import StrategyPlanner
from src.strategy.strategy_tracker import StrategyTracker
from src.communication.response_generator import fallback_line
from src.telemetry.udp_listener import UDPTelemetryListener, LAP_DATA_SIZE
from tests.helpers import make_deg, make_state
from tests.test_strategy import _event, _race_state
from tests.test_udp_ers import _lap, _header


def _endgame(**kwargs):
    kwargs.setdefault("laps_remaining", 6)
    kwargs.setdefault("lap", 47)
    kwargs.setdefault("age", 4)
    kwargs.setdefault("life", 85.0)
    kwargs.setdefault("last_lap_seconds", 91.55)
    kwargs.setdefault("session_fastest_lap", 91.40)
    kwargs.setdefault("gap_ahead", 4.0)
    kwargs.setdefault("gap_behind", 4.0)
    kwargs.setdefault("rivals", [])
    kwargs.setdefault("position", 8)
    return make_state(**kwargs)


class TestOpportunity:
    def test_none_session_best_is_silent(self):
        state = _endgame(session_fastest_lap=None)
        assert fastest_lap_opportunity(state) is False

    def test_close_in_endgame(self):
        assert fastest_lap_opportunity(_endgame()) is True

    def test_already_has_it(self):
        state = _endgame(last_lap_seconds=91.20, session_fastest_lap=91.20)
        assert fastest_lap_opportunity(state) is True

    def test_too_far_on_old_tyres(self):
        state = _endgame(age=18, life=35.0, last_lap_seconds=93.5, session_fastest_lap=91.2)
        assert fastest_lap_opportunity(state) is False

    def test_fresh_in_endgame_even_if_last_lap_was_slow(self):
        state = _endgame(age=2, life=95.0, last_lap_seconds=93.0, session_fastest_lap=91.2)
        assert fastest_lap_opportunity(state) is True

    def test_mid_race_is_silent(self):
        state = _endgame(laps_remaining=25, lap=20)
        assert fastest_lap_opportunity(state) is False

    def test_safety_car_is_silent(self):
        state = _endgame(track_status="safety_car")
        assert fastest_lap_opportunity(state) is False


class TestRadio:
    def test_fires_once_in_endgame(self):
        tracker = StrategyTracker()
        tracker._initial_brief_done = True
        planner = StrategyPlanner()
        state = _endgame()
        d = planner.evaluate(state, make_deg(left=8, rate=0.05))
        fl_state = {
            "lap": 47, "laps_remaining": 6, "ers_percent": 40.0,
            "session_fastest_lap": 91.40, "last_lap_seconds": 91.55,
            "tire_age_laps": 4, "tire_wear": 85.0,
        }
        seen = []
        for lap in (47, 48, 49):
            fl_state["lap"] = lap
            fl_state["laps_remaining"] = 53 - lap
            seen.extend(tracker.evaluate(_race_state(fl_state), _event(), d))
        assert "FASTEST_LAP" in seen
        assert seen.count("FASTEST_LAP") == 1

    def test_silent_without_session_best(self):
        tracker = StrategyTracker()
        tracker._initial_brief_done = True
        d = StrategyDecision(action=Action.STAY_OUT, rationale="stay")
        triggers = tracker.evaluate(
            _race_state({"lap": 47, "laps_remaining": 6, "session_fastest_lap": None}),
            _event(), d,
        )
        assert "FASTEST_LAP" not in triggers

    def test_fallback(self):
        d = StrategyDecision(action=Action.STAY_OUT, rationale="stay")
        assert "fastest" in fallback_line(d, "FASTEST_LAP").lower()


class TestUdpSessionFastest:
    def test_min_of_grid_last_laps(self):
        listener = UDPTelemetryListener()
        player = _lap(position=4, last_ms=92000, delta_front=800, leader_ms=1500)
        faster = _lap(position=1, last_ms=90123, delta_front=0, leader_ms=0)
        slower = _lap(position=5, last_ms=94000, delta_front=900, leader_ms=2400)
        blank = bytes(LAP_DATA_SIZE)
        array = player + faster + slower + blank * 19
        packet = _header(2) + array
        listener._parse_lap_data(packet, 0)
        snap = listener.get_snapshot()
        assert snap["session_fastest_lap"] == 90.123
