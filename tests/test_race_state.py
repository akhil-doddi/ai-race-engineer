"""Typed RaceState contract and dict compatibility."""

import sys
import os

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from src.models.race_state import RaceState
from src.race_state.state_manager import build_race_state


class TestBuild:
    def test_nested_objects(self):
        state = build_race_state({
            "lap": 12,
            "position": 7,
            "tire_compound": "Soft",
            "tire_wear": 55.0,
            "tire_age_laps": 8,
            "track_status": "safety_car",
            "weather": "light_rain",
            "gap_ahead": 1.1,
            "gap_behind": 2.2,
            "rivals": [
                {"position": 6, "gap_to_us": -1.1, "compound": "Medium", "tyre_age": 14, "driver": "VER"},
            ],
        })
        assert isinstance(state, RaceState)
        assert state.tyres.compound == "Soft"
        assert state.track.status == "safety_car"
        assert state.weather.wet_track is True
        assert state.car.position == 7
        assert len(state.rivals) == 1
        assert state.car_ahead is not None

    def test_dict_compat(self):
        state = build_race_state({"lap": 5, "position": 2, "tire_compound": "Hard"})
        assert state["lap"] == 5
        assert state["position"] == 2
        assert "tire_wear" in state
        assert state.get("missing", 9) == 9

    def test_p1_does_not_invent_car_ahead(self):
        state = build_race_state({"position": 1, "gap_ahead": 0.0, "gap_behind": 3.0})
        assert state.leading is True
        assert state.car_ahead is None

    def test_track_pit_loss_from_name(self):
        state = build_race_state({"track_name": "Monaco"})
        assert state.track.pit_loss_seconds == 24.5

    def test_passes_through_existing_race_state(self):
        first = build_race_state({"lap": 3})
        assert build_race_state(first) is first

    def test_race_phase(self):
        early = build_race_state({"lap": 5, "total_laps": 50, "laps_remaining": 45})
        mid = build_race_state({"lap": 28, "total_laps": 50, "laps_remaining": 22})
        end = build_race_state({"lap": 45, "total_laps": 50, "laps_remaining": 5})
        assert early.race_phase == "early"
        assert mid.race_phase == "mid"
        assert end.race_phase == "endgame"
