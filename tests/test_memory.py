"""In-session race memory — this race only, no invented history."""

import sys
import os

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from src.session.memory import RaceMemory
from tests.helpers import make_state


class TestRaceMemory:
    def test_empty_until_something_happens(self):
        mem = RaceMemory()
        assert mem.radio_block() == ""

    def test_records_position_and_current_stint(self):
        mem = RaceMemory()
        mem.observe(make_state(lap=5, position=8, compound="Medium", age=4))
        block = mem.radio_block()
        assert "This stint: Medium since L5" in block
        assert "started P8" in block
        assert "Pits:" not in block

    def test_closes_stint_on_pit_this_lap(self):
        mem = RaceMemory()
        mem.observe(make_state(lap=10, position=6, compound="Medium", age=12))
        mem.observe(make_state(lap=22, position=5, compound="Hard", age=0, pit_this_lap=True))
        assert len(mem.pit_stops) == 1
        stop = mem.pit_stops[0]
        assert stop["off"] == "Medium"
        assert stop["onto"] == "Hard"
        assert stop["stint_laps"] == 12
        block = mem.radio_block()
        assert "Pits:" in block
        assert "Last stint: Medium lasted 12 laps" in block
        assert "This stint: Hard since L22" in block

    def test_age_reset_counts_as_pit_once(self):
        mem = RaceMemory()
        mem.observe(make_state(lap=18, compound="Soft", age=14))
        mem.observe(make_state(lap=19, compound="Medium", age=0))
        mem.observe(make_state(lap=19, compound="Medium", age=0))  # same lap, no double
        assert len(mem.pit_stops) == 1
        assert mem.pit_stops[0]["off"] == "Soft"

    def test_does_not_invent_other_races(self):
        mem = RaceMemory()
        mem.observe(make_state(lap=3, position=4))
        assert "other races" in mem.radio_block().lower() or "this session" in mem.radio_block().lower()
        assert "2023" not in mem.radio_block()

    def test_note_radio_keeps_a_short_log(self):
        mem = RaceMemory()
        state = make_state(lap=8)
        mem.observe(state)
        for i in range(20):
            mem.note_radio("PUSH_MODE", make_state(lap=8 + i))
        assert len(mem.radio_log) == 12
