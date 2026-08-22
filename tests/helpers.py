"""Shared race-state builders for unit tests."""

from src.models.race_state import (
    CarState, RaceState, RivalState, TrackState, TyreState, WeatherState,
)
from src.perception.degradation import DegEstimate


def make_state(**kwargs) -> RaceState:
    tyres = kwargs.pop("tyres", None) or TyreState(
        compound=kwargs.pop("compound", "Medium"),
        life_remaining=kwargs.pop("life", 70.0),
        age_laps=kwargs.pop("age", 12),
    )
    car = kwargs.pop("car", None) or CarState(
        position=kwargs.pop("position", 4),
        drs=kwargs.pop("drs", False),
        pit_status=kwargs.pop("pit_status", 0),
        num_pit_stops=kwargs.pop("num_pit_stops", 0),
        ers_percent=kwargs.pop("ers_percent", 60.0),
        ers_deploy_mode=kwargs.pop("ers_deploy_mode", 1),
        ers_harvested_j=kwargs.pop("ers_harvested_j", None),
        ers_deployed_j=kwargs.pop("ers_deployed_j", None),
        ers_mguk_w=kwargs.pop("ers_mguk_w", None),
    )
    weather = kwargs.pop("weather", None) or WeatherState(
        condition=kwargs.pop("weather_cond", "clear"),
        raining=kwargs.pop("raining", False),
        track_temp=kwargs.pop("track_temp", 42.0),
    )
    track = kwargs.pop("track", None) or TrackState(
        status=kwargs.pop("track_status", "green"),
        pit_loss_seconds=kwargs.pop("pit_loss", 21.5),
        name=kwargs.pop("track_name", "Monza"),
    )
    rivals = kwargs.pop("rivals", None)
    if rivals is None:
        rivals = [
            RivalState(position=3, gap_to_us=-2.4, compound="Soft", tyre_age=16, driver="ALO"),
            RivalState(position=5, gap_to_us=1.8, compound="Hard", tyre_age=4, driver="GAS"),
        ]
    return RaceState(
        lap=kwargs.pop("lap", 18),
        total_laps=kwargs.pop("total_laps", 53),
        laps_remaining=kwargs.pop("laps_remaining", 35),
        last_lap_time=kwargs.pop("last_lap_time", "1:32.400"),
        last_lap_seconds=kwargs.pop("last_lap_seconds", 92.4),
        fuel_kg=kwargs.pop("fuel", 70.0),
        fuel_per_lap=kwargs.pop("fuel_per_lap", 2.0),
        gap_ahead=kwargs.pop("gap_ahead", 2.4),
        gap_behind=kwargs.pop("gap_behind", 1.8),
        source=kwargs.pop("source", "test"),
        tyres=tyres,
        car=car,
        weather=weather,
        track=track,
        rivals=rivals,
        **kwargs,
    )


def make_deg(**kwargs) -> DegEstimate:
    return DegEstimate(
        rate_s_per_lap=kwargs.get("rate", 0.08),
        trend=kwargs.get("trend", "stable"),
        samples=kwargs.get("samples", 6),
        predicted_laps_left=kwargs.get("left", 10),
        used_prior=kwargs.get("used_prior", False),
        cliff_confidence=kwargs.get("cliff", 0.0),
    )
