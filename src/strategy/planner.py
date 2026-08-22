"""
Dynamic strategy planner.

PERCEPTION tells us what is happening.
This module answers: what should we do, and why.

It compares candidate actions by estimating remaining race time, not by
looking up "Medium = 25 laps". Priors are used only when the stint has not
produced enough pace samples yet.
"""

from __future__ import annotations

import logging

from src.models.constants import (
    COMPOUND_MAX_LAPS,
    DEFAULT_PIT_LOSS_S,
    ENDGAME_CRITICAL_TYRE,
    ENDGAME_LAP_THRESHOLD,
    NEXT_COMPOUND,
    SC_MIN_TYRE_AGE,
    SC_PIT_LOSS_FACTOR,
    VSC_PIT_LOSS_FACTOR,
)
from src.models.decisions import (
    Action, Candidate, RaceMode, StrategyDecision, StrategyPlan,
)
from src.models.race_state import RaceState
from src.perception.degradation import DegEstimate
from src.perception.ers import advise_ers
from src.perception.rivals import RivalPicture, classify

log = logging.getLogger("race_engineer.planner")


def effective_pit_loss(state: RaceState) -> float:
    base = state.track.pit_loss_seconds or DEFAULT_PIT_LOSS_S
    if state.track.is_full_sc:
        return base * SC_PIT_LOSS_FACTOR
    if state.track.is_vsc:
        return base * VSC_PIT_LOSS_FACTOR
    return base


def pick_next_compound(state: RaceState) -> str:
    """Pick the next set from remaining distance + weather, not a fixed rotation."""
    if state.weather.condition in ("heavy_rain", "storm"):
        return "Wet"
    if state.weather.intermediate_window:
        return "Inter"
    remaining = state.laps_remaining
    current = state.tyres.compound
    if remaining <= 12:
        return "Soft" if current != "Soft" else "Medium"
    if remaining <= 28:
        return "Medium" if current != "Medium" else ("Soft" if remaining <= 18 else "Hard")
    return NEXT_COMPOUND.get(current, "Hard")


def _remaining_time_on_set(
    state: RaceState,
    deg: DegEstimate,
    laps: int,
    start_age: int,
    compound: str,
) -> float:
    if laps <= 0:
        return 0.0
    base = state.last_lap_seconds or 92.0
    # Strip current tyre penalty so we can re-apply at each future age.
    current_pen = deg.penalty_at_age(max(state.tyres.age_laps, 0), state.tyres.compound)
    clean_base = base - current_pen
    total = 0.0
    for i in range(laps):
        total += clean_base + deg.penalty_at_age(start_age + i, compound)
    return total


def _traffic_cost(picture: RivalPicture) -> float:
    # Rejoining into a pack: ~1.4s per car we have to pass or sit behind.
    return picture.traffic_on_outlap * 1.4


class StrategyPlanner:
    def __init__(self) -> None:
        self.plan = StrategyPlan()
        self._last_action: Action = Action.HOLD
        self._sc_evaluated = False
        self._vsc_evaluated = False

    def reset_stint(self) -> None:
        self.plan.planned_pit_lap = None
        self.plan.planned_compound = None
        self._last_action = Action.HOLD

    def reset_sc_flags(self) -> None:
        self._sc_evaluated = False
        self._vsc_evaluated = False

    def evaluate(
        self,
        state: RaceState,
        deg: DegEstimate,
        picture: RivalPicture | None = None,
    ) -> StrategyDecision:
        picture = picture or classify(state, effective_pit_loss(state))
        pit_loss = effective_pit_loss(state)
        next_cpd = pick_next_compound(state)
        remaining = state.laps_remaining
        age = state.tyres.age_laps

        if not state.track.safety_car:
            self.reset_sc_flags()

        candidates: list[Candidate] = []

        # --- Weather: slicks in rain / wets in dry is a pit, not a debate --
        weather_call = self._weather_decision(state, deg, picture, pit_loss, next_cpd)
        if weather_call is not None:
            return weather_call

        # --- Endgame: track position unless the tyre is actually dead ------
        if remaining <= ENDGAME_LAP_THRESHOLD and state.tyres.life_remaining >= ENDGAME_CRITICAL_TYRE \
                and not state.track.safety_car:
            stay = self._stay_candidate(state, deg, remaining)
            stay.rationale = (
                f"Endgame ({remaining} laps). Track position beats a {pit_loss:.1f}s stop "
                f"on {state.tyres.compound}s still at {state.tyres.life_remaining:.0f}%."
            )
            stay.score = 100.0
            self.plan.mode = RaceMode.SURVIVE
            self.plan.planned_pit_lap = None
            return self._finish(StrategyDecision(
                action=Action.FINISH,
                rationale=stay.rationale,
                confidence=0.85,
                mode=RaceMode.SURVIVE,
                candidates=[stay],
                plan=self.plan,
                target_car=_label(picture.target),
                threat_car=_label(picture.threat),
            ), state, picture)

        # --- Safety car / VSC: evaluate PIT vs STAY, do not auto-box ------
        if state.track.is_full_sc:
            return self._sc_decision(state, deg, picture, pit_loss, next_cpd, is_vsc=False)
        if state.track.is_vsc:
            return self._sc_decision(state, deg, picture, pit_loss, next_cpd, is_vsc=True)

        # --- Green flag candidates ----------------------------------------
        stay = self._stay_candidate(state, deg, remaining)
        candidates.append(stay)

        # Pit now
        if remaining > 3:
            pit_now = self._pit_candidate(
                state, deg, picture, pit_loss, next_cpd, in_laps=0, action=Action.PIT_NOW,
            )
            candidates.append(pit_now)

        # Pit in 3 / 5 laps (window)
        for n in (3, 5):
            if remaining > n + 2:
                candidates.append(self._pit_candidate(
                    state, deg, picture, pit_loss, next_cpd, in_laps=n, action=Action.PIT_WINDOW,
                ))

        # Undercut / overcut vs car ahead
        if picture.undercut_target and remaining > 8:
            uc = self._pit_candidate(
                state, deg, picture, pit_loss, next_cpd, in_laps=0, action=Action.UNDERCUT,
            )
            uc.rationale = (
                f"Undercut P{picture.undercut_target.position} "
                f"(gap {abs(picture.undercut_target.gap_to_us):.1f}s, "
                f"their tyres {picture.undercut_target.tyre_age or '?'} laps old). "
                f"{uc.rationale}"
            )
            # Small bonus: undercut typically gains ~1.5s of "free" out-lap pace.
            uc.expected_remaining_s -= 1.5
            candidates.append(uc)

        if picture.overcut_target and remaining > 10 and age < 18:
            oc = self._stay_candidate(state, deg, min(4, remaining - 1))
            oc.action = Action.OVERCUT
            oc.rationale = (
                f"Overcut window vs P{picture.overcut_target.position} on older tyres. "
                f"Stay out {min(4, remaining - 1)} laps in clean air."
            )
            candidates.append(oc)

        # Score: lower remaining time is better; penalise traffic and cliff.
        for c in candidates:
            cliff_pen = 8.0 if deg.trend == "cliff" and c.action in (Action.STAY_OUT, Action.OVERCUT) else 0.0
            c.score = -c.expected_remaining_s - c.traffic_cost_s - cliff_pen

        # A 3-lap-old set is not a stop, even if the remaining-time prior
        # likes a later Hard stint. Wait until we have stint data or a cliff.
        if state.tyres.age_laps < 8 and state.tyres.life_remaining > 65 and deg.trend != "cliff":
            hold = [c for c in candidates if c.action in (Action.STAY_OUT, Action.OVERCUT)]
            if hold:
                candidates = hold

        candidates.sort(key=lambda c: c.score, reverse=True)
        best = candidates[0]

        # Fuel: if we are short, prefer conserve/fuel-save unless a pit is mandatory.
        fuel_laps = state.fuel_laps_remaining
        mode = RaceMode.NOMINAL
        if fuel_laps < remaining + 1.5 and fuel_laps > 6:
            mode = RaceMode.FUEL_SAVE
        elif deg.trend == "cliff":
            mode = RaceMode.CONSERVE if best.action in (Action.STAY_OUT, Action.OVERCUT) else RaceMode.NOMINAL
        elif picture.target and abs(picture.target.gap_to_us) <= 1.2:
            mode = RaceMode.ATTACK
        elif picture.threat and picture.threat.gap_to_us <= 1.0:
            mode = RaceMode.DEFEND
        elif picture.target and picture.target.gap_to_us > -3.0 and deg.trend == "stable":
            mode = RaceMode.PUSH

        # Update living plan
        pit_options = [c for c in candidates if c.pit_lap is not None]
        if pit_options:
            window = min(pit_options, key=lambda c: c.expected_remaining_s)
            self.plan.planned_pit_lap = window.pit_lap
            self.plan.planned_compound = window.compound
        self.plan.mode = mode

        # Don't spam PIT_NOW if tyres are healthy and stay is close in time.
        if best.action == Action.PIT_NOW and stay.expected_remaining_s - best.expected_remaining_s < 1.2:
            if state.tyres.life_remaining > 35 and deg.trend != "cliff":
                best = stay

        confidence = 0.55
        if deg.samples >= 5:
            confidence += 0.15
        if not deg.used_prior:
            confidence += 0.1
        if abs((candidates[0].expected_remaining_s if candidates else 0) -
               (candidates[1].expected_remaining_s if len(candidates) > 1 else 0)) > 3:
            confidence += 0.1
        confidence = min(0.95, confidence)

        rationale = best.rationale
        if mode == RaceMode.FUEL_SAVE:
            rationale += f" Fuel is {fuel_laps:.1f} laps vs {remaining} remaining — lift and coast."

        return self._finish(StrategyDecision(
            action=best.action,
            rationale=rationale.strip(),
            compound=best.compound,
            pit_lap=best.pit_lap or self.plan.planned_pit_lap,
            confidence=confidence,
            mode=mode,
            candidates=candidates[:5],
            plan=self.plan,
            target_car=_label(picture.target),
            threat_car=_label(picture.threat),
        ), state, picture)

    def _stay_candidate(self, state: RaceState, deg: DegEstimate, laps: int) -> Candidate:
        t = _remaining_time_on_set(
            state, deg, laps, state.tyres.age_laps, state.tyres.compound,
        )
        return Candidate(
            action=Action.STAY_OUT,
            expected_remaining_s=round(t, 2),
            pit_lap=None,
            compound=None,
            rationale=(
                f"Stay out. {state.tyres.compound} age {state.tyres.age_laps}, "
                f"deg {deg.rate_s_per_lap:.3f}s/lap ({deg.trend}), "
                f"~{deg.predicted_laps_left} laps left on this set."
            ),
        )

    def _pit_candidate(
        self,
        state: RaceState,
        deg: DegEstimate,
        picture: RivalPicture,
        pit_loss: float,
        new_compound: str,
        in_laps: int,
        action: Action,
    ) -> Candidate:
        laps_before = in_laps
        laps_after = max(0, state.laps_remaining - in_laps)
        t_before = _remaining_time_on_set(
            state, deg, laps_before, state.tyres.age_laps, state.tyres.compound,
        )
        # Fresh set: use prior deg for the new compound (we have no samples yet).
        fresh = DegEstimate(
            rate_s_per_lap=deg.rate_s_per_lap * 0.35 + 0.03,
            trend="unknown",
            used_prior=True,
        )
        t_after = _remaining_time_on_set(state, fresh, laps_after, 0, new_compound)
        traffic = _traffic_cost(picture) if in_laps == 0 else _traffic_cost(picture) * 0.6
        total = t_before + pit_loss + t_after + traffic
        pit_lap = state.lap + in_laps
        when = "this lap" if in_laps == 0 else f"in {in_laps} laps (lap {pit_lap})"
        return Candidate(
            action=action,
            expected_remaining_s=round(total, 2),
            compound=new_compound,
            pit_lap=pit_lap,
            traffic_cost_s=round(traffic, 2),
            pit_loss_s=round(pit_loss, 2),
            rationale=(
                f"Pit {when} → {new_compound}. Stop costs {pit_loss:.1f}s"
                f"{' under SC/VSC' if state.track.safety_car else ''}"
                f", traffic ~{traffic:.1f}s, then {laps_after} laps on fresh {new_compound}s."
            ),
        )

    def _sc_decision(
        self,
        state: RaceState,
        deg: DegEstimate,
        picture: RivalPicture,
        pit_loss: float,
        next_cpd: str,
        is_vsc: bool,
    ) -> StrategyDecision:
        remaining = state.laps_remaining
        age = state.tyres.age_laps
        stay = self._stay_candidate(state, deg, remaining)
        pit = self._pit_candidate(
            state, deg, picture, pit_loss, next_cpd, in_laps=0,
            action=Action.VSC_PIT if is_vsc else Action.SC_PIT,
        )

        # Strategic tests, not "SC ⇒ pit".
        tyre_old_enough = age >= SC_MIN_TYRE_AGE
        tyre_hurt = state.tyres.life_remaining < 45 or deg.trend in ("increasing", "cliff")
        enough_race_left = remaining > (6 if is_vsc else 8)
        already_stopped_recently = age < SC_MIN_TYRE_AGE
        # Offset: if we are on a different phase to the car ahead, staying out
        # can be the move even under SC.
        offset = False
        if picture.target and picture.target.tyre_age is not None:
            if picture.target.tyre_age <= 4 and age >= 12:
                offset = True  # they just stopped; we take the cheap stop
            if picture.target.tyre_age >= age + 6:
                offset = False

        pit_better = pit.expected_remaining_s < stay.expected_remaining_s - 1.0
        want_pit = (
            tyre_old_enough
            and enough_race_left
            and not already_stopped_recently
            and (pit_better or tyre_hurt or (not is_vsc and age >= 10))
        )
        if is_vsc:
            # VSC does not bunch the field. Only pit if we were close to the
            # window anyway or the tyre is in trouble — remaining-time math
            # alone is not enough, because the discounted pit loss looks cheap.
            near_window = age >= max(8, COMPOUND_MAX_LAPS.get(state.tyres.compound, 35) * 0.55)
            want_pit = tyre_old_enough and enough_race_left and (
                near_window or state.tyres.life_remaining < 35 or tyre_hurt
            )

        if want_pit:
            action = Action.VSC_PIT if is_vsc else Action.SC_PIT
            chosen = pit
            self.plan.planned_pit_lap = state.lap
            self.plan.planned_compound = next_cpd
        else:
            action = Action.VSC_STAY if is_vsc else Action.SC_STAY
            chosen = stay
            chosen.rationale = (
                f"{'VSC' if is_vsc else 'Safety car'}: stay out. "
                f"Tyres {state.tyres.compound} age {age} ({state.tyres.life_remaining:.0f}%). "
                f"A {pit_loss:.1f}s stop is not worth the position."
            )

        return self._finish(StrategyDecision(
            action=action,
            rationale=chosen.rationale,
            compound=next_cpd if want_pit else None,
            pit_lap=state.lap if want_pit else self.plan.planned_pit_lap,
            confidence=0.7 if want_pit else 0.65,
            mode=RaceMode.NOMINAL,
            candidates=[stay, pit],
            plan=self.plan,
            target_car=_label(picture.target),
            threat_car=_label(picture.threat),
        ), state, picture)

    def _weather_decision(
        self,
        state: RaceState,
        deg: DegEstimate,
        picture: RivalPicture,
        pit_loss: float,
        next_cpd: str,
    ) -> StrategyDecision | None:
        """Box for the compound the track actually needs. Remaining-time is irrelevant."""
        if state.laps_remaining <= 2:
            return None
        current = state.tyres.compound
        slicks = current in ("Soft", "Medium", "Hard", "Unknown")
        wets = current in ("Inter", "Intermediate", "Wet")
        need_wet = state.weather.wet_track and slicks
        need_dry = (
            (not state.weather.wet_track)
            and wets
            and state.weather.condition in ("clear", "light_cloud", "overcast")
        )
        if not need_wet and not need_dry:
            return None
        pit = self._pit_candidate(
            state, deg, picture, pit_loss, next_cpd, in_laps=0, action=Action.PIT_NOW,
        )
        if need_wet:
            pit.rationale = (
                f"Track is {state.weather.condition} — box for {next_cpd}. "
                f"{current}s will not work in this."
            )
        else:
            pit.rationale = (
                f"Track is dry — box off {current} onto {next_cpd}."
            )
        self.plan.planned_pit_lap = state.lap
        self.plan.planned_compound = next_cpd
        return self._finish(StrategyDecision(
            action=Action.PIT_NOW,
            rationale=pit.rationale,
            compound=next_cpd,
            pit_lap=state.lap,
            confidence=0.9,
            mode=RaceMode.SURVIVE if need_wet else RaceMode.NOMINAL,
            candidates=[pit],
            plan=self.plan,
            target_car=_label(picture.target),
            threat_car=_label(picture.threat),
        ), state, picture)

    def _finish(
        self, decision: StrategyDecision, state: RaceState, picture: RivalPicture,
    ) -> StrategyDecision:
        decision.ers = advise_ers(state, picture, decision.mode)
        return decision


def _label(rival) -> str | None:
    if rival is None:
        return None
    return rival.driver or f"P{rival.position}"
