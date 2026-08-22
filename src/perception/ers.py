"""
ERS deployment advisor.

The UDP stream gives us store % and the current deploy-mode byte.
This module answers: harvest, balanced, deploy, overtake, or dump.

No data → no advice. FastF1 has no ERS; we do not invent a battery.
"""

from __future__ import annotations

from src.models.constants import (
    ERS_ATTACK_GAP_S,
    ERS_CRITICAL_PCT,
    ERS_DEFEND_GAP_S,
    ERS_DEPLOY_ENDGAME_LAPS,
    ERS_DEPLOY_MIN_PCT,
    ERS_DUMP_LAPS,
    ERS_OVERTAKE_MIN_PCT,
)
from src.models.decisions import ErsAdvice, ErsMode, RaceMode
from src.models.race_state import RaceState
from src.perception.rivals import RivalPicture


def advise_ers(
    state: RaceState,
    picture: RivalPicture | None = None,
    race_mode: RaceMode = RaceMode.NOMINAL,
) -> ErsAdvice | None:
    """
    Priority: SC harvest → last-laps dump → critical harvest →
    attack → defend → out-lap deploy → fuel-save harvest → bank → balanced.
    """
    pct = state.car.ers_percent
    if pct is None:
        return None

    remaining = state.laps_remaining
    gap_a = state.gap_ahead
    gap_b = state.gap_behind
    fight_ahead = _fight_ahead(state, picture, gap_a)
    fight_behind = _fight_behind(state, picture, gap_b)

    if state.track.safety_car:
        return _advice(
            ErsMode.HARVEST, pct,
            f"Safety car — harvest for the restart ({pct:.0f}%).",
            "Harvest. Charge for the restart.",
        )

    if remaining <= ERS_DUMP_LAPS and pct >= 8:
        return _advice(
            ErsMode.DUMP, pct,
            f"Last {remaining} laps, {pct:.0f}% in the battery — use it.",
            "Use the battery. Don't take it home.",
        )

    if remaining <= ERS_DEPLOY_ENDGAME_LAPS and pct >= 25:
        return _advice(
            ErsMode.DEPLOY, pct,
            f"{remaining} to go, {pct:.0f}% ERS — deploy it.",
            "Deploy. Don't take it home.",
        )

    if pct < ERS_CRITICAL_PCT:
        if fight_behind and 0 < gap_b <= 0.5 and pct >= 6:
            return _advice(
                ErsMode.OVERTAKE, pct,
                f"ERS {pct:.0f}% but car behind {gap_b:.1f}s — cover him once, then harvest.",
                "Cover him. Then harvest.",
            )
        return _advice(
            ErsMode.HARVEST, pct,
            f"ERS {pct:.0f}% — harvest, no deploy.",
            "ERS low, harvest.",
        )

    if fight_ahead and pct >= ERS_OVERTAKE_MIN_PCT:
        return _advice(
            ErsMode.OVERTAKE, pct,
            f"Car ahead {gap_a:.1f}s, ERS {pct:.0f}% — overtake mode.",
            "Overtake mode. Use the battery.",
        )
    if fight_ahead and pct >= ERS_DEPLOY_MIN_PCT:
        return _advice(
            ErsMode.DEPLOY, pct,
            f"Car ahead {gap_a:.1f}s, ERS {pct:.0f}% — deploy, not full overtake.",
            "Deploy. Stay with him.",
        )

    if fight_behind and pct >= 20:
        return _advice(
            ErsMode.DEPLOY, pct,
            f"Car behind {gap_b:.1f}s — deploy to cover DRS.",
            "Deploy. Cover the car behind.",
        )

    if state.tyres.age_laps <= 1 and pct >= 20 and remaining > 8:
        return _advice(
            ErsMode.DEPLOY, pct,
            "Out-lap — deploy for the undercut.",
            "Deploy on the out-lap.",
        )

    if race_mode == RaceMode.FUEL_SAVE:
        return _advice(
            ErsMode.HARVEST, pct,
            "Fuel save — harvest, no extra deploy.",
            "Harvest. Fuel save.",
        )

    if not fight_ahead and not fight_behind and pct < 40 and remaining > 8:
        return _advice(
            ErsMode.HARVEST, pct,
            f"ERS {pct:.0f}% — harvest for the next fight.",
            "Harvest. Bank it for later.",
        )

    return _advice(
        ErsMode.BALANCED, pct,
        f"ERS {pct:.0f}% — balanced.",
        "ERS balanced.",
    )


def _fight_ahead(state: RaceState, picture: RivalPicture | None, gap_a: float) -> bool:
    if 0 < gap_a <= ERS_ATTACK_GAP_S and not state.leading:
        return True
    if picture and picture.target and abs(picture.target.gap_to_us) <= ERS_ATTACK_GAP_S:
        return True
    return False


def _fight_behind(state: RaceState, picture: RivalPicture | None, gap_b: float) -> bool:
    if 0 < gap_b <= ERS_DEFEND_GAP_S:
        return True
    if picture and picture.threat and picture.threat.gap_to_us <= ERS_DEFEND_GAP_S:
        return True
    return False


def _advice(mode: ErsMode, pct: float, rationale: str, radio: str) -> ErsAdvice:
    return ErsAdvice(mode=mode, rationale=rationale, store_pct=pct, radio_line=radio)
