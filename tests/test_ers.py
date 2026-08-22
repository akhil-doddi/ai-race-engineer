"""ERS deployment advisor — harvest / deploy / overtake / dump. No invention."""

import sys
import os

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from src.models.decisions import Action, ErsMode, StrategyDecision
from src.models.race_state import RivalState
from src.perception.ers import advise_ers
from src.strategy.planner import StrategyPlanner
from src.strategy.strategy_tracker import StrategyTracker
from src.communication.response_generator import fallback_line
from tests.helpers import make_deg, make_state
from tests.test_strategy import _event, _race_state


def _quiet(**kwargs):
    """No nearby fight, so ERS rules aren't dominated by attack/defend."""
    kwargs.setdefault("gap_ahead", 4.0)
    kwargs.setdefault("gap_behind", 4.0)
    kwargs.setdefault("rivals", [])
    kwargs.setdefault("position", 8)
    return make_state(**kwargs)


class TestNoData:
    def test_none_store_means_no_advice(self):
        state = _quiet(ers_percent=None)
        assert advise_ers(state) is None

    def test_planner_does_not_invent_ers_without_data(self):
        planner = StrategyPlanner()
        state = _quiet(age=3, life=94.0, laps_remaining=40, lap=5, ers_percent=None)
        d = planner.evaluate(state, make_deg(left=25, rate=0.05))
        assert d.ers is None


class TestHarvest:
    def test_safety_car_harvests(self):
        state = make_state(track_status="safety_car", ers_percent=45.0, gap_ahead=0.6)
        adv = advise_ers(state)
        assert adv.mode == ErsMode.HARVEST
        assert "restart" in adv.rationale.lower() or "harvest" in adv.radio_line.lower()

    def test_vsc_harvests(self):
        state = make_state(track_status="virtual_safety_car", ers_percent=55.0)
        assert advise_ers(state).mode == ErsMode.HARVEST

    def test_critical_store_harvests(self):
        state = _quiet(ers_percent=8.0, laps_remaining=20)
        assert advise_ers(state).mode == ErsMode.HARVEST

    def test_bank_when_mid_race_and_store_lowish(self):
        state = _quiet(ers_percent=28.0, laps_remaining=25, age=12)
        assert advise_ers(state).mode == ErsMode.HARVEST


class TestOvertakeAndDefend:
    def test_overtake_when_car_ahead_and_battery_healthy(self):
        rivals = [
            RivalState(position=3, gap_to_us=-0.7, compound="Medium", tyre_age=10, driver="ALO"),
        ]
        state = make_state(
            ers_percent=55.0, gap_ahead=0.7, gap_behind=4.0, rivals=rivals,
            position=4, laps_remaining=20,
        )
        assert advise_ers(state).mode == ErsMode.OVERTAKE

    def test_deploy_not_overtake_when_store_is_thin(self):
        rivals = [
            RivalState(position=3, gap_to_us=-0.8, compound="Medium", tyre_age=10),
        ]
        state = make_state(
            ers_percent=20.0, gap_ahead=0.8, gap_behind=4.0, rivals=rivals,
            position=4, laps_remaining=20,
        )
        assert advise_ers(state).mode == ErsMode.DEPLOY

    def test_defend_when_car_behind_is_close(self):
        rivals = [
            RivalState(position=5, gap_to_us=0.6, compound="Soft", tyre_age=8),
        ]
        state = make_state(
            ers_percent=50.0, gap_ahead=5.0, gap_behind=0.6, rivals=rivals,
            position=4, laps_remaining=20,
        )
        assert advise_ers(state).mode == ErsMode.DEPLOY


class TestEndgameDump:
    def test_dump_last_two_laps(self):
        state = _quiet(ers_percent=40.0, laps_remaining=2, lap=51)
        assert advise_ers(state).mode == ErsMode.DUMP

    def test_deploy_last_five_laps(self):
        state = _quiet(ers_percent=50.0, laps_remaining=4, lap=49)
        assert advise_ers(state).mode == ErsMode.DEPLOY

    def test_endgame_finish_still_gets_dump(self):
        planner = StrategyPlanner()
        state = _quiet(laps_remaining=2, life=40.0, age=20, lap=51, ers_percent=40.0)
        d = planner.evaluate(state, make_deg())
        assert d.action == Action.FINISH
        assert d.ers is not None
        assert d.ers.mode == ErsMode.DUMP


class TestOutlap:
    def test_deploy_on_fresh_outlap(self):
        state = _quiet(ers_percent=50.0, age=1, life=100.0, laps_remaining=30, lap=22)
        assert advise_ers(state).mode == ErsMode.DEPLOY


class TestPlannerAttach:
    def test_sc_stay_carries_harvest(self):
        planner = StrategyPlanner()
        state = make_state(
            track_status="safety_car", age=2, life=92.0, laps_remaining=30, lap=12,
            ers_percent=40.0,
        )
        d = planner.evaluate(state, make_deg(left=20))
        assert d.action == Action.SC_STAY
        assert d.ers is not None
        assert d.ers.mode == ErsMode.HARVEST


class TestRadio:
    def test_fires_on_mode_change_to_overtake(self):
        tracker = StrategyTracker()
        tracker._initial_brief_done = True
        d = StrategyDecision(
            action=Action.STAY_OUT, rationale="stay",
            ers=advise_ers(make_state(
                ers_percent=55.0, gap_ahead=0.7, gap_behind=4.0, rivals=[],
                position=4, laps_remaining=20,
            )),
        )
        state = _race_state({"lap": 10, "laps_remaining": 30, "ers_percent": 55.0})
        triggers = tracker.evaluate(state, _event(), d)
        assert "ERS_MODE" in triggers

    def test_silent_on_balanced_first_time(self):
        tracker = StrategyTracker()
        tracker._initial_brief_done = True
        d = StrategyDecision(
            action=Action.STAY_OUT, rationale="stay",
            ers=advise_ers(_quiet(ers_percent=70.0, laps_remaining=30, age=12)),
        )
        assert d.ers is not None and d.ers.mode == ErsMode.BALANCED
        state = _race_state({"lap": 10, "laps_remaining": 30})
        triggers = tracker.evaluate(state, _event(), d)
        assert "ERS_MODE" not in triggers

    def test_does_not_repeat_same_mode(self):
        tracker = StrategyTracker()
        tracker._initial_brief_done = True
        adv = advise_ers(_quiet(ers_percent=8.0, laps_remaining=20))
        d = StrategyDecision(action=Action.STAY_OUT, rationale="stay", ers=adv)
        t1 = tracker.evaluate(_race_state({"lap": 10, "laps_remaining": 30}), _event(), d)
        t2 = tracker.evaluate(_race_state({"lap": 11, "laps_remaining": 29}), _event(), d)
        assert "ERS_MODE" in t1
        assert "ERS_MODE" not in t2

    def test_fallback_uses_radio_line(self):
        adv = advise_ers(_quiet(ers_percent=8.0, laps_remaining=20))
        d = StrategyDecision(action=Action.STAY_OUT, rationale="stay", ers=adv)
        line = fallback_line(d, "ERS_MODE")
        assert "harvest" in line.lower()

    def test_prompt_mentions_mode(self):
        tracker = StrategyTracker()
        tracker._ers_advice = advise_ers(_quiet(ers_percent=8.0, laps_remaining=20))
        prompt = tracker.build_prompt(
            "ERS_MODE",
            _race_state({"lap": 10, "ers_percent": 8.0}),
            _event(),
        )
        assert "HARVEST" in prompt
