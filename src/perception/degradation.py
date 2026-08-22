"""
Observed tyre degradation.

WHY THIS EXISTS:
A Medium = 25 laps table is a prior, not a measurement. Real strategy uses
the last N green-flag laps to estimate how much lap time this set is losing
per lap of age, and whether that rate is accelerating (cliff).
"""

from __future__ import annotations

from dataclasses import dataclass, field

from src.models.constants import COMPOUND_DEG_PRIOR_S, COMPOUND_MAX_LAPS
from src.models.race_state import RaceState


@dataclass
class DegEstimate:
    rate_s_per_lap: float          # extra seconds per additional lap of age
    trend: str                     # stable / increasing / cliff / unknown
    samples: int = 0
    predicted_laps_left: int = 0
    used_prior: bool = False
    cliff_confidence: float = 0.0

    def penalty_at_age(self, age: int, compound: str) -> float:
        """Predicted lap-time penalty vs a fresh set at this tyre age."""
        # Mildly super-linear after 70% of typical stint — the cliff.
        max_laps = COMPOUND_MAX_LAPS.get(compound, 35)
        cliff_start = max(1, int(max_laps * 0.70))
        linear = self.rate_s_per_lap * age
        if age <= cliff_start:
            return linear
        extra = (age - cliff_start) * self.rate_s_per_lap * 1.6
        return linear + extra


@dataclass
class DegradationTracker:
    """Rolling in-stint observer. Reset on pit."""

    _samples: list[tuple[int, float, int]] = field(default_factory=list)
    # (lap, lap_time_s, tyre_age)
    _last_pit_lap: int = 0

    def reset(self) -> None:
        self._samples.clear()
        self._last_pit_lap = 0

    def observe(self, state: RaceState) -> DegEstimate:
        if state.pit_this_lap or state.car.in_pits:
            self.reset()
            self._last_pit_lap = state.lap
            return self.estimate(state)

        if state.track.safety_car:
            # SC laps are not pace samples.
            return self.estimate(state)

        if state.last_lap_seconds and state.last_lap_seconds > 60:
            # Ignore in-lap / out-lap-ish outliers (> 15s off the recent mean).
            if self._samples:
                recent = [t for _, t, _ in self._samples[-5:]]
                mean = sum(recent) / len(recent)
                if abs(state.last_lap_seconds - mean) > 8.0:
                    return self.estimate(state)
            # One sample per lap number.
            if not self._samples or self._samples[-1][0] != state.lap:
                self._samples.append(
                    (state.lap, state.last_lap_seconds, state.tyres.age_laps)
                )
                if len(self._samples) > 12:
                    self._samples = self._samples[-12:]

        return self.estimate(state)

    def estimate(self, state: RaceState) -> DegEstimate:
        compound = state.tyres.compound
        prior = COMPOUND_DEG_PRIOR_S.get(compound, 0.07)
        usable = [s for s in self._samples if s[2] >= 2]

        if len(usable) < 3:
            max_laps = COMPOUND_MAX_LAPS.get(compound, 35)
            left = max(0, max_laps - state.tyres.age_laps)
            return DegEstimate(
                rate_s_per_lap=prior,
                trend="unknown",
                samples=len(usable),
                predicted_laps_left=left,
                used_prior=True,
            )

        # Simple slope: dt / d(age) over the window.
        ages = [a for _, _, a in usable]
        times = [t for _, t, _ in usable]
        d_age = ages[-1] - ages[0]
        d_time = times[-1] - times[0]
        if d_age <= 0:
            rate = prior
        else:
            rate = max(0.0, d_time / d_age)

        # Split window: is the second half faster-degrading than the first?
        trend = "stable"
        cliff_c = 0.0
        mid = len(usable) // 2
        if mid >= 2 and len(usable) - mid >= 2:
            first = usable[:mid]
            second = usable[mid:]
            d1 = first[-1][2] - first[0][2]
            d2 = second[-1][2] - second[0][2]
            r1 = (first[-1][1] - first[0][1]) / d1 if d1 > 0 else rate
            r2 = (second[-1][1] - second[0][1]) / d2 if d2 > 0 else rate
            if r2 > r1 * 1.45 and r2 > 0.12:
                trend = "cliff"
                cliff_c = min(1.0, (r2 - r1) / max(r1, 0.05))
            elif r2 > r1 * 1.2:
                trend = "increasing"
                cliff_c = min(0.6, (r2 - r1) / max(r1, 0.05))

        if state.tyres.life_remaining < 18 and trend != "cliff":
            trend = "cliff"
            cliff_c = max(cliff_c, 0.7)

        # Laps left: when predicted penalty exceeds ~1.8s vs current, the set is done.
        current_pen = rate * max(state.tyres.age_laps, 1)
        left = 0
        for i in range(1, 40):
            if rate * (state.tyres.age_laps + i) - current_pen >= 1.8:
                left = i
                break
        else:
            left = max(0, COMPOUND_MAX_LAPS.get(compound, 35) - state.tyres.age_laps)

        if state.tyres.life_remaining > 0 and state.tyres.age_laps > 0:
            wear_rate = (100.0 - state.tyres.life_remaining) / state.tyres.age_laps
            if wear_rate > 0:
                wear_left = int(state.tyres.life_remaining / wear_rate)
                left = min(left, max(0, wear_left))

        return DegEstimate(
            rate_s_per_lap=round(rate, 4),
            trend=trend,
            samples=len(usable),
            predicted_laps_left=left,
            used_prior=False,
            cliff_confidence=round(cliff_c, 2),
        )
