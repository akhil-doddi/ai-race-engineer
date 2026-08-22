"""
Typed race-state contract.

Every telemetry source (UDP, simulator, FastF1) is normalised into RaceState.
Strategy code should read attributes, not scrape raw packet dicts.

Dict-like access is preserved so existing call sites (`state["lap"]`) keep
working during the migration.
"""

from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Any, Iterator

from src.models.constants import DEFAULT_PIT_LOSS_S, DEFAULT_FUEL_PER_LAP


@dataclass
class TyreState:
    compound: str = "Medium"
    life_remaining: float = 100.0
    age_laps: int = 0
    wear_fl: float = 0.0
    wear_fr: float = 0.0
    wear_rl: float = 0.0
    wear_rr: float = 0.0
    temp_surface_avg: float | None = None
    temp_inner_avg: float | None = None

    @property
    def avg_wear_accumulated(self) -> float:
        return (self.wear_fl + self.wear_fr + self.wear_rl + self.wear_rr) / 4.0

    @property
    def rear_life(self) -> float:
        """Life remaining implied by the rears — usually the limiting axle."""
        rear_wear = (self.wear_rl + self.wear_rr) / 2.0
        if rear_wear <= 0:
            return self.life_remaining
        return max(0.0, 100.0 - rear_wear)


@dataclass
class CarState:
    position: int = 10
    speed: int = 0
    gear: int = 1
    drs: bool = False
    drs_allowed: bool = False
    ers_percent: float | None = None
    ers_deploy_mode: int | None = None
    ers_harvested_j: float | None = None
    ers_deployed_j: float | None = None
    ers_mguk_w: float | None = None   # instant MGU-K power, watts. FastF1: None
    pit_status: int = 0          # 0=none, 1=pitting, 2=in pit area
    num_pit_stops: int = 0
    fuel_mix: int | None = None

    @property
    def in_pits(self) -> bool:
        return self.pit_status != 0


@dataclass
class WeatherState:
    condition: str = "clear"     # clear / light_cloud / overcast / light_rain / heavy_rain / storm
    track_temp: float | None = None
    air_temp: float | None = None
    raining: bool = False
    forecast: str | None = None  # honest: only set when telemetry provides it

    @property
    def wet_track(self) -> bool:
        return self.raining or self.condition in ("light_rain", "heavy_rain", "storm")

    @property
    def intermediate_window(self) -> bool:
        return self.condition == "light_rain"


@dataclass
class TrackState:
    status: str = "green"        # green / yellow / safety_car / virtual_safety_car / red
    pit_loss_seconds: float = DEFAULT_PIT_LOSS_S
    name: str | None = None

    @property
    def safety_car(self) -> bool:
        return self.status in ("safety_car", "virtual_safety_car")

    @property
    def is_vsc(self) -> bool:
        return self.status == "virtual_safety_car"

    @property
    def is_full_sc(self) -> bool:
        return self.status == "safety_car"


@dataclass
class RivalState:
    position: int
    gap_to_us: float             # seconds; negative = ahead of us
    compound: str | None = None
    tyre_age: int | None = None
    last_lap_seconds: float | None = None
    num_pit_stops: int | None = None
    in_pits: bool = False
    driver: str | None = None
    ers_percent: float | None = None  # UDP CarStatus for that car. FastF1: None

    @property
    def is_ahead(self) -> bool:
        return self.gap_to_us < 0

    @property
    def is_behind(self) -> bool:
        return self.gap_to_us > 0


@dataclass
class RaceState:
    lap: int = 1
    total_laps: int = 50
    laps_remaining: int = 49
    last_lap_time: str = "1:32.000"
    last_lap_seconds: float | None = None
    best_lap_time: str = "1:32.000"
    lap_delta: str = "+0.000"
    fuel_kg: float = 100.0
    fuel_per_lap: float = DEFAULT_FUEL_PER_LAP
    session_fastest_lap: float | None = None
    pit_this_lap: bool = False
    source: str = "unknown"      # udp / simulator / fastf1
    tyres: TyreState = field(default_factory=TyreState)
    car: CarState = field(default_factory=CarState)
    weather: WeatherState = field(default_factory=WeatherState)
    track: TrackState = field(default_factory=TrackState)
    rivals: list[RivalState] = field(default_factory=list)
    gap_ahead: float = 0.0
    gap_behind: float = 0.0

    # ------------------------------------------------------------------
    # Derived
    # ------------------------------------------------------------------

    @property
    def position(self) -> int:
        return self.car.position

    @property
    def tire_compound(self) -> str:
        return self.tyres.compound

    @property
    def tire_wear(self) -> float:
        return self.tyres.life_remaining

    @property
    def tire_age_laps(self) -> int:
        return self.tyres.age_laps

    @property
    def fuel(self) -> float:
        return self.fuel_kg

    @property
    def drs(self) -> bool:
        return self.car.drs

    @property
    def speed(self) -> int:
        return self.car.speed

    @property
    def gear(self) -> int:
        return self.car.gear

    @property
    def track_status(self) -> str:
        return self.track.status

    @property
    def race_phase(self) -> str:
        if self.laps_remaining <= 10:
            return "endgame"
        progress = (self.total_laps - self.laps_remaining) / max(self.total_laps, 1)
        if progress < 0.35:
            return "early"
        return "mid"

    @property
    def car_ahead(self) -> RivalState | None:
        ahead = [r for r in self.rivals if r.is_ahead]
        if not ahead:
            return None
        return max(ahead, key=lambda r: r.gap_to_us)  # least negative = closest ahead

    @property
    def car_behind(self) -> RivalState | None:
        behind = [r for r in self.rivals if r.is_behind]
        if not behind:
            return None
        return min(behind, key=lambda r: r.gap_to_us)

    @property
    def fuel_laps_remaining(self) -> float:
        if self.fuel_per_lap <= 0:
            return 99.0
        return round(self.fuel_kg / self.fuel_per_lap, 1)

    @property
    def leading(self) -> bool:
        return self.car.position == 1 or self.gap_ahead <= 0.0

    # ------------------------------------------------------------------
    # Dict compatibility (legacy call sites)
    # ------------------------------------------------------------------

    def to_dict(self) -> dict[str, Any]:
        """Flat dict matching the pre-v0.4 snapshot shape, plus new keys."""
        return {
            "lap": self.lap,
            "total_laps": self.total_laps,
            "laps_remaining": self.laps_remaining,
            "position": self.car.position,
            "gap_ahead": self.gap_ahead,
            "gap_behind": self.gap_behind,
            "tire_compound": self.tyres.compound,
            "tire_wear": self.tyres.life_remaining,
            "tire_age_laps": self.tyres.age_laps,
            "fuel": self.fuel_kg,
            "fuel_per_lap": self.fuel_per_lap,
            "last_lap_time": self.last_lap_time,
            "last_lap_seconds": self.last_lap_seconds,
            "best_lap_time": self.best_lap_time,
            "lap_delta": self.lap_delta,
            "speed": self.car.speed,
            "gear": self.car.gear,
            "drs": self.car.drs,
            "track_status": self.track.status,
            "pit_this_lap": self.pit_this_lap,
            "session_fastest_lap": self.session_fastest_lap,
            "source": self.source,
            "pit_status": self.car.pit_status,
            "num_pit_stops": self.car.num_pit_stops,
            "ers_percent": self.car.ers_percent,
            "ers_deploy_mode": self.car.ers_deploy_mode,
            "ers_harvested_j": self.car.ers_harvested_j,
            "ers_deployed_j": self.car.ers_deployed_j,
            "ers_mguk_w": self.car.ers_mguk_w,
            "fuel_mix": self.car.fuel_mix,
            "weather": self.weather.condition,
            "track_temp": self.weather.track_temp,
            "raining": self.weather.raining,
            "pit_loss_seconds": self.track.pit_loss_seconds,
            "rivals": [asdict(r) for r in self.rivals],
            "tyre_temps": self.tyres.temp_surface_avg,
            "wear_fl": self.tyres.wear_fl,
            "wear_fr": self.tyres.wear_fr,
            "wear_rl": self.tyres.wear_rl,
            "wear_rr": self.tyres.wear_rr,
        }

    def get(self, key: str, default: Any = None) -> Any:
        return self.to_dict().get(key, default)

    def __getitem__(self, key: str) -> Any:
        d = self.to_dict()
        if key not in d:
            raise KeyError(key)
        return d[key]

    def __contains__(self, key: object) -> bool:
        return key in self.to_dict()

    def keys(self) -> Any:
        return self.to_dict().keys()

    def __iter__(self) -> Iterator[str]:
        return iter(self.to_dict())
