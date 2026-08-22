"""Strategy plan, candidate actions, and the decision the radio must communicate."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class Action(str, Enum):
    STAY_OUT = "STAY_OUT"
    PIT_NOW = "PIT_NOW"
    PIT_WINDOW = "PIT_WINDOW"       # box in N laps, not this lap
    UNDERCUT = "UNDERCUT"
    OVERCUT = "OVERCUT"
    SC_PIT = "SC_PIT"
    SC_STAY = "SC_STAY"
    VSC_PIT = "VSC_PIT"
    VSC_STAY = "VSC_STAY"
    PUSH = "PUSH"
    CONSERVE = "CONSERVE"
    FUEL_SAVE = "FUEL_SAVE"
    DEFEND = "DEFEND"
    ATTACK = "ATTACK"
    HOLD = "HOLD"
    FINISH = "FINISH"


class RaceMode(str, Enum):
    ATTACK = "ATTACK"
    DEFEND = "DEFEND"
    CONSERVE = "CONSERVE"
    PUSH = "PUSH"
    FUEL_SAVE = "FUEL_SAVE"
    SURVIVE = "SURVIVE"
    NOMINAL = "NOMINAL"


class ErsMode(str, Enum):
    """What the driver should do with the battery. Not the UDP byte."""
    HARVEST = "HARVEST"
    BALANCED = "BALANCED"
    DEPLOY = "DEPLOY"
    OVERTAKE = "OVERTAKE"
    DUMP = "DUMP"


@dataclass
class ErsAdvice:
    mode: ErsMode
    rationale: str
    store_pct: float
    radio_line: str = ""
    current_udp_mode: int | None = None
    trend: str = "unknown"          # charging / draining / mixed / unknown
    already_in_mode: bool = False


@dataclass
class Candidate:
    action: Action
    expected_remaining_s: float
    compound: str | None = None
    pit_lap: int | None = None
    expected_position: int | None = None
    traffic_cost_s: float = 0.0
    pit_loss_s: float = 0.0
    rationale: str = ""
    score: float = 0.0


@dataclass
class StrategyPlan:
    """Living plan — updated every lap, not a one-shot lookup table."""
    planned_pit_lap: int | None = None
    planned_compound: str | None = None
    stop_count_target: int = 1
    mode: RaceMode = RaceMode.NOMINAL
    notes: str = ""


@dataclass
class StrategyDecision:
    action: Action
    rationale: str
    compound: str | None = None
    pit_lap: int | None = None
    confidence: float = 0.5
    mode: RaceMode = RaceMode.NOMINAL
    candidates: list[Candidate] = field(default_factory=list)
    target_car: str | None = None
    threat_car: str | None = None
    plan: StrategyPlan = field(default_factory=StrategyPlan)
    ers: ErsAdvice | None = None

    @property
    def is_box_call(self) -> bool:
        return self.action in (Action.PIT_NOW, Action.UNDERCUT, Action.SC_PIT, Action.VSC_PIT)

    @property
    def is_stay(self) -> bool:
        return self.action in (
            Action.STAY_OUT, Action.OVERCUT, Action.SC_STAY, Action.VSC_STAY, Action.FINISH,
        )


@dataclass
class RaceEvent:
    """Perception output: what is happening, not what we should do."""
    urgency: str = "green"          # green / yellow / red
    should_pit: bool = False        # legacy flag; planner is authoritative
    reason: str = ""
    laps_left_on_tyre: int = 0
    fuel_laps_remaining: float = 99.0
    safety_car: bool = False
    race_phase: str = "mid"
    endgame_override: bool = False
    deg_trend: str = "unknown"      # stable / increasing / cliff
    deg_s_per_lap: float = 0.0

    def to_dict(self) -> dict:
        return {
            "urgency": self.urgency,
            "should_pit": self.should_pit,
            "reason": self.reason,
            "laps_left_on_tyre": self.laps_left_on_tyre,
            "fuel_laps_remaining": self.fuel_laps_remaining,
            "safety_car": self.safety_car,
            "race_phase": self.race_phase,
            "endgame_override": self.endgame_override,
            "deg_trend": self.deg_trend,
            "deg_s_per_lap": self.deg_s_per_lap,
        }

    def get(self, key: str, default=None):
        return self.to_dict().get(key, default)

    def __getitem__(self, key: str):
        return self.to_dict()[key]
