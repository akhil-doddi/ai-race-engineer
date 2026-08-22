"""Degradation observer and rival classification."""

import sys
import os

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from src.models.race_state import RivalState
from src.perception.degradation import DegradationTracker
from src.perception.rivals import classify
from tests.helpers import make_state


class TestDegradation:
    def test_uses_prior_with_few_samples(self):
        tracker = DegradationTracker()
        state = make_state(age=2, last_lap_seconds=92.0)
        est = tracker.observe(state)
        assert est.used_prior is True
        assert est.trend == "unknown"

    def test_slope_from_green_laps(self):
        tracker = DegradationTracker()
        t = 91.0
        for i, age in enumerate(range(3, 10)):
            t += 0.08
            state = make_state(lap=10 + i, age=age, last_lap_seconds=t, track_status="green")
            est = tracker.observe(state)
        assert est.used_prior is False
        assert 0.04 <= est.rate_s_per_lap <= 0.15
        assert est.trend in ("stable", "increasing", "cliff")

    def test_ignores_safety_car_laps(self):
        tracker = DegradationTracker()
        for i in range(4):
            tracker.observe(make_state(lap=i + 3, age=i + 3, last_lap_seconds=91.5 + i * 0.05))
        before = len(tracker._samples)
        tracker.observe(make_state(lap=20, age=10, last_lap_seconds=115.0, track_status="safety_car"))
        assert len(tracker._samples) == before

    def test_reset_on_pit(self):
        tracker = DegradationTracker()
        tracker.observe(make_state(lap=10, age=10, last_lap_seconds=93.0))
        tracker.observe(make_state(lap=11, pit_this_lap=True, age=0, last_lap_seconds=110.0))
        assert tracker._samples == []

    def test_cliff_from_low_life(self):
        tracker = DegradationTracker()
        t = 93.0
        for i in range(6):
            t += 0.2
            tracker.observe(make_state(lap=20 + i, age=20 + i, last_lap_seconds=t, life=12.0))
        est = tracker.estimate(make_state(age=26, life=12.0, last_lap_seconds=t))
        assert est.trend == "cliff"


class TestRivals:
    def test_target_and_threat(self):
        state = make_state(
            rivals=[
                RivalState(position=3, gap_to_us=-1.2, compound="Soft", tyre_age=18),
                RivalState(position=5, gap_to_us=0.8, compound="Hard", tyre_age=4),
            ]
        )
        pic = classify(state, 21.5)
        assert pic.target is not None and pic.target.position == 3
        assert pic.threat is not None and pic.threat.position == 5

    def test_undercut_target_older_tyres_within_pit_loss(self):
        state = make_state(
            age=10,
            rivals=[
                RivalState(position=3, gap_to_us=-8.0, compound="Medium", tyre_age=18),
            ],
        )
        pic = classify(state, 21.5)
        assert pic.undercut_target is not None

    def test_traffic_on_outlap_counts_cars_within_pit_loss_ahead(self):
        state = make_state(
            rivals=[
                RivalState(position=1, gap_to_us=-18.0, compound="Hard", tyre_age=5),
                RivalState(position=2, gap_to_us=-12.0, compound="Hard", tyre_age=5),
                RivalState(position=3, gap_to_us=-4.0, compound="Soft", tyre_age=12),
            ]
        )
        pic = classify(state, 21.5)
        assert pic.traffic_on_outlap == 3

    def test_no_undercut_if_gap_exceeds_pit_loss(self):
        state = make_state(
            age=10,
            rivals=[
                RivalState(position=3, gap_to_us=-30.0, compound="Medium", tyre_age=20),
            ],
        )
        pic = classify(state, 21.5)
        assert pic.undercut_target is None
