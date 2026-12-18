import socket
import time
import subprocess
import sys

from check_ps5 import Signal
from src.runtime.engine import RaceEngine
from src.runtime.queues import RadioQueue
from src.telemetry import udp_listener as udp, udp_sender as sim
from src.telemetry.telemetry_controller import TelemetryController


def burst():
    state = sim.RaceSimState()
    return [fn(state) for fn in (
        sim._build_session_packet, sim._build_lap_data_packet, sim._build_car_telemetry_packet,
        sim._build_car_status_packet, sim._build_car_damage_packet,
    )]


def test_wrong_format_and_partial():
    signal = Signal()
    assert "NO DATA" in signal.report(0)
    data = bytearray(burst()[0])
    data[:2] = (2023).to_bytes(2, "little")
    assert signal.receive(data, 0, "ps5") is None
    assert "Unexpected format 2023" in signal.report(0)
    assert signal.receive(b"short", 0, "ps5") is None
    assert signal.receive(burst()[4][:-1], 0, "ps5") is None
    assert len(signal.missing(0)) == 5


def test_session_and_timeout():
    signal = Signal()
    frames = burst()
    for data in frames:
        signal.receive(data, 10, "ps5")
    assert not signal.missing(11)
    signal.receive(frames[1], 16, "ps5")
    assert len(signal.missing(16)) == 4
    signal.receive(burst()[0], 17, "ps5")
    assert "laps" in signal.missing(17)


def test_diagnostic_cli():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    with subprocess.Popen([sys.executable, "-S", "check_ps5.py", "--test-udp", "--port", str(port), "--seconds", "1"],
                          stdout=subprocess.PIPE, text=True) as proc:
        assert "Listening" in proc.stdout.readline()
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
            for data in burst():
                sender.sendto(data, ("127.0.0.1", port))
        out, _ = proc.communicate(timeout=5)
        assert "RECEIVING F1 24" in out
        assert proc.returncode == 0


def test_engine_waits_then_resumes(monkeypatch):
    monkeypatch.setattr(udp, "UDP_HOST", "127.0.0.1")
    monkeypatch.setattr(udp, "UDP_PORT", 0)
    listener = udp.UDPTelemetryListener()
    ctl = TelemetryController(listener)
    engine = RaceEngine(ctl, RadioQueue())
    ctl.start()
    frames = burst()
    try:
        engine.tick()
        assert engine.latest_state is None
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
            for n in range(2):
                for data in frames:
                    sender.sendto(data, listener.sock.getsockname())
                deadline = time.monotonic() + 2
                while listener.get_snapshot()["udp_missing"] and time.monotonic() < deadline:
                    time.sleep(.01)
                engine.tick()
                assert engine.latest_state is not None
                assert engine.latest_decision is not None
                if n == 0:
                    with listener._signal_lock:
                        listener._signal.last[2] -= 6
                    engine.tick()
                    assert engine.latest_state is None and engine.latest_decision is None
    finally:
        ctl.stop()
        listener._thread.join(timeout=3)


def test_console_ignores_local_simulator_and_other_sender():
    frames = burst()
    signal = Signal(expected="192.168.1.8", allow_local=False)
    for frame in frames:
        assert signal.receive(frame, 1, "127.0.0.1") is None
        assert signal.receive(frame, 1, "192.168.1.9") is None
    assert signal.identity is None
    for frame in frames:
        assert signal.receive(frame, 2, "192.168.1.8")
        assert signal.receive(frame, 3, "127.0.0.1") is None
    assert not signal.missing(3)
    assert signal.identity[0] == "192.168.1.8"
    assert signal.receive(frames[0], 10, "127.0.0.1") is None
    assert len(signal.missing(10)) == 5


def test_console_default_blocks_loopback():
    signal = Signal(allow_local=False)
    for frame in burst():
        assert signal.receive(frame, 0, "127.0.0.1") is None
    assert "Ignored local test sender" in signal.report(0)
    assert len(signal.missing(0)) == 5


def test_formation_holds_strategy_while_test_sender_advances(capsys):
    listener = udp.UDPTelemetryListener(allow_local=False)
    listener.running = True  # inject datagrams directly without a socket
    radio = RadioQueue()
    engine = RaceEngine(TelemetryController(listener), radio)
    frames = burst()
    session = bytearray(frames[0])
    session[29 + 124] = 3
    frames[0] = session
    signal = listener._signal
    host = "192.168.1.8"
    for frame in frames:
        assert signal.receive(frame, time.monotonic(), host)
    listener._parse_session(session)
    listener._parse_lap_data(frames[1], 0)
    for lap in range(2, 6):
        fake = sim.RaceSimState()
        fake.lap = lap
        assert signal.receive(sim._build_lap_data_packet(fake), time.monotonic(), "127.0.0.1") is None
        engine.tick()
        assert engine.latest_decision is None
        assert radio.get(timeout=0) is None
        assert listener.get_snapshot()["lap"] == 1
    assert "formation lap" in capsys.readouterr().out
    assert "FORMATION" in signal.preview(time.monotonic())
    session[29 + 124] = 0
    listener._parse_session(session)
    engine.tick()
    assert engine.latest_state.lap == 1
    assert engine.latest_decision is not None


def test_live_preview_tracks_braking_and_staleness():
    state = sim.RaceSimState()
    state.lap = 4
    signal = Signal(allow_local=False)
    host = "192.168.1.8"
    signal.receive(sim._build_lap_data_packet(state), 1, host)
    for speed in (180, 60, 0):
        state.speed = speed
        signal.receive(sim._build_car_telemetry_packet(state), 2, host)
        assert signal.preview(2) == f"{host} | Lap 4 | {speed} km/h"
    assert signal.preview(5) == f"{host} | Lap -- | -- km/h"
