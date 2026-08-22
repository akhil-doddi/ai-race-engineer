"""
Adaptive radio tone.

The planner still decides WHAT. This module only picks HOW LONG and HOW SHARP
the sentence is. GPT never chooses the mode.
"""

from __future__ import annotations

from enum import Enum


class CommMode(str, Enum):
    ANALYTICAL = "ANALYTICAL"  # calm, up to two sentences with the reason
    ALERT = "ALERT"            # 1–2 sentence warning
    COMMAND = "COMMAND"        # short order, lead with the verb


# Box / restart / chequered — the driver needs an order, not a paragraph.
_COMMAND = {
    "PIT_NOW",
    "SC_OPPORTUNITY",
    "VSC_OPPORTUNITY",
    "DRIVER_BOX",
    "CHEQUERED",
    "FINISH_RACE",
}

# Something changed; say it once, keep it short.
_ALERT = {
    "PIT_APPROACHING",
    "SC_STAY",
    "VSC_STAY",
    "FUEL_SAVE",
    "POSITION_LOST",
    "ERS_MODE",
    "FASTEST_LAP",
    "PUSH_MODE",
    "ENDGAME_MANAGE",
    "PLAN_CHANGED",
    "DRIVER_PUSH",
    "DRIVER_HARVEST",
    "DRIVER_DEPLOY",
    "DRIVER_ATTACK",
    "DRIVER_DEFEND",
    "DRIVER_FUEL_SAVE",
    "DRIVER_CONSERVE",
}


def mode_for_trigger(trigger: str | None) -> CommMode:
    t = (trigger or "").upper()
    if t in _COMMAND:
        return CommMode.COMMAND
    if t in _ALERT:
        return CommMode.ALERT
    return CommMode.ANALYTICAL


def instruction_for(mode: CommMode) -> str:
    if mode is CommMode.COMMAND:
        return (
            "[COMMUNICATION MODE: COMMAND] One short order. Lead with the action "
            "('Box box box', 'Stay out', 'Push'). Max 12 words. No history lecture."
        )
    if mode is CommMode.ALERT:
        return (
            "[COMMUNICATION MODE: ALERT] One or two sentences. What is happening "
            "and what to do. Do not recap the whole stint."
        )
    return (
        "[COMMUNICATION MODE: ANALYTICAL] Up to two sentences. You may include "
        "the reason. Still radio, not a briefing."
    )


def max_tokens_for(mode: CommMode) -> int:
    if mode is CommMode.COMMAND:
        return 40
    if mode is CommMode.ALERT:
        return 70
    return 120
