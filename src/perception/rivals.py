"""
Rival classification: target, threat, undercut/overcut candidates, traffic.

A second of tyre pace is worthless if the stop drops us into a train.
"""

from __future__ import annotations

from dataclasses import dataclass

from src.models.race_state import RaceState, RivalState


@dataclass
class RivalPicture:
    target: RivalState | None          # car we can attack
    threat: RivalState | None          # car that can attack us
    undercut_target: RivalState | None # ahead, older tyres, we can jump them
    overcut_target: RivalState | None  # ahead, likely to pit soon, we stay
    cars_in_pit_window: int            # rivals within pit-loss of us (behind)
    traffic_on_outlap: int             # estimated cars we rejoin among
    clean_air_ahead: bool


def classify(state: RaceState, pit_loss_s: float) -> RivalPicture:
    ahead = [r for r in state.rivals if r.is_ahead]
    behind = [r for r in state.rivals if r.is_behind]

    target = None
    if ahead:
        closest = max(ahead, key=lambda r: r.gap_to_us)
        if abs(closest.gap_to_us) <= 4.0:
            target = closest

    threat = None
    if behind:
        closest_b = min(behind, key=lambda r: r.gap_to_us)
        if closest_b.gap_to_us <= 3.0:
            threat = closest_b

    undercut_target = None
    our_age = state.tyres.age_laps
    undercut_candidates = [
        r for r in ahead
        if r.tyre_age is not None
        and r.tyre_age >= our_age + 4
        and 0 < abs(r.gap_to_us) < pit_loss_s
    ]
    if undercut_candidates:
        undercut_target = max(undercut_candidates, key=lambda r: r.gap_to_us)

    overcut_target = None
    if target and target.tyre_age is not None and target.tyre_age >= 18:
        overcut_target = target

    cars_in_window = sum(1 for r in behind if 0 < r.gap_to_us <= pit_loss_s)
    # Out-lap traffic: cars currently ahead that we will fall behind after the stop.
    traffic = sum(1 for r in ahead if 0 < abs(r.gap_to_us) <= pit_loss_s)
    clean = traffic == 0 and (state.gap_ahead <= 0 or state.gap_ahead > 3.0)

    return RivalPicture(
        target=target,
        threat=threat,
        undercut_target=undercut_target,
        overcut_target=overcut_target,
        cars_in_pit_window=cars_in_window,
        traffic_on_outlap=traffic,
        clean_air_ahead=clean,
    )
