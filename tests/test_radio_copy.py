"""GPT is phrasing only — fallback radio must never invent a plan."""

import sys
import os

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from src.communication.response_generator import (
    SYSTEM_MESSAGE, build_user_message, fallback_line,
)
from src.models.decisions import Action, RaceMode, StrategyDecision
from tests.helpers import make_state


class TestFallback:
    def test_box_call(self):
        d = StrategyDecision(action=Action.PIT_NOW, rationale="Undercut opening.", compound="Hard")
        line = fallback_line(d, "PIT_NOW")
        assert "Box" in line
        assert "Hard" in line

    def test_stay(self):
        d = StrategyDecision(action=Action.SC_STAY, rationale="Fresh tyres.")
        assert "Stay out" in fallback_line(d, "SC_STAY")

    def test_no_decision(self):
        assert fallback_line(None, "X") == "Stand by."


class TestPromptGrounding:
    def test_system_forbids_inventing_strategy(self):
        text = SYSTEM_MESSAGE["content"].lower()
        assert "do not invent" in text or "does not invent" in text or "not invent" in text
        assert "authoritative" in text

    def test_decision_block_in_user_message(self):
        state = make_state()
        d = StrategyDecision(
            action=Action.UNDERCUT,
            rationale="Jump ALO on older Mediums.",
            compound="Hard",
            pit_lap=19,
            mode=RaceMode.ATTACK,
        )
        msg = build_user_message("Should I box?", state, d)
        content = msg["content"]
        assert "UNDERCUT" in content
        assert "Hard" in content
        assert "authoritative" in content.lower()
        assert "Should I box?" in content
        assert "P4" in content or "4" in content
