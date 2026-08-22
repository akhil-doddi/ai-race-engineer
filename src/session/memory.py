"""
In-session race memory.

JSONL is the durable log. This object is the compact recap the radio is
allowed to mention — last stint length, pits, position swing. No database.
No invented history from other races.
"""

from __future__ import annotations

from src.models.decisions import StrategyDecision
from src.models.race_state import RaceState


class RaceMemory:
    def __init__(self) -> None:
        self.pit_stops: list[dict] = []
        self.stints: list[dict] = []
        self.radio_log: list[dict] = []
        self._pos: dict[int, int] = {}
        self._current: dict | None = None
        self._last_lap = -1
        self._last_age: int | None = None
        self._last_pit_lap = -1

    def observe(self, state: RaceState, decision: StrategyDecision | None = None) -> None:
        lap = state.lap
        if lap != self._last_lap:
            self._pos[lap] = state.position
            self._last_lap = lap
            if len(self._pos) > 80:
                for key in sorted(self._pos)[:-80]:
                    del self._pos[key]

        if self._current is None:
            self._current = {
                "start_lap": lap,
                "compound": state.tyres.compound,
                "start_position": state.position,
            }

        pitted = bool(state.pit_this_lap) or (
            self._last_age is not None
            and state.tyres.age_laps < self._last_age
            and state.tyres.age_laps <= 1
        )
        if pitted and lap != self._last_pit_lap and self._current is not None:
            self._last_pit_lap = lap
            self._close_stint(lap, state, decision)
            self._current = {
                "start_lap": lap,
                "compound": state.tyres.compound,
                "start_position": state.position,
            }
        self._last_age = state.tyres.age_laps

    def note_radio(
        self,
        trigger: str,
        state: RaceState,
        decision: StrategyDecision | None = None,
    ) -> None:
        self.radio_log.append({
            "lap": state.lap,
            "trigger": trigger,
            "action": decision.action.value if decision else None,
        })
        self.radio_log = self.radio_log[-12:]

    def _close_stint(
        self,
        lap: int,
        state: RaceState,
        decision: StrategyDecision | None,
    ) -> None:
        stint = self._current
        if not stint:
            return
        length = max(0, lap - int(stint["start_lap"]))
        reason = decision.rationale if decision else None
        rec = {
            **stint,
            "end_lap": lap,
            "length_laps": length,
            "onto": state.tyres.compound,
            "reason": reason,
        }
        self.stints.append(rec)
        self.pit_stops.append({
            "lap": lap,
            "off": stint["compound"],
            "onto": state.tyres.compound,
            "stint_laps": length,
            "reason": reason,
        })

    def radio_block(self) -> str:
        """Compact facts for GPT. Empty string until something has happened."""
        if not self.stints and self._current is None and not self._pos:
            return ""
        lines = ["[RACE MEMORY — this session only. Do not invent other races.]"]
        if self.pit_stops:
            pits = "; ".join(
                f"L{p['lap']} {p['off']}→{p['onto']} ({p['stint_laps']} lap stint)"
                for p in self.pit_stops[-4:]
            )
            lines.append(f"Pits: {pits}")
        if self.stints:
            last = self.stints[-1]
            lines.append(
                f"Last stint: {last['compound']} lasted {last['length_laps']} laps "
                f"(in L{last['start_lap']}, boxed L{last['end_lap']})."
            )
        if self._current is not None:
            lines.append(
                f"This stint: {self._current['compound']} since L{self._current['start_lap']}."
            )
        if self._pos:
            first_lap = min(self._pos)
            last_lap = max(self._pos)
            lines.append(
                f"Position: started P{self._pos[first_lap]}, now P{self._pos[last_lap]}, "
                f"best P{min(self._pos.values())}."
            )
        return "\n".join(lines)
