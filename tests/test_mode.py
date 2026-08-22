"""Adaptive radio tone — COMMAND / ALERT / ANALYTICAL. GPT does not pick it."""

import sys
import os

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from src.communication.mode import (
    CommMode, instruction_for, max_tokens_for, mode_for_trigger,
)
from src.communication.response_generator import build_user_message, SYSTEM_MESSAGE
from src.models.decisions import Action, StrategyDecision
from tests.helpers import make_state


class TestModeForTrigger:
    def test_box_is_command(self):
        assert mode_for_trigger("PIT_NOW") is CommMode.COMMAND
        assert mode_for_trigger("SC_OPPORTUNITY") is CommMode.COMMAND
        assert mode_for_trigger("DRIVER_BOX") is CommMode.COMMAND

    def test_warning_is_alert(self):
        assert mode_for_trigger("PIT_APPROACHING") is CommMode.ALERT
        assert mode_for_trigger("ERS_MODE") is CommMode.ALERT
        assert mode_for_trigger("FASTEST_LAP") is CommMode.ALERT

    def test_brief_and_questions_are_analytical(self):
        assert mode_for_trigger("INITIAL_BRIEF") is CommMode.ANALYTICAL
        assert mode_for_trigger("DRIVER_Q") is CommMode.ANALYTICAL
        assert mode_for_trigger("STATUS") is CommMode.ANALYTICAL

    def test_unknown_defaults_analytical(self):
        assert mode_for_trigger(None) is CommMode.ANALYTICAL
        assert mode_for_trigger("something_new") is CommMode.ANALYTICAL


class TestInstructions:
    def test_command_tells_gpt_to_order(self):
        text = instruction_for(CommMode.COMMAND)
        assert "COMMAND" in text
        assert "12 words" in text

    def test_command_uses_fewer_tokens(self):
        assert max_tokens_for(CommMode.COMMAND) < max_tokens_for(CommMode.ALERT)
        assert max_tokens_for(CommMode.ALERT) < max_tokens_for(CommMode.ANALYTICAL)


class TestPromptCarriesMode:
    def test_user_message_includes_mode_and_memory(self):
        d = StrategyDecision(action=Action.PIT_NOW, rationale="Cliff.", compound="Hard")
        msg = build_user_message(
            "Box box",
            make_state(),
            d,
            comm_mode=CommMode.COMMAND,
            memory_block="[RACE MEMORY] Last stint: Medium lasted 18 laps.",
        )
        content = msg["content"]
        assert "COMMUNICATION MODE: COMMAND" in content
        assert "Last stint: Medium lasted 18 laps" in content
        assert "authoritative" in content.lower()

    def test_system_mentions_modes(self):
        text = SYSTEM_MESSAGE["content"]
        assert "COMMAND" in text
        assert "RACE MEMORY" in text
