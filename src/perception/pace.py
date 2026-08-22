"""
Pace opportunities that are not pit strategy.

Fastest lap: we only speak when telemetry actually has a session best
(FastF1 rolling grid, or UDP last-lap times from all 22 cars). Simulator
has no grid — session_fastest_lap stays None and we stay silent.
"""

from __future__ import annotations

from src.models.constants import (
    FASTEST_LAP_ENDGAME_LAPS,
    FASTEST_LAP_MAX_AGE,
    FASTEST_LAP_MIN_LIFE,
    FASTEST_LAP_WINDOW_S,
)


def fastest_lap_opportunity(state) -> bool:
    """True when the driver can take (or has just taken) session fastest."""
    session = state.get("session_fastest_lap")
    ours = state.get("last_lap_seconds")
    if session is None or ours is None:
        return False
    try:
        session_f = float(session)
        ours_f = float(ours)
    except (TypeError, ValueError):
        return False
    if session_f <= 0 or ours_f <= 0:
        return False
    if state.get("track_status") in ("safety_car", "virtual_safety_car"):
        return False
    remaining = int(state.get("laps_remaining") or 0)
    if remaining <= 0 or remaining > FASTEST_LAP_ENDGAME_LAPS:
        return False
    age = int(state.get("tire_age_laps") or 99)
    life = float(state.get("tire_wear") or 0.0)
    close = (ours_f - session_f) <= FASTEST_LAP_WINDOW_S
    fresh = age <= FASTEST_LAP_MAX_AGE and life >= FASTEST_LAP_MIN_LIFE
    return close or fresh
