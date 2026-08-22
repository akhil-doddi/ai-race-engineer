"""Dynamic strategy planner — remaining-time candidates, SC/VSC, weather."""

import sys
import os

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from src.models.decisions import Action
from src.models.race_state import RivalState, WeatherState
from src.perception.rivals import classify
from src.strategy.planner import (
    StrategyPlanner, effective_pit_loss, pick_next_compound,
)
from tests.helpers import make_deg, make_state


class TestPitLoss:
    def test_green_uses_track_loss(self):
        state = make_state(pit_loss=21.5, track_status="green")
        assert effective_pit_loss(state) == 21.5

    def test_sc_is_cheap(self):
        state = make_state(pit_loss=21.5, track_status="safety_car")
        assert effective_pit_loss(state) < 5.0

    def test_vsc_is_between_green_and_sc(self):
        green = effective_pit_loss(make_state(track_status="green"))
        vsc = effective_pit_loss(make_state(track_status="virtual_safety_car"))
        sc = effective_pit_loss(make_state(track_status="safety_car"))
        assert sc < vsc < green


class TestCompoundPick:
    def test_heavy_rain_takes_wet(self):
        state = make_state(weather=WeatherState(condition="heavy_rain", raining=True))
        assert pick_next_compound(state) == "Wet"

    def test_light_rain_takes_inter(self):
        state = make_state(weather=WeatherState(condition="light_rain", raining=True))
        assert pick_next_compound(state) == "Inter"

    def test_short_remaining_prefers_soft(self):
        state = make_state(laps_remaining=10, compound="Medium")
        assert pick_next_compound(state) == "Soft"


class TestEndgame:
    def test_healthy_tyres_finish(self):
        planner = StrategyPlanner()
        state = make_state(laps_remaining=8, life=40.0, age=20, lap=45)
        d = planner.evaluate(state, make_deg())
        assert d.action == Action.FINISH

    def test_dead_tyres_still_evaluate_pit(self):
        planner = StrategyPlanner()
        state = make_state(laps_remaining=8, life=10.0, age=28, lap=45)
        d = planner.evaluate(state, make_deg(trend="cliff", rate=0.25, left=1))
        assert d.action != Action.FINISH


class TestSafetyCar:
    def test_old_tyres_box_under_sc(self):
        planner = StrategyPlanner()
        state = make_state(
            track_status="safety_car", age=14, life=38.0, laps_remaining=30, lap=20,
        )
        d = planner.evaluate(state, make_deg(trend="increasing", rate=0.12, left=6))
        assert d.action == Action.SC_PIT

    def test_fresh_tyres_stay_under_sc(self):
        planner = StrategyPlanner()
        state = make_state(
            track_status="safety_car", age=2, life=92.0, laps_remaining=30, lap=12,
        )
        d = planner.evaluate(state, make_deg(left=20))
        assert d.action == Action.SC_STAY

    def test_vsc_does_not_auto_box_on_healthy_mediums(self):
        planner = StrategyPlanner()
        state = make_state(
            track_status="virtual_safety_car",
            age=6,
            life=75.0,
            compound="Medium",
            laps_remaining=35,
            lap=10,
        )
        d = planner.evaluate(state, make_deg(left=18))
        assert d.action == Action.VSC_STAY

    def test_vsc_boxes_when_tyres_are_in_trouble(self):
        planner = StrategyPlanner()
        state = make_state(
            track_status="virtual_safety_car",
            age=22,
            life=22.0,
            compound="Medium",
            laps_remaining=28,
            lap=24,
        )
        d = planner.evaluate(state, make_deg(trend="cliff", rate=0.2, left=2))
        assert d.action == Action.VSC_PIT


class TestCandidates:
    def test_returns_multiple_candidates_on_green(self):
        planner = StrategyPlanner()
        state = make_state(laps_remaining=30, age=12, life=60.0)
        d = planner.evaluate(state, make_deg())
        assert len(d.candidates) >= 2
        assert d.rationale

    def test_undercut_when_car_ahead_has_older_tyres(self):
        planner = StrategyPlanner()
        rivals = [
            RivalState(position=3, gap_to_us=-1.5, compound="Medium", tyre_age=20, driver="ALO"),
            RivalState(position=5, gap_to_us=4.0, compound="Hard", tyre_age=2, driver="GAS"),
        ]
        state = make_state(age=12, life=55.0, laps_remaining=25, rivals=rivals, gap_ahead=1.5)
        picture = classify(state, 21.5)
        assert picture.undercut_target is not None
        d = planner.evaluate(state, make_deg(), picture)
        actions = {c.action for c in d.candidates}
        assert Action.UNDERCUT in actions or d.action in (Action.UNDERCUT, Action.PIT_NOW, Action.PIT_WINDOW)

    def test_stay_out_when_fresh_and_lots_of_race_left(self):
        planner = StrategyPlanner()
        state = make_state(age=3, life=94.0, laps_remaining=40, lap=5, compound="Medium")
        d = planner.evaluate(state, make_deg(left=25, rate=0.05))
        assert d.action in (Action.STAY_OUT, Action.OVERCUT, Action.PIT_WINDOW)
        assert d.action != Action.PIT_NOW


class TestWeatherPit:
    def test_slicks_in_heavy_rain_box_for_wet(self):
        planner = StrategyPlanner()
        state = make_state(
            compound="Medium", age=3, life=94.0, laps_remaining=30, lap=8,
            weather=WeatherState(condition="heavy_rain", raining=True),
        )
        d = planner.evaluate(state, make_deg(left=25, rate=0.05))
        assert d.action == Action.PIT_NOW
        assert d.compound == "Wet"
        assert "rain" in d.rationale.lower() or "wet" in d.rationale.lower()

    def test_slicks_in_light_rain_box_for_inter(self):
        planner = StrategyPlanner()
        state = make_state(
            compound="Soft", age=6, life=80.0, laps_remaining=25, lap=12,
            weather=WeatherState(condition="light_rain", raining=True),
        )
        d = planner.evaluate(state, make_deg())
        assert d.action == Action.PIT_NOW
        assert d.compound == "Inter"

    def test_already_on_inter_in_light_rain_does_not_box(self):
        planner = StrategyPlanner()
        state = make_state(
            compound="Inter", age=4, life=90.0, laps_remaining=25, lap=10,
            weather=WeatherState(condition="light_rain", raining=True),
        )
        d = planner.evaluate(state, make_deg(left=18, rate=0.06))
        assert d.action != Action.PIT_NOW

    def test_wets_in_the_dry_box_off(self):
        planner = StrategyPlanner()
        state = make_state(
            compound="Wet", age=5, life=80.0, laps_remaining=28, lap=15,
            weather=WeatherState(condition="clear", raining=False),
        )
        d = planner.evaluate(state, make_deg())
        assert d.action == Action.PIT_NOW
        assert d.compound in ("Soft", "Medium", "Hard")

    def test_rain_in_last_two_laps_does_not_box(self):
        planner = StrategyPlanner()
        state = make_state(
            compound="Medium", age=20, life=40.0, laps_remaining=2, lap=51,
            weather=WeatherState(condition="heavy_rain", raining=True),
        )
        d = planner.evaluate(state, make_deg())
        assert d.action != Action.PIT_NOW

    def test_weather_pit_radio_is_box_not_plan_changed(self):
        from src.strategy.strategy_tracker import StrategyTracker
        from tests.test_strategy import _event, _race_state

        tracker = StrategyTracker()
        tracker._initial_brief_done = True
        tracker.planned_pit_lap = 28
        planner = StrategyPlanner()
        state = make_state(
            compound="Medium", age=3, life=94.0, laps_remaining=30, lap=12,
            weather=WeatherState(condition="heavy_rain", raining=True),
        )
        d = planner.evaluate(state, make_deg(left=25, rate=0.05))
        triggers = tracker.evaluate(
            _race_state({"lap": 12, "laps_remaining": 30, "track_status": "green"}),
            _event(), d,
        )
        assert "PIT_NOW" in triggers
        assert "PLAN_CHANGED" not in triggers
