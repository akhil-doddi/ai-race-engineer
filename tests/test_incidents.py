import socket
import struct
import threading
import time

import pytest

from check_ps5 import Signal
from src.runtime.queues import RadioWorker, RadioQueue, RadioMessage, Priority
from src.telemetry import udp_listener as udp


def frame(code=None, details=(), warnings=0, uid=101):
    buf = bytearray(45 if code else 1285)
    struct.pack_into("<HBBBBBQfIIBB", buf, 0, 2024, 24, 1, 0, 1, 3 if code else 2,
                     uid, 1., 3, 3, 6, 255)
    if code:
        buf[29:33] = code
        buf[33:33+len(details)] = bytes(details)
    else:
        buf[29+6*57+40] = warnings
    return bytes(buf)


HOST = "192.168.0.8"


def ready():
    signal = Signal(expected=HOST)
    signal.receive(frame(warnings=1), 0, HOST)
    assert not signal.alert
    return signal


@pytest.mark.parametrize("details", [(6, 14), (2, 6)])
def test_contact(details):
    signal = ready()
    event = frame(b"COLL", details)
    signal.receive(event, .2, HOST)
    assert "contact" in signal.alert
    signal.receive(event, .4, HOST)
    assert signal.alert is None
    assert "laps" in signal.missing(5.2)


@pytest.mark.parametrize("data", [
    frame(b"COLL", (4, 5)), frame(b"COLL", (6, 255)), frame(b"COLL", (6, 2))[:-1],
    frame(b"PENA", (5, 7, 8)), frame(b"PENA", (5, 17, 6)), frame(b"COLL", (6, 2), uid=88),
])
def test_unrelated_or_corrupt(data):
    signal = ready()
    signal.receive(data, .5, HOST)
    assert signal.alert is None


@pytest.mark.parametrize("reverse", [False, True])
def test_warning_once(reverse):
    signal = ready()
    packets = [frame(b"PENA", (5, 7, 6, 255, 0, 8)), frame(warnings=2)]
    if reverse:
        packets.reverse()
    signal.receive(packets[0], .1, HOST)
    assert "Track limits" in signal.alert
    signal.receive(packets[1], .3, HOST)
    assert signal.alert is None
    signal.receive(frame(warnings=2), .5, HOST)
    assert signal.alert is None
    signal.receive(frame(b"PENA", (4, 7, 6, 255, 0, 8)), .6, HOST)
    assert "Time penalty" in signal.alert


def test_invalid_lap_and_new_session():
    signal = ready()
    signal.receive(frame(b"PENA", (10, 25, 6, 255, 0, 2)), .1, HOST)
    assert "Lap invalidated" in signal.alert
    signal.receive(frame(uid=99, warnings=4), .2, HOST)
    assert signal.alert is None
    signal.receive(frame(b"COLL", (6, 5), uid=99), .3, "127.0.0.1")
    assert signal.alert is None


def test_direct_voice_skips_model():
    radio = RadioQueue()
    stop = threading.Event()
    lines = []

    def speak(text):
        lines.append(text)
        stop.set()

    radio.put(RadioMessage(Priority.NORMAL, time.time()))
    radio.put(RadioMessage(Priority.CRITICAL, time.time()-6, direct_text="Expired"))
    radio.put(RadioMessage(Priority.CRITICAL, time.time(), direct_text="Contact"))
    worker = RadioWorker(radio, speak, None, stop, None)
    worker.start()
    worker.join(timeout=1)
    assert lines == ["Contact"] and not radio.speaking.is_set()


def test_socket_alert_without_strategy(monkeypatch, capsys):
    monkeypatch.setattr(udp, "UDP_HOST", "127.0.0.1")
    monkeypatch.setattr(udp, "UDP_PORT", 0)
    received = threading.Event()
    listener = udp.UDPTelemetryListener(on_alert=lambda _: received.set())
    listener.start()
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
            for data in [frame(), frame(b"COLL", (1, 6))]:
                sender.sendto(data, listener.sock.getsockname())
            assert received.wait(1)
            assert "[ALERT] Car contact" in capsys.readouterr().out
    finally:
        listener.stop()
        listener._thread.join(3)
