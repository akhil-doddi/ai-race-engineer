"""F1 24 PacketCarStatusData roundtrip — 55-byte layout, MGU-K watts, rival store."""

import sys
import os
import struct

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from src.models.constants import ERS_CAPACITY_J, UDP_CAR_STATUS_FMT
from src.race_state.state_manager import build_race_state
from src.telemetry.udp_listener import (
    CAR_STATUS_SIZE,
    HEADER_FMT,
    LAP_DATA_FMT,
    LAP_DATA_SIZE,
    UDPTelemetryListener,
)
from src.telemetry.udp_sender import RaceSimState, _build_car_status_packet

# Pre-F1-24 layout after vehicleFiaFlags: uint16 ICE, uint16 MGUK, float store.
# 51 bytes. Unpacking a live 55-byte row with this shifts every ERS field.
UDP_CAR_STATUS_FMT_LEGACY_51 = "<BBBBBfffHHBBHBBBbHHfBfffB"


def _header(packet_id: int, player: int = 0) -> bytes:
    return struct.pack(HEADER_FMT, 2024, 24, 1, 0, 1, packet_id, 1, 0.0, 1, 1, player, 255)


def _status(
    *,
    store_j: float,
    mode: int = 1,
    mguk_w: float = 0.0,
    ice_w: float = 0.0,
    fuel_mix: int = 2,
    harvested_mguk: float = 0.0,
    harvested_mguh: float = 0.0,
    deployed: float = 0.0,
    compound: int = 17,
    age: int = 8,
    fuel_kg: float = 80.0,
) -> bytes:
    return struct.pack(
        UDP_CAR_STATUS_FMT,
        0, 0, fuel_mix, 50, 0,
        fuel_kg, 110.0, 12.0,
        15000, 4500,
        8, 1, 500,
        compound, compound, age,
        0,
        ice_w, mguk_w,
        store_j,
        mode,
        harvested_mguk, harvested_mguh, deployed,
        0,
    )


def _lap(*, position: int, last_ms: int = 90_000, delta_front: int = 700, leader_ms: int = 0) -> bytes:
    return struct.pack(
        LAP_DATA_FMT,
        last_ms, 0,
        0, 0, 0, 0,
        delta_front, 0,
        leader_ms, 0,
        0.0, 0.0, 0.0,
        position, 10, 0, 0, 2, 0,
        0, 0, 0, 0, 0,
        position, 4, 2,
        0, 0, 0, 0,
        250.0, 255,
    )


class TestCarStatusLayout:
    def test_f1_24_row_is_55_bytes(self):
        assert struct.calcsize(UDP_CAR_STATUS_FMT) == 55
        assert CAR_STATUS_SIZE == 55
        assert struct.calcsize(UDP_CAR_STATUS_FMT_LEGACY_51) == 51

    def test_roundtrip_store_mode_mguk_harvest_deploy(self):
        packed = _status(
            store_j=2_000_000.0,
            mode=3,
            mguk_w=120_000.0,
            ice_w=450_000.0,
            fuel_mix=3,
            harvested_mguk=110_000.0,
            harvested_mguh=40_000.0,
            deployed=400_000.0,
        )
        assert len(packed) == 55
        s = struct.unpack(UDP_CAR_STATUS_FMT, packed)
        assert s[2] == 3                 # fuelMix
        assert s[17] == 450_000.0        # enginePowerICE
        assert s[18] == 120_000.0        # enginePowerMGUK
        assert s[19] == 2_000_000.0      # ersStoreEnergy
        assert s[20] == 3                # ersDeployMode
        assert s[21] == 110_000.0
        assert s[22] == 40_000.0
        assert s[23] == 400_000.0

    def test_legacy_51_byte_layout_shifts_store(self):
        packed = _status(store_j=2_000_000.0, mode=3, mguk_w=120_000.0)
        # unpack() must reject the size mismatch.
        try:
            struct.unpack(UDP_CAR_STATUS_FMT_LEGACY_51, packed)
            raised = False
        except struct.error:
            raised = True
        assert raised
        # unpack_from silently reads the first 51 bytes and the "store"
        # float is no longer 2 MJ — this is the live-PS5 bug class.
        old = struct.unpack_from(UDP_CAR_STATUS_FMT_LEGACY_51, packed)
        # old: after flags → H ICE, H MGUK, f store  (indices 17, 18, 19)
        assert old[19] != 2_000_000.0


class TestListenerParsesErs:
    def test_player_mguk_store_mode_and_this_lap_j(self):
        listener = UDPTelemetryListener()
        player = _status(
            store_j=0.5 * ERS_CAPACITY_J,
            mode=2,
            mguk_w=80_000.0,
            fuel_mix=3,
            harvested_mguk=100_000.0,
            harvested_mguh=50_000.0,
            deployed=220_000.0,
        )
        others = _status(store_j=0.6 * ERS_CAPACITY_J) * 21
        packet = _header(7, player=0) + player + others
        listener._parse_car_status(packet, 0)
        snap = listener.get_snapshot()
        assert snap["ers_percent"] == 50.0
        assert snap["ers_deploy_mode"] == 2
        assert snap["ers_mguk_w"] == 80_000.0
        assert snap["ers_harvested_j"] == 150_000.0
        assert snap["ers_deployed_j"] == 220_000.0
        assert snap["fuel_mix"] == 3

    def test_rival_store_cached_from_same_packet(self):
        listener = UDPTelemetryListener()
        player = _status(store_j=0.4 * ERS_CAPACITY_J, mode=1)
        rival = _status(store_j=0.8 * ERS_CAPACITY_J, mode=3, compound=16, age=14)
        rest = _status(store_j=0.6 * ERS_CAPACITY_J) * 20
        packet = _header(7) + player + rival + rest
        listener._parse_car_status(packet, 0)
        assert listener._cars[0]["ers_percent"] == 40.0
        assert listener._cars[1]["ers_percent"] == 80.0
        assert listener._cars[1]["compound"] == "Soft"
        assert listener._cars[1]["tyre_age"] == 14

    def test_rival_ers_lands_on_rivals_list_via_lap_data(self):
        listener = UDPTelemetryListener()
        player = _status(store_j=0.4 * ERS_CAPACITY_J)
        rival = _status(store_j=0.8 * ERS_CAPACITY_J)
        rest = _status(store_j=0.6 * ERS_CAPACITY_J) * 20
        listener._parse_car_status(_header(7) + player + rival + rest, 0)

        # Player P4 at index 0; car 1 is P3 ahead.
        player_lap = _lap(position=4, delta_front=700, leader_ms=700)
        rival_lap = _lap(position=3, delta_front=0, leader_ms=0)
        blank = _lap(position=0)
        lap_packet = _header(2) + player_lap + rival_lap + blank * 20
        assert len(player_lap) == LAP_DATA_SIZE
        listener._parse_lap_data(lap_packet, 0)
        snap = listener.get_snapshot()
        ahead = [r for r in snap["rivals"] if r["position"] == 3]
        assert ahead, snap["rivals"]
        assert ahead[0]["ers_percent"] == 80.0

    def test_sender_packet_roundtrips_live_store_and_mguk(self):
        state = RaceSimState(total_laps=53, starting_position=8)
        state.ers_store_j = 1_200_000.0
        state.ers_mode = 3
        state.ers_mguk_w = 120_000.0
        state.ers_harvested_j = 80_000.0
        state.ers_deployed_j = 300_000.0
        packet = _build_car_status_packet(state)
        listener = UDPTelemetryListener()
        listener._parse_car_status(packet, 0)
        snap = listener.get_snapshot()
        assert snap["ers_percent"] == 30.0
        assert snap["ers_deploy_mode"] == 3
        assert snap["ers_mguk_w"] == 120_000.0
        assert snap["ers_harvested_j"] == 80_000.0
        assert snap["ers_deployed_j"] == 300_000.0


class TestRaceStatePassThrough:
    def test_mguk_and_rival_ers_survive_build_race_state(self):
        state = build_race_state({
            "position": 4,
            "ers_percent": 40.0,
            "ers_deploy_mode": 1,
            "ers_mguk_w": 75_000.0,
            "fuel_mix": 2,
            "rivals": [
                {
                    "position": 3, "gap_to_us": -0.8,
                    "compound": "Medium", "tyre_age": 10,
                    "ers_percent": 82.0,
                },
            ],
        })
        assert state.car.ers_mguk_w == 75_000.0
        assert state.car.fuel_mix == 2
        assert state.car_ahead is not None
        assert state.car_ahead.ers_percent == 82.0
        assert state.to_dict()["ers_mguk_w"] == 75_000.0
