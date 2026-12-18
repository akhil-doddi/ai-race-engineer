"""Independent F1 24 byte fixtures. Do not use the production struct formats."""
import struct

import pytest

from src.telemetry.udp_listener import UDPTelemetryListener
from src.telemetry.udp_sender import RaceSimState, _build_car_damage_packet, _build_lap_data_packet


def packet(size, kind, slot):
    data = bytearray(size)
    struct.pack_into("<HBBBBBQfIIBB", data, 0, 2024, 24, 1, 0, 1, kind, 123, 0., 1, 1, slot, 255)
    return data


@pytest.mark.parametrize("slot", [0, 1, 9, 21])
def test_live_wheel_offsets(slot):
    data = packet(953, 10, slot)
    struct.pack_into("<4f", data, 29 + 42 * slot, 11., 22., 33., 44.)
    listener = UDPTelemetryListener()
    listener._parse_car_damage(data, slot)
    snapshot = listener.get_snapshot()
    assert [snapshot["wear_" + k] for k in ("rl", "rr", "fl", "fr")] == [11, 22, 33, 44]
    assert snapshot["tire_wear"] == 72.5


def test_reject_partial_damage_packet():
    listener = UDPTelemetryListener()
    data = packet(953, 10, 0)
    struct.pack_into("<4f", data, 29, 20., 20., 20., 20.)
    listener._parse_car_damage(data, 0)
    before = listener.get_snapshot()
    listener._parse_car_damage(packet(865, 10, 0), 0)
    assert listener.get_snapshot() == before


def test_sender_damage_wire_order():
    sim = RaceSimState()
    sim.tyre_wear_fl, sim.tyre_wear_fr = 30., 40.
    sim.tyre_wear_rl, sim.tyre_wear_rr = 10., 20.
    data = _build_car_damage_packet(sim)
    assert len(data) == 953
    assert struct.unpack_from("<4f", data, 29) == (10., 20., 30., 40.)


def test_live_gap_minutes():
    data = packet(1285, 2, 3)
    for slot, pos, mins, ms in [(3, 2, 1, 400), (7, 3, 2, 900)]:
        start = 29 + 57 * slot
        struct.pack_into("<HB", data, start + 14, ms, mins)
        struct.pack_into("<BB", data, start + 32, pos, 5)
    listener = UDPTelemetryListener()
    listener._parse_lap_data(data, 3)
    snap = listener.get_snapshot()
    assert (snap["gap_ahead"], snap["gap_behind"]) == (60.4, 120.9)


def test_sender_gap_minutes():
    sim = RaceSimState()
    sim.gap_ahead_ms, sim.gap_behind_ms = 60400, 120900
    data = _build_lap_data_packet(sim)
    assert struct.unpack_from("<HB", data, 29 + 14) == (400, 1)
    assert struct.unpack_from("<HB", data, 29 + 57 + 14) == (900, 2)


def test_udp_loopback(monkeypatch):
    import socket
    import time
    import src.telemetry.udp_listener as udp

    monkeypatch.setattr(udp, "UDP_HOST", "127.0.0.1")
    monkeypatch.setattr(udp, "UDP_PORT", 0)
    listener = UDPTelemetryListener()
    listener.start()
    try:
        dest = listener.sock.getsockname()
        data = packet(953, 10, 21)
        struct.pack_into("<4f", data, 29 + 42 * 21, 10., 20., 30., 40.)
        sim = RaceSimState()
        sim.position = 2
        sim.gap_ahead_ms, sim.gap_behind_ms = 60400, 120900
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
            sender.sendto(data, dest)
            sender.sendto(_build_lap_data_packet(sim), dest)
            deadline = time.monotonic() + 2
            while time.monotonic() < deadline:
                snap = listener.get_snapshot()
                if snap["gap_behind"] == 120.9 and snap.get("wear_fl") == 30.:
                    break
                time.sleep(.01)
            assert snap["gap_ahead"] == 60.4
            assert snap["gap_behind"] == 120.9
            assert snap["wear_fl"] == 30.
            assert snap["tire_wear"] == 75.
    finally:
        listener.stop()
        listener._thread.join(timeout=3)
        assert not listener._thread.is_alive()
