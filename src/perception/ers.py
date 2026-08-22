"""
ERS deployment advisor.

Telemetry we actually have from F1 24 PacketCarStatusData:
  store J → % of 4 MJ
  ersDeployMode byte (0 none / 1 medium / 2 hotlap / 3 overtake)
  harvested this lap (MGU-K + MGU-H) and deployed this lap
  instant MGU-K power (W)
  rival store % from the same packet (all 22 cars)

Advice is harvest / balanced / deploy / overtake / dump.
If the driver is already in that UDP mode, we stay silent — unless MGU-K
watts say they are still deploying while we asked for harvest.
No store in the snapshot (FastF1) → no advice. We do not invent a battery.
"""

from __future__ import annotations

from src.models.constants import (
    ERS_ADVICE_TO_UDP,
    ERS_ATTACK_GAP_S,
    ERS_CAPACITY_J,
    ERS_CRITICAL_PCT,
    ERS_DEFEND_GAP_S,
    ERS_DEPLOY_ENDGAME_LAPS,
    ERS_DEPLOY_MIN_PCT,
    ERS_DEPLOY_MODE_MAP,
    ERS_DUMP_LAPS,
    ERS_MGUK_DEPLOY_W,
    ERS_OVERTAKE_MIN_PCT,
    ERS_RIVAL_BATTERY_ADVANTAGE_PCT,
    ERS_TREND_MIN_J,
)
from src.models.decisions import ErsAdvice, ErsMode, RaceMode
from src.models.race_state import RaceState
from src.perception.rivals import RivalPicture


def ers_trend(state: RaceState) -> str:
    """charging / draining / mixed / unknown from this-lap harvest vs deploy.

    This-lap joules are cumulative at up to 60 Hz. Early in the lap a 5 kJ vs
    20 kJ ratio looks like 'draining' and is noise. Stay unknown until the
    combined energy is at least ERS_TREND_MIN_J (~5% of a 4 MJ store).
    """
    harvested = state.car.ers_harvested_j
    deployed = state.car.ers_deployed_j
    if harvested is None or deployed is None:
        return "unknown"
    if harvested + deployed < ERS_TREND_MIN_J:
        return "unknown"
    if harvested > deployed * 1.25:
        return "charging"
    if deployed > harvested * 1.25:
        return "draining"
    return "mixed"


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
    trend = ers_trend(state)

    if state.track.safety_car:
        return _advice(
            state, ErsMode.HARVEST, pct, trend,
            f"Safety car — harvest for the restart ({pct:.0f}%).",
            "Harvest. Charge for the restart.",
        )

    if remaining <= ERS_DUMP_LAPS and pct >= 8:
        return _advice(
            state, ErsMode.DUMP, pct, trend,
            f"Last {remaining} laps, {pct:.0f}% in the battery — use it.",
            "Use the battery. Don't take it home.",
        )

    if remaining <= ERS_DEPLOY_ENDGAME_LAPS and pct >= 25:
        return _advice(
            state, ErsMode.DEPLOY, pct, trend,
            f"{remaining} to go, {pct:.0f}% ERS — deploy it.",
            "Deploy. Don't take it home.",
        )

    if pct < ERS_CRITICAL_PCT:
        if fight_behind and 0 < gap_b <= 0.5 and pct >= 6:
            return _advice(
                state, ErsMode.OVERTAKE, pct, trend,
                f"ERS {pct:.0f}% but car behind {gap_b:.1f}s — cover him once, then harvest.",
                "Cover him. Then harvest.",
            )
        extra = _drain_note(trend, state)
        return _advice(
            state, ErsMode.HARVEST, pct, trend,
            f"ERS {pct:.0f}% — harvest, no deploy.{extra}",
            "ERS low, harvest.",
        )

    if fight_ahead and pct >= ERS_OVERTAKE_MIN_PCT:
        target_pct = _target_store(state, picture)
        if (
            target_pct is not None
            and target_pct >= pct + ERS_RIVAL_BATTERY_ADVANTAGE_PCT
        ):
            return _advice(
                state, ErsMode.DEPLOY, pct, trend,
                f"Car ahead {gap_a:.1f}s has {target_pct:.0f}% ERS vs our {pct:.0f}% "
                f"— deploy, don't dump the rest of the store.",
                "Deploy. He has more battery.",
            )
        return _advice(
            state, ErsMode.OVERTAKE, pct, trend,
            f"Car ahead {gap_a:.1f}s, ERS {pct:.0f}% — overtake mode.",
            "Overtake mode. Use the battery.",
        )
    if fight_ahead and pct >= ERS_DEPLOY_MIN_PCT:
        return _advice(
            state, ErsMode.DEPLOY, pct, trend,
            f"Car ahead {gap_a:.1f}s, ERS {pct:.0f}% — deploy, not full overtake.",
            "Deploy. Stay with him.",
        )

    if fight_behind and pct >= 20:
        return _advice(
            state, ErsMode.DEPLOY, pct, trend,
            f"Car behind {gap_b:.1f}s — deploy to cover DRS.",
            "Deploy. Cover the car behind.",
        )

    if state.tyres.age_laps <= 1 and pct >= 20 and remaining > 8:
        return _advice(
            state, ErsMode.DEPLOY, pct, trend,
            "Out-lap — deploy for the undercut.",
            "Deploy on the out-lap.",
        )

    if race_mode == RaceMode.FUEL_SAVE:
        return _advice(
            state, ErsMode.HARVEST, pct, trend,
            "Fuel save — harvest, no extra deploy.",
            "Harvest. Fuel save.",
        )

    if not fight_ahead and not fight_behind and pct < 40 and remaining > 8:
        extra = _drain_note(trend, state)
        return _advice(
            state, ErsMode.HARVEST, pct, trend,
            f"ERS {pct:.0f}% — harvest for the next fight.{extra}",
            "Harvest. Bank it for later.",
        )

    return _advice(
        state, ErsMode.BALANCED, pct, trend,
        f"ERS {pct:.0f}% — balanced.",
        "ERS balanced.",
    )


def _drain_note(trend: str, state: RaceState) -> str:
    if trend != "draining":
        return ""
    deployed = state.car.ers_deployed_j or 0.0
    return f" Currently draining {deployed / ERS_CAPACITY_J * 100:.0f}% of a full store this lap."


def _target_store(state: RaceState, picture: RivalPicture | None) -> float | None:
    if picture and picture.target and picture.target.ers_percent is not None:
        return picture.target.ers_percent
    ahead = state.car_ahead
    if ahead is not None and ahead.ers_percent is not None:
        return ahead.ers_percent
    return None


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


def _advice(
    state: RaceState,
    mode: ErsMode,
    pct: float,
    trend: str,
    rationale: str,
    radio: str,
) -> ErsAdvice:
    current = state.car.ers_deploy_mode
    if current is not None:
        try:
            current = int(current)
        except (TypeError, ValueError):
            current = None
    wanted = ERS_ADVICE_TO_UDP[mode.value]
    already = current is not None and current == wanted
    # Mode 0 = none is our harvest mapping, but the byte is not harvest.
    # Instant MGU-K watts > 60 kW means the driver is still deploying.
    if already and mode == ErsMode.HARVEST:
        mguk = state.car.ers_mguk_w
        if mguk is not None and mguk >= ERS_MGUK_DEPLOY_W:
            already = False
    if current is not None:
        label = ERS_DEPLOY_MODE_MAP.get(current, str(current))
        rationale = f"{rationale} Driver is on {label}."
    return ErsAdvice(
        mode=mode,
        rationale=rationale,
        store_pct=pct,
        radio_line=radio,
        current_udp_mode=current,
        trend=trend,
        already_in_mode=already,
    )
