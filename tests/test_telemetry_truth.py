"""Live sources must not overlay fabricated tyre state after a box call."""

import sys
import os
from unittest.mock import MagicMock

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from src.telemetry.telemetry_controller import TelemetryController
from src.telemetry.simulator import TelemetrySimulator


def _live_source(snapshot, in_pits=False):
    mock = MagicMock()
    data = dict(snapshot)
    data["pit_status"] = 1 if in_pits else 0
    mock.get_snapshot.return_value = data
    mock.emulates_pits = False
    mock.source_name = "udp"
    return mock


BASE = {
    "lap": 20,
    "total_laps": 53,
    "laps_remaining": 33,
    "position": 5,
    "gap_ahead": 2.0,
    "gap_behind": 1.5,
    "tire_compound": "Medium",
    "tire_wear": 48.0,
    "tire_age_laps": 18,
    "fuel": 60.0,
    "fuel_per_lap": 1.9,
    "last_lap_time": "1:32.000",
    "best_lap_time": "1:31.500",
    "lap_delta": "+0.500",
    "speed": 250,
    "gear": 6,
    "drs": False,
}


class TestLiveSourceHonesty:
    def test_trigger_pit_does_not_mutate_tyres(self):
        source = _live_source(BASE)
        controller = TelemetryController(source)
        assert controller.emulates_pits is False
        assert controller.trigger_pit("Medium") is False
        snap = controller.get_snapshot()
        assert snap["tire_compound"] == "Medium"
        assert snap["tire_wear"] == 48.0
        assert snap["tire_age_laps"] == 18

    def test_observed_pit_does_not_invent_compound(self):
        source = _live_source(BASE, in_pits=True)
        controller = TelemetryController(source)
        snap = controller.get_snapshot()
        assert snap["tire_compound"] == "Medium"
        assert snap["tire_age_laps"] == 18
        assert controller.is_pitting is True

    def test_pit_complete_fires_when_car_leaves_pits(self):
        fired = []
        entering = _live_source(BASE, in_pits=True)
        controller = TelemetryController(entering)
        controller.on_pit_complete = lambda: fired.append(True)
        controller.get_snapshot()
        # Swap the source snapshot to "left pits"
        controller._source = _live_source(BASE, in_pits=False)
        controller.get_snapshot()
        assert fired == [True]


class TestSimulatorStillEmulates:
    def test_simulator_flag(self):
        sim = TelemetrySimulator()
        controller = TelemetryController(sim)
        assert controller.emulates_pits is True
        assert controller.trigger_pit("Medium") is True
        assert controller.is_pitting is True
