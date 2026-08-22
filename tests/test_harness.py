"""Planner harness over a synthetic race — no FastF1 network required."""

import json
import sys
import os
from pathlib import Path

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from src.harness.compare import replay_decisions, summarise_vs_observed


def _synthetic_race() -> list[dict]:
    """
    50-lap one-stop: Mediums until lap 22, observed pit on 22, Hards to the flag.
    SC on laps 16-17 while still on the first set.
    """
    snaps = []
    for lap in range(1, 51):
        pitted = lap == 22
        if lap < 22:
            age = lap - 1
            compound = "Medium"
        else:
            age = 0 if pitted else lap - 22
            compound = "Hard"
        life = max(18.0, 100.0 - age * 3.8)
        track = "safety_car" if lap in (16, 17) else "green"
        last = 110.0 if track == "safety_car" else 91.8 + age * 0.08
        snaps.append({
            "lap": lap,
            "total_laps": 50,
            "laps_remaining": 50 - lap,
            "position": 4,
            "gap_ahead": 2.5,
            "gap_behind": 1.6,
            "tire_compound": compound,
            "tire_wear": life,
            "tire_age_laps": age,
            "fuel": 100.0 - lap * 2.0,
            "fuel_per_lap": 2.0,
            "last_lap_time": "1:32.000",
            "last_lap_seconds": last,
            "best_lap_time": "1:31.500",
            "lap_delta": "+0.400",
            "speed": 250,
            "gear": 6,
            "drs": False,
            "track_status": track,
            "pit_this_lap": pitted,
            "source": "fixture",
            "rivals": [
                {"position": 3, "gap_to_us": -2.5, "compound": "Medium", "tyre_age": age + 4},
                {"position": 5, "gap_to_us": 1.6, "compound": "Hard", "tyre_age": max(0, age - 3)},
            ],
        })
    return snaps


class TestHarness:
    def test_replay_covers_every_lap(self):
        log = replay_decisions(_synthetic_race())
        assert [r["lap"] for r in log] == list(range(1, 51))

    def test_sc_evaluated_not_always_ignored(self):
        log = replay_decisions(_synthetic_race())
        sc_rows = [r for r in log if r["track"] == "safety_car"]
        assert sc_rows
        assert all(r["action"].startswith("SC_") for r in sc_rows)

    def test_endgame_does_not_box(self):
        log = replay_decisions(_synthetic_race())
        late = [r for r in log if r["lap"] >= 41]
        assert all(r["action"] != "PIT_NOW" for r in late)

    def test_summary_counts_observed_pit(self):
        log = replay_decisions(_synthetic_race())
        summary = summarise_vs_observed(log, lookback=5)
        assert summary["observed_pits"] == 1
        assert summary["laps"] == 50

    def test_fixture_round_trip(self, tmp_path):
        path = tmp_path / "race.json"
        path.write_text(json.dumps(_synthetic_race()), encoding="utf-8")
        loaded = json.loads(path.read_text(encoding="utf-8"))
        log = replay_decisions(loaded)
        assert len(log) == 50
