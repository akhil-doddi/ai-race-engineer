"""
Driver intent router.

Commands never go through GPT for the decision. GPT may still phrase the
acknowledgement. Questions and open radio are forwarded to the LLM with
the current plan attached so it cannot invent a new strategy.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum


class IntentKind(str, Enum):
    COMMAND = "COMMAND"
    QUESTION = "QUESTION"
    RADIO = "RADIO"


class Command(str, Enum):
    BOX = "BOX"
    STAY_OUT = "STAY_OUT"
    PUSH = "PUSH"
    CONSERVE = "CONSERVE"
    FUEL_SAVE = "FUEL_SAVE"
    DEFEND = "DEFEND"
    ATTACK = "ATTACK"
    HARVEST = "HARVEST"
    DEPLOY = "DEPLOY"
    STATUS = "STATUS"


@dataclass
class Intent:
    kind: IntentKind
    command: Command | None
    raw: str
    reply_hint: str = ""


_COMMANDS: list[tuple[re.Pattern, Command, str]] = [
    (re.compile(r"\b(stay out|no box|don'?t (box|pit)|do not (box|pit)|hold position)\b", re.I),
     Command.STAY_OUT, "Staying out. Plan holds."),
    (re.compile(r"\b(box(ing)?|pit(ting)?|boxed|pitted)\b", re.I),
     Command.BOX, "Confirming, box this lap."),
    (re.compile(r"\b(push|go now|attack now)\b", re.I),
     Command.PUSH, "Push. Use the tyres."),
    (re.compile(r"\b(save (the )?(tyres|tires)|conserve|look after (the )?tyres)\b", re.I),
     Command.CONSERVE, "Conserve. Long stint."),
    (re.compile(r"\b(fuel save|lift and coast|save fuel)\b", re.I),
     Command.FUEL_SAVE, "Fuel save, lift and coast."),
    (re.compile(r"\b(defend|cover (him|them)|don't fight)\b", re.I),
     Command.DEFEND, "Defend. Don't take the risk."),
    (re.compile(r"\b(attack|overtake|have a go)\b", re.I),
     Command.ATTACK, "Attack when you're in range."),
    (re.compile(r"\b(harvest|charge (the )?(battery|ers)|save ers|ers harvest)\b", re.I),
     Command.HARVEST, "Harvest. Charge the battery."),
    (re.compile(r"\b(deploy|use (the )?(battery|ers)|ers deploy)\b", re.I),
     Command.DEPLOY, "Deploy. Use the battery."),
    (re.compile(r"\b(status|how are we|sitrep|update)\b", re.I),
     Command.STATUS, ""),
]

_QUESTION = re.compile(
    r"\b(what|how|can i|should i|is the|are the|where's|where is|who|when|"
    r"gap|tyres?|tires|fuel|ers|weather|rain|cliff|undercut|overcut)\b",
    re.I,
)


def parse_intent(text: str) -> Intent:
    raw = (text or "").strip()
    if not raw:
        return Intent(kind=IntentKind.RADIO, command=None, raw=raw)

    for pattern, command, hint in _COMMANDS:
        if pattern.search(raw):
            # "should I box?" is a question, not a command.
            if command == Command.BOX and re.search(r"\b(should|can|do i)\b", raw, re.I):
                return Intent(kind=IntentKind.QUESTION, command=None, raw=raw)
            if command in (Command.HARVEST, Command.DEPLOY) and re.search(r"\b(should|can|do i)\b", raw, re.I):
                return Intent(kind=IntentKind.QUESTION, command=None, raw=raw)
            if command == Command.STATUS:
                return Intent(kind=IntentKind.QUESTION, command=Command.STATUS, raw=raw)
            return Intent(
                kind=IntentKind.COMMAND, command=command, raw=raw, reply_hint=hint,
            )

    if raw.endswith("?") or _QUESTION.search(raw):
        return Intent(kind=IntentKind.QUESTION, command=None, raw=raw)

    return Intent(kind=IntentKind.RADIO, command=None, raw=raw)
