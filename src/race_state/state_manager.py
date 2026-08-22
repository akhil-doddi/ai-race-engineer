"""
Normalise a raw telemetry snapshot into a typed RaceState.

Sources may attach extra keys (rivals, weather, pit_status, tyre temps).
Missing keys get safe defaults — strategy never sees a KeyError.
"""

from __future__ import annotations

from src.models.constants import DEFAULT_PIT_LOSS_S, TRACK_PIT_LOSS_S
from src.models.race_state import (
    CarState, RaceState, RivalState, TrackState, TyreState, WeatherState,
)


def _parse_lap_seconds(text: str | None) -> float | None:
    if not text:
        return None
    try:
        mins, secs = str(text).split(":")
        return int(mins) * 60 + float(secs)
    except (ValueError, AttributeError):
        return None


def _pit_loss_for_track(name: str | None) -> float:
    if not name:
        return DEFAULT_PIT_LOSS_S
    key = name.strip().lower()
    if key in TRACK_PIT_LOSS_S:
        return TRACK_PIT_LOSS_S[key]
    for fragment, loss in TRACK_PIT_LOSS_S.items():
        if fragment in key:
            return loss
    return DEFAULT_PIT_LOSS_S


def _rivals_from_raw(raw: dict, our_position: int) -> list[RivalState]:
    rivals: list[RivalState] = []
    for item in raw.get("rivals") or []:
        if not isinstance(item, dict):
            continue
        pos = int(item.get("position") or 0)
        if pos <= 0 or pos == our_position:
            continue
        gap = item.get("gap_to_us")
        if gap is None:
            # Infer sign from position.
            gap_abs = float(item.get("gap") or item.get("gap_ahead") or 0.0)
            gap = -abs(gap_abs) if pos < our_position else abs(gap_abs)
        rivals.append(RivalState(
            position=pos,
            gap_to_us=float(gap),
            compound=item.get("compound") or item.get("tire_compound"),
            tyre_age=item.get("tyre_age") if item.get("tyre_age") is not None
                     else item.get("tire_age_laps"),
            last_lap_seconds=item.get("last_lap_seconds"),
            num_pit_stops=item.get("num_pit_stops"),
            in_pits=bool(item.get("in_pits", False)),
            driver=item.get("driver"),
            ers_percent=_opt_float(item.get("ers_percent")),
        ))
    # If the source only gave us gap_ahead / gap_behind, synthesise two rivals.
    if not rivals:
        gap_a = float(raw.get("gap_ahead") or 0.0)
        gap_b = float(raw.get("gap_behind") or 0.0)
        if our_position > 1 and gap_a > 0:
            rivals.append(RivalState(
                position=our_position - 1,
                gap_to_us=-gap_a,
                compound=raw.get("ahead_compound"),
                tyre_age=raw.get("ahead_tyre_age"),
                ers_percent=_opt_float(raw.get("ahead_ers_percent")),
            ))
        if gap_b > 0:
            rivals.append(RivalState(
                position=our_position + 1,
                gap_to_us=gap_b,
                compound=raw.get("behind_compound"),
                tyre_age=raw.get("behind_tyre_age"),
                ers_percent=_opt_float(raw.get("behind_ers_percent")),
            ))
    return rivals


def build_race_state(raw: dict) -> RaceState:
    """
    Transform a raw telemetry snapshot into RaceState.

    Also usable as a dict (`state["lap"]`) for legacy callers.
    """
    if isinstance(raw, RaceState):
        return raw

    position = int(raw.get("position", 10) or 10)
    compound = str(raw.get("tire_compound", "Medium") or "Medium")
    life = float(raw.get("tire_wear", 100.0) or 0.0)
    # Per-corner wear is accumulated (0=new). Life remaining is 100-avg.
    wear_fl = float(raw.get("wear_fl", 0.0) or 0.0)
    wear_fr = float(raw.get("wear_fr", 0.0) or 0.0)
    wear_rl = float(raw.get("wear_rl", 0.0) or 0.0)
    wear_rr = float(raw.get("wear_rr", 0.0) or 0.0)

    track_name = raw.get("track_name")
    last_lap = str(raw.get("last_lap_time", "1:32.000"))

    weather_cond = str(raw.get("weather", "clear") or "clear")
    raining = bool(raw.get("raining", False)) or weather_cond in (
        "light_rain", "heavy_rain", "storm",
    )

    state = RaceState(
        lap=int(raw.get("lap", 1) or 1),
        total_laps=int(raw.get("total_laps", 50) or 50),
        laps_remaining=int(raw.get("laps_remaining", 49) or 0),
        last_lap_time=last_lap,
        last_lap_seconds=raw.get("last_lap_seconds") or _parse_lap_seconds(last_lap),
        best_lap_time=str(raw.get("best_lap_time", "1:32.000")),
        lap_delta=str(raw.get("lap_delta", "+0.000")),
        fuel_kg=float(raw.get("fuel", 100.0) or 0.0),
        fuel_per_lap=float(raw.get("fuel_per_lap", 2.0) or 2.0),
        session_fastest_lap=raw.get("session_fastest_lap"),
        pit_this_lap=bool(raw.get("pit_this_lap", False)),
        source=str(raw.get("source", "unknown")),
        gap_ahead=float(raw.get("gap_ahead", 0.0) or 0.0),
        gap_behind=float(raw.get("gap_behind", 0.0) or 0.0),
        tyres=TyreState(
            compound=compound,
            life_remaining=life,
            age_laps=int(raw.get("tire_age_laps", 0) or 0),
            wear_fl=wear_fl,
            wear_fr=wear_fr,
            wear_rl=wear_rl,
            wear_rr=wear_rr,
            temp_surface_avg=_opt_float(raw.get("tyre_temps") or raw.get("temp_surface_avg")),
            temp_inner_avg=_opt_float(raw.get("temp_inner_avg")),
        ),
        car=CarState(
            position=position,
            speed=int(raw.get("speed", 0) or 0),
            gear=int(raw.get("gear", 1) or 1),
            drs=bool(raw.get("drs", False)),
            drs_allowed=bool(raw.get("drs_allowed", False)),
            ers_percent=_opt_float(raw.get("ers_percent")),
            ers_deploy_mode=raw.get("ers_deploy_mode"),
            ers_harvested_j=_opt_float(raw.get("ers_harvested_j")),
            ers_deployed_j=_opt_float(raw.get("ers_deployed_j")),
            ers_mguk_w=_opt_float(raw.get("ers_mguk_w")),
            pit_status=int(raw.get("pit_status", 0) or 0),
            num_pit_stops=int(raw.get("num_pit_stops", 0) or 0),
            fuel_mix=raw.get("fuel_mix"),
        ),
        weather=WeatherState(
            condition=weather_cond,
            track_temp=_opt_float(raw.get("track_temp")),
            air_temp=_opt_float(raw.get("air_temp")),
            raining=raining,
            forecast=raw.get("weather_forecast"),
        ),
        track=TrackState(
            status=str(raw.get("track_status", "green") or "green"),
            pit_loss_seconds=float(
                raw.get("pit_loss_seconds") or _pit_loss_for_track(track_name)
            ),
            name=track_name,
        ),
        rivals=_rivals_from_raw(raw, position),
    )
    return state


def _opt_float(value) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None
