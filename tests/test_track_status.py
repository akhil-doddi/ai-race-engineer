"""FastF1 TrackStatus parsing and P1 gap honesty."""

import sys
import os
import struct

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from src.telemetry.fastf1_replay import parse_track_status
from src.telemetry.udp_listener import UDPTelemetryListener, HEADER_FMT, HEADER_SIZE, SESSION_SC_OFFSET


class TestParseTrackStatus:
    def test_green(self):
        assert parse_track_status("1") == "green"

    def test_concatenated_sc_not_green(self):
        """The original bug: '14' looked up as a whole string and fell through to green."""
        assert parse_track_status("14") == "safety_car"

    def test_vsc_in_concat(self):
        assert parse_track_status("26") == "virtual_safety_car"

    def test_sc_beats_yellow(self):
        assert parse_track_status("24") == "safety_car"

    def test_empty_is_green(self):
        assert parse_track_status("") == "green"
        assert parse_track_status(None) == "green"

    def test_red_flag_codes(self):
        assert parse_track_status("5") == "safety_car"


class TestUdpSessionSc:
    def _header(self, packet_id=1, player=0):
        # packetFormat, year, maj, min, ver, packetId, uid, sessionTime, frame, overall, player, secondary
        return struct.pack(HEADER_FMT, 2024, 24, 1, 0, 1, packet_id, 1, 0.0, 1, 1, player, 255)

    def test_safety_car_byte_at_offset_124(self):
        listener = UDPTelemetryListener()
        payload = bytearray(SESSION_SC_OFFSET + 2)
        payload[0] = 0  # weather = clear (must NOT be treated as SC)
        payload[1] = 40  # track temp
        payload[2] = 25  # air temp
        payload[3] = 53  # total laps
        payload[SESSION_SC_OFFSET] = 1  # full SC
        packet = self._header() + bytes(payload)
        listener._parse_session(packet)
        snap = listener.get_snapshot()
        assert snap["track_status"] == "safety_car"
        assert snap["weather"] == "clear"
        assert snap["total_laps"] == 53

    def test_vsc_byte(self):
        listener = UDPTelemetryListener()
        payload = bytearray(SESSION_SC_OFFSET + 2)
        payload[3] = 53
        payload[SESSION_SC_OFFSET] = 2
        listener._parse_session(self._header() + bytes(payload))
        assert listener.get_snapshot()["track_status"] == "virtual_safety_car"

    def test_weather_byte_is_not_sc(self):
        listener = UDPTelemetryListener()
        payload = bytearray(SESSION_SC_OFFSET + 2)
        payload[0] = 1  # light cloud — used to be the fake SC signal
        payload[3] = 53
        payload[SESSION_SC_OFFSET] = 0
        listener._parse_session(self._header() + bytes(payload))
        snap = listener.get_snapshot()
        assert snap["track_status"] == "green"
        assert snap["weather"] == "light_cloud"
