"""
src/telemetry/udp_listener.py

Phase 2 telemetry source: receives live UDP packets from the F1 game on PS5.

HOW IT WORKS (big picture):
The F1 game on PS5 broadcasts packets over your home network to a target IP
and port that you configure in the game settings. This file opens a UDP socket
on that port and listens for those packets. Every packet has a 29-byte header
that tells us what TYPE of packet it is — lap data, car status, fuel, etc.
We route each packet type to its own parser and update our shared data dict.

WHY UDP (not TCP)?
The game sends telemetry at up to 60 packets per second. Speed matters more
than reliability here. If one packet is lost, the next one arrives 16ms later
and overwrites it anyway. TCP's handshaking and retry logic would introduce
unacceptable latency.

PACKET IDs WE CARE ABOUT (Codemasters F1 24 spec):
  ID 1  — PacketSessionData    → total_laps, session type
  ID 2  — PacketLapData        → lap number, position, lap times, gaps
  ID 6  — PacketCarTelemetryData → speed, gear, DRS
  ID 7  — PacketCarStatusData  → fuel, tyre compound, tyre age
  ID 10 — PacketCarDamageData  → tyre wear (%)

HOW TO ACTIVATE ON PS5:
  1. PS5: F1 24 → Settings → Telemetry Settings
  2. UDP Telemetry: ON
  3. Broadcast IP: your PC's local IP (e.g. 192.168.1.42)
  4. Port: 20777
  5. Format: 2024
  In src/main.py: choose 'u' for UDP when asked for telemetry source.

INTERFACE CONTRACT:
get_snapshot() returns the same dict shape as TelemetrySimulator.get_snapshot().
This is the architectural guarantee that lets us swap Phase 1 → Phase 2 in 2 lines.

REFERENCE: https://answers.ea.com/t5/General-Discussion/F1-24-UDP-Specification/td-p/13745220
"""

import socket
from check_ps5 import Signal
import struct
import threading
import time

from config.settings import UDP_HOST, UDP_PORT, TOTAL_LAPS, BASE_LAP_TIME
from src.models.constants import (
    ERS_CAPACITY_J, TYRE_COMPOUND_MAP, WEATHER_MAP, UDP_CAR_STATUS_FMT, UDP_CAR_DAMAGE_FMT,
)


# ---------------------------------------------------------------------------
# STRUCT FORMATS — each matches the C struct layout in the F1 24 UDP spec.
# '<' prefix = little-endian (Intel byte order, which the game uses).
# ---------------------------------------------------------------------------

# PacketHeader: 29 bytes, present at the start of every packet.
# Fields: packetFormat, gameYear, gameMajorVersion, gameMinorVersion,
#         packetVersion, packetId, sessionUID, sessionTime,
#         frameIdentifier, overallFrameIdentifier,
#         playerCarIndex, secondaryPlayerCarIndex
HEADER_FMT  = "<HBBBBBQfIIBB"
HEADER_SIZE = struct.calcsize(HEADER_FMT)   # 29 bytes

# Session data — first 4 bytes after the header:
# weather(B), trackTemperature(b), airTemperature(b), totalLaps(B)
SESSION_EARLY_FMT  = "<BbbB"
SESSION_EARLY_SIZE = struct.calcsize(SESSION_EARLY_FMT)   # 4 bytes

# Byte offset from the END of the header to the safetyCarStatus field.
#
# PacketSessionData layout (F1 24 spec):
#   weather(B) trackTemp(b) airTemp(b) totalLaps(B)   =  4 bytes
#   trackLength(H)                                     =  2 bytes
#   sessionType(B) trackId(b) formula(B)               =  3 bytes
#   sessionTimeLeft(H) sessionDuration(H)              =  4 bytes
#   pitSpeedLimit(B) gamePaused(B) isSpectating(B)
#   spectatorCarIndex(B) sliProNativeSupport(B)
#   numMarshalZones(B)                                 =  6 bytes
#   marshalZones[21]  (each: float zoneStart + int8 zoneFlag = 5 bytes)
#                                                      = 105 bytes
#   ─────────────────────────────────────────────────────────────
#   safetyCarStatus(B)                                 at offset 124
#
# safetyCarStatus values (F1 24 spec):
#   0 = No safety car
#   1 = Full safety car
#   2 = Virtual safety car (VSC)
#   3 = Formation lap safety car (hold race strategy)
SESSION_SC_OFFSET = 124

# LapData: 57 bytes per car, 22 cars in the array.
# Contains position, current lap, lap times, gaps, pit status.
LAP_DATA_FMT  = "<IIHBHBHBHBfffBBBBBBBBBBBBBBBHHBfB"
LAP_DATA_SIZE = struct.calcsize(LAP_DATA_FMT)   # 57 bytes

# CarTelemetryData: 60 bytes per car.
# Contains speed, throttle, brake, steer, gear, DRS, tyre temps.
CAR_TELEMETRY_FMT  = "<HfffBbHBBHHHHHBBBBBBBBHffffBBBB"
CAR_TELEMETRY_SIZE = struct.calcsize(CAR_TELEMETRY_FMT)   # 60 bytes

# CarStatusData: F1 24 — ICE/MGU-K power are floats (W), then ERS store (J).
CAR_STATUS_FMT  = UDP_CAR_STATUS_FMT
CAR_STATUS_SIZE = struct.calcsize(CAR_STATUS_FMT)

# CarDamageData: 42 bytes per car.
# Contains tyre wear (%) for all 4 corners.
CAR_DAMAGE_FMT  = UDP_CAR_DAMAGE_FMT
CAR_DAMAGE_SIZE = struct.calcsize(CAR_DAMAGE_FMT)   # 42 bytes

# Packet ID constants — matches the spec's packetId field in the header.
PACKET_ID_SESSION     = 1
PACKET_ID_LAP_DATA    = 2
PACKET_ID_CAR_TELEMETRY = 6
PACKET_ID_CAR_STATUS  = 7
PACKET_ID_CAR_DAMAGE  = 10

# Visual tyre compound IDs (F1 24 spec) → human-readable names.
# Imported from src.models.constants (TYRE_COMPOUND_MAP).


class UDPTelemetryListener:
    """
    Listens for F1 24 UDP telemetry packets and exposes a get_snapshot() interface
    identical to TelemetrySimulator — so main.py works without any changes.

    Lifecycle:
        listener = UDPTelemetryListener()
        listener.start()          # opens socket, starts background thread
        snap = listener.get_snapshot()
        listener.stop()           # closes socket, thread exits
    """

    def __init__(self, *, expected=None, allow_local=True, on_alert=None):
        self.on_alert = on_alert
        self.running = False
        self._signal = Signal(expected=expected, allow_local=allow_local)
        self._reported = set()
        self._signal_lock = threading.Lock()
        self.sock    = None
        self.emulates_pits = False
        self.source_name = "udp"

        # Data store — populated by packet parsers, read by get_snapshot().
        # Pre-filled with safe defaults so the system doesn't crash during
        # the first few seconds before packets arrive.
        self.data = {
            "lap":            1,
            "total_laps":     TOTAL_LAPS,
            "laps_remaining": TOTAL_LAPS - 1,
            "position":       10,
            "gap_ahead":      0.0,
            "gap_behind":     0.0,
            "tire_compound":  "Medium",
            "tire_wear":      100.0,
            "tire_age_laps":  0,
            "fuel":           100.0,
            "fuel_per_lap":   2.0,
            "last_lap_time":  self._fmt_laptime(BASE_LAP_TIME),
            "last_lap_seconds": BASE_LAP_TIME,
            "best_lap_time":  self._fmt_laptime(BASE_LAP_TIME),
            "lap_delta":      "+0.000",
            "speed":          0,
            "gear":           1,
            "drs":            False,
            "track_status":   "green",   # "green" | "safety_car" | "virtual_safety_car"
            "source":         "udp",
            "pit_status":     0,
            "num_pit_stops":  0,
            "pit_this_lap":   False,
            "weather":        "clear",
            "track_temp":     None,
            "air_temp":       None,
            "raining":        False,
            "ers_percent":    None,
            "ers_deploy_mode": None,
            "ers_harvested_j": None,
            "ers_deployed_j": None,
            "ers_mguk_w":     None,
            "fuel_mix":       None,
            "drs_allowed":    False,
            "wear_fl":        0.0,
            "wear_fr":        0.0,
            "wear_rl":        0.0,
            "wear_rr":        0.0,
            "tyre_temps":     None,
            "rivals":         [],
            "session_fastest_lap": None,
        }

        # Per-car cache used to build the rivals list (index → dict).
        self._cars: dict[int, dict] = {}
        self._prev_pit_status = 0
        self._pit_this_lap_until = 0

        # best_lap_secs tracks personal best for delta calculation.
        self._best_lap_secs: float = BASE_LAP_TIME

        # Lock prevents main thread reading data while background thread writes it.
        # Without this, a get_snapshot() call mid-write could return corrupted data.
        self._lock = threading.Lock()

    # -----------------------------------------------------------------------
    # Public interface (same as TelemetrySimulator)
    # -----------------------------------------------------------------------

    def start(self):
        """Open the UDP socket and start the background listener thread."""
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        # SO_REUSEADDR lets us restart the listener without waiting for OS timeout
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind((UDP_HOST, UDP_PORT))
        # 2-second receive timeout so the thread can check self.running and exit cleanly
        self.sock.settimeout(2.0)

        self.running = True
        self._thread = threading.Thread(target=self._listen_loop, daemon=True)
        self._thread.start()
        print(f"📡 UDP listener bound to port {UDP_PORT} — waiting for telemetry...")

    def stop(self):
        """Stop the listener thread and close the socket."""
        self.running = False
        if self.sock:
            self.sock.close()

    def get_snapshot(self) -> dict:
        """
        Return a frozen copy of the current telemetry state.
        Thread-safe: acquires lock so the caller never sees a half-written update.
        """
        with self._signal_lock, self._lock:
            snapshot = self.data.copy()
            if self.running:
                snapshot["udp_sender"] = self._signal.identity[0] if self._signal.identity else None
                snapshot["udp_missing"] = self._signal.missing(time.monotonic())
            return snapshot

    # -----------------------------------------------------------------------
    # Background listener loop
    # -----------------------------------------------------------------------

    def _listen_loop(self):
        """
        Main loop — runs in background thread.
        Receives raw UDP bytes, reads the header, routes to the right parser.
        """
        while self.running:
            try:
                # Receive up to 4096 bytes (largest F1 packet is ~1464 bytes)
                raw_bytes, peer = self.sock.recvfrom(4096)
            except socket.timeout:
                # Normal — fires every 2 seconds when no packet received.
                # Lets us check self.running so stop() works cleanly.
                continue
            except OSError:
                # Socket was closed by stop() — exit thread.
                break

            with self._signal_lock:
                result = self._signal.receive(raw_bytes, time.monotonic(), peer[0])
                if result is None:
                    for reason in ("Ignored local test sender", "Ignored different sender IP"):
                        if self._signal.errors[reason] and reason not in self._reported:
                            print(reason, flush=True)
                            self._reported.add(reason)
                    continue
                kind, slot = result
                alert = self._signal.alert
                if kind == PACKET_ID_SESSION:
                    self._parse_session(raw_bytes)
                elif kind == PACKET_ID_LAP_DATA:
                    self._parse_lap_data(raw_bytes, slot)
                elif kind == PACKET_ID_CAR_TELEMETRY:
                    self._parse_car_telemetry(raw_bytes, slot)
                elif kind == PACKET_ID_CAR_STATUS:
                    self._parse_car_status(raw_bytes, slot)
                elif kind == PACKET_ID_CAR_DAMAGE:
                    self._parse_car_damage(raw_bytes, slot)

            if alert:
                print("[ALERT]", alert, flush=True)
                if self.on_alert:
                    self.on_alert(alert)

    # -----------------------------------------------------------------------
    # Packet parsers — one per packet type
    # -----------------------------------------------------------------------

    def _parse_session(self, data: bytes):
        """
        ID 1 — PacketSessionData.
        Extracts total_laps and safety car status. Arrives once per second.

        SC DETECTION — WHY WE DON'T USE THE WEATHER BYTE:
        The original implementation repurposed the weather byte to carry SC state
        from udp_sender.py (weather=1 = safety car). This worked for the simulator
        but caused false SC triggers on real PS5 data because the game encodes
        actual weather in that byte (1 = light cloud, not safety car).

        The real field is safetyCarStatus at offset SESSION_SC_OFFSET (124 bytes)
        after the header. We read it directly and map to three states:
          0 = green flag
          1 = full safety car  → "safety_car"
          2 = virtual SC (VSC) → "virtual_safety_car"
          3 = formation lap SC → "formation" (hold race strategy)

        udp_sender.py now writes safetyCarStatus at the correct offset so it
        works with this reader. The weather byte in udp_sender is always 0 (clear).
        """
        offset = HEADER_SIZE
        if len(data) < offset + SESSION_EARLY_SIZE:
            return
        try:
            weather, track_temp, air_temp, total_laps = struct.unpack_from(
                SESSION_EARLY_FMT, data, offset
            )

            # Read safetyCarStatus from its correct position in the packet.
            # If the packet is too short (malformed / old format), fall back to
            # the weather byte trick used by older udp_sender builds.
            sc_abs_offset = HEADER_SIZE + SESSION_SC_OFFSET
            if len(data) >= sc_abs_offset + 1:
                sc_byte = struct.unpack_from("<B", data, sc_abs_offset)[0]
                if sc_byte == 2:
                    track_status = "virtual_safety_car"
                elif sc_byte == 3:
                    track_status = "formation"
                elif sc_byte == 1:
                    track_status = "safety_car"
                else:
                    track_status = "green"
            else:
                # Short packet — legacy fallback (udp_sender < v0.3.5)
                track_status = "safety_car" if weather == 1 else "green"

            with self._lock:
                if total_laps > 0:
                    self.data["total_laps"] = int(total_laps)
                self.data["track_status"] = track_status
                self.data["weather"] = WEATHER_MAP.get(int(weather), "clear")
                self.data["track_temp"] = float(track_temp)
                self.data["air_temp"] = float(air_temp)
                self.data["raining"] = int(weather) >= 3
        except struct.error:
            pass

    def _parse_lap_data(self, data: bytes, player_idx: int):
        """
        ID 2 — PacketLapData.
        Contains 22 LapData structs (one per car on grid).
        We extract the player's own entry and optionally the car behind us.

        Key fields extracted:
          - currentLapNum  → lap number
          - carPosition    → race position
          - lastLapTimeInMS → last completed lap time
          - deltaToCarInFrontInMS → gap ahead in ms
          We find gap_behind by locating the car whose position = ours + 1.
        """
        # LapData array starts right after the header
        array_offset = HEADER_SIZE

        # Minimum size check: need at least (player_idx + 1) entries
        min_required = array_offset + (player_idx + 1) * LAP_DATA_SIZE
        if len(data) < min_required:
            return

        # Parse every car's LapData entry (we need position array for gap_behind calc)
        all_laps = []
        for i in range(22):
            offset = array_offset + i * LAP_DATA_SIZE
            if offset + LAP_DATA_SIZE > len(data):
                break
            try:
                entry = struct.unpack_from(LAP_DATA_FMT, data, offset)
                all_laps.append(entry)
            except struct.error:
                all_laps.append(None)

        if player_idx >= len(all_laps) or all_laps[player_idx] is None:
            return

        p = all_laps[player_idx]

        # Unpack the fields we care about by index position in the struct tuple.
        # Indices (0-based): 0=lastLapTimeInMS, 1=currentLapTimeInMS,
        # 2=sector1TimeMS, 3=sector1Min, 4=sector2TimeMS, 5=sector2Min,
        # 6=deltaToCarInFrontMS, 7=deltaToCarFrontMin, 8=deltaToLeaderMS, 9=deltaToLeaderMin
        # 10=lapDistance, 11=totalDistance, 12=safetyCarDelta,
        # 13=carPosition, 14=currentLapNum, ...
        last_lap_ms    = p[0]
        delta_front_ms = p[6] + 60000 * p[7]
        car_position   = p[13]
        current_lap    = p[14]
        pit_status     = p[15] if len(p) > 15 else 0
        num_pit_stops  = p[16] if len(p) > 16 else 0
        our_leader_ms  = p[8] + (p[9] * 60000 if len(p) > 9 else 0)

        # Convert milliseconds → seconds. P1 / no car ahead → 0, never a fake gap.
        gap_ahead = round(delta_front_ms / 1000.0, 1) if car_position > 1 else 0.0

        # Find the car behind us: the car whose carPosition = player_position + 1
        gap_behind = 0.0
        rivals = []
        for idx, entry in enumerate(all_laps):
            if entry is None:
                continue
            pos = entry[13]
            if pos <= 0:
                continue
            their_leader = entry[8] + (entry[9] * 60000 if len(entry) > 9 else 0)
            gap_to_us = round((their_leader - our_leader_ms) / 1000.0, 2)
            pit_st = entry[15] if len(entry) > 15 else 0
            n_pits = entry[16] if len(entry) > 16 else 0
            last_ms = entry[0]
            cached = self._cars.get(idx, {})
            if pos == car_position + 1:
                gap_behind = round((entry[6] + 60000 * entry[7]) / 1000.0, 1)
            if pos != car_position:
                rivals.append({
                    "position": pos,
                    "gap_to_us": gap_to_us,
                    "compound": cached.get("compound"),
                    "tyre_age": cached.get("tyre_age"),
                    "last_lap_seconds": (last_ms / 1000.0) if last_ms else None,
                    "num_pit_stops": n_pits,
                    "in_pits": pit_st != 0,
                    "ers_percent": cached.get("ers_percent"),
                })
            self._cars[idx] = {
                **cached,
                "position": pos,
                "pit_status": pit_st,
                "num_pit_stops": n_pits,
            }

        rivals.sort(key=lambda r: r["position"])

        completed_laps_ms = [
            entry[0] for entry in all_laps
            if entry is not None and entry[0] > 0
        ]
        session_fl = (
            round(min(completed_laps_ms) / 1000.0, 3) if completed_laps_ms else None
        )

        # Format last lap time as M:SS.mmm (only if a lap has been completed)
        if last_lap_ms > 0:
            last_lap_secs = last_lap_ms / 1000.0
            last_lap_str  = self._fmt_laptime(last_lap_secs)

            # Update personal best
            if last_lap_secs < self._best_lap_secs:
                self._best_lap_secs = last_lap_secs
                delta_str = "-{:.3f}".format(self._best_lap_secs - last_lap_secs)
            else:
                delta_str = "+{:.3f}".format(last_lap_secs - self._best_lap_secs)
        else:
            last_lap_str = self.data["last_lap_time"]
            delta_str    = self.data["lap_delta"]

        with self._lock:
            pit_this_lap = False
            if pit_status > 0 and self._prev_pit_status == 0:
                pit_this_lap = True
            self._prev_pit_status = pit_status
            if pit_this_lap:
                self._pit_this_lap_until = int(current_lap)
            elif int(current_lap) != self._pit_this_lap_until:
                pit_this_lap = False
            else:
                pit_this_lap = True

            self.data["lap"]            = int(current_lap)
            self.data["laps_remaining"] = max(0, self.data["total_laps"] - int(current_lap))
            self.data["position"]       = int(car_position)
            self.data["gap_ahead"]      = gap_ahead
            self.data["gap_behind"]     = gap_behind
            self.data["last_lap_time"]  = last_lap_str
            self.data["last_lap_seconds"] = last_lap_ms / 1000.0 if last_lap_ms > 0 else self.data.get("last_lap_seconds")
            self.data["best_lap_time"]  = self._fmt_laptime(self._best_lap_secs)
            self.data["lap_delta"]      = delta_str
            self.data["pit_status"]     = int(pit_status)
            self.data["num_pit_stops"]  = int(num_pit_stops)
            self.data["pit_this_lap"]   = pit_this_lap
            self.data["rivals"]         = rivals
            self.data["session_fastest_lap"] = session_fl

    def _parse_car_telemetry(self, data: bytes, player_idx: int):
        """
        ID 6 — PacketCarTelemetryData.
        Contains speed, throttle, brake, steer, gear, DRS for each car.

        Fields extracted:
          - speed (uint16, km/h)
          - gear  (int8, 1-8, 0=neutral, -1=reverse)
          - drs   (uint8, 0=off, 1=on)
        """
        # CarTelemetryData array starts at HEADER_SIZE
        offset = HEADER_SIZE + player_idx * CAR_TELEMETRY_SIZE
        if offset + CAR_TELEMETRY_SIZE > len(data):
            return
        try:
            t = struct.unpack_from(CAR_TELEMETRY_FMT, data, offset)
        except struct.error:
            return

        # Struct tuple indices for CarTelemetryData:
        # 0=speed, 1=throttle, 2=steer, 3=brake, 4=clutch, 5=gear, 6=engineRPM,
        # 7=drs, 8=revLightsPercent, 9=revLightsBitValue, 10-13=brakesTemp[4],
        # 14-17=tyresSurfaceTemp[4], 18-21=tyresInnerTemp[4], 22=engineTemp,
        # 23-26=tyresPressure[4], 27-30=surfaceType[4]
        speed = t[0]
        gear  = t[5]   # int8: 1-8 = forward gears, 0 = neutral, -1 = reverse
        drs   = bool(t[7])   # 0 = off, 1 = on
        # tyresSurfaceTemp[4] at indices 14-17 in the unpacked tuple
        surface = [t[i] for i in (14, 15, 16, 17)] if len(t) > 17 else []
        surface_avg = sum(surface) / 4.0 if surface else None

        with self._lock:
            self.data["speed"] = int(speed)
            self.data["gear"]  = int(gear)
            self.data["drs"]   = drs
            if surface_avg is not None:
                self.data["tyre_temps"] = round(float(surface_avg), 1)

    def _parse_car_status(self, data: bytes, player_idx: int):
        """
        ID 7 — PacketCarStatusData.
        Contains fuel load, tyre compound, tyre age, and fuel remaining in laps.

        Fields extracted:
          - fuelInTank          → fuel (kg remaining)
          - fuelRemainingLaps   → used to compute fuel_per_lap
          - visualTyreCompound  → tire_compound (Soft/Medium/Hard/Inter/Wet)
          - tyresAgeLaps        → tire_age_laps
        """
        offset = HEADER_SIZE + player_idx * CAR_STATUS_SIZE
        if offset + CAR_STATUS_SIZE > len(data):
            return
        try:
            s = struct.unpack_from(CAR_STATUS_FMT, data, offset)
        except struct.error:
            return

        # Struct tuple indices for CarStatusData:
        # 0=tractionControl, 1=antiLockBrakes, 2=fuelMix, 3=frontBrakeBias,
        # 4=pitLimiterStatus, 5=fuelInTank, 6=fuelCapacity, 7=fuelRemainingLaps,
        # 8=maxRPM, 9=idleRPM, 10=maxGears, 11=drsAllowed,
        # 12=drsActivationDistance, 13=actualTyreCompound, 14=visualTyreCompound,
        # 15=tyresAgeLaps, 16=vehicleFiaFlags, 17=enginePowerICE,
        # 18=enginePowerMGUK, 19=ersStoreEnergy, 20=ersDeployMode,
        # 21=ersHarvestedThisLapMGUK, 22=ersHarvestedThisLapMGUH,
        # 23=ersDeployedThisLap, 24=networkPaused
        fuel_mix             = int(s[2]) if len(s) > 2 else None
        fuel_in_tank         = s[5]
        fuel_remaining_laps  = s[7]
        visual_tyre_compound = s[14]
        tyre_age_laps        = s[15]
        drs_allowed          = bool(s[11]) if len(s) > 11 else False
        ers_mguk_w           = s[18] if len(s) > 18 else None
        ers_store            = s[19] if len(s) > 19 else None
        ers_mode             = s[20] if len(s) > 20 else None
        harvested_mguk       = s[21] if len(s) > 21 else None
        harvested_mguh       = s[22] if len(s) > 22 else None
        deployed_j           = s[23] if len(s) > 23 else None

        compound_name = TYRE_COMPOUND_MAP.get(visual_tyre_compound, "Unknown")

        fuel_per_lap = round(fuel_in_tank / fuel_remaining_laps, 2) \
                       if fuel_remaining_laps > 0 else self.data["fuel_per_lap"]

        ers_pct = None
        if ers_store is not None and ers_store >= 0:
            ers_pct = round(min(100.0, max(0.0, float(ers_store) / ERS_CAPACITY_J * 100.0)), 1)
        harvested_j = None
        if harvested_mguk is not None or harvested_mguh is not None:
            harvested_j = float(harvested_mguk or 0) + float(harvested_mguh or 0)

        # Parse every car's status so rivals have compound, age, and ERS store.
        array_offset = HEADER_SIZE
        for i in range(22):
            off = array_offset + i * CAR_STATUS_SIZE
            if off + CAR_STATUS_SIZE > len(data):
                break
            try:
                cs = struct.unpack_from(CAR_STATUS_FMT, data, off)
            except struct.error:
                continue
            vis = cs[14]
            age = cs[15]
            store = cs[19] if len(cs) > 19 else None
            rival_pct = None
            if store is not None and store >= 0:
                rival_pct = round(
                    min(100.0, max(0.0, float(store) / ERS_CAPACITY_J * 100.0)), 1
                )
            self._cars[i] = {
                **self._cars.get(i, {}),
                "compound": TYRE_COMPOUND_MAP.get(vis, "Unknown"),
                "tyre_age": int(age),
                "ers_percent": rival_pct,
            }

        with self._lock:
            self.data["fuel"]          = round(float(fuel_in_tank), 1)
            self.data["fuel_per_lap"]  = float(fuel_per_lap)
            self.data["tire_compound"] = compound_name
            self.data["tire_age_laps"] = int(tyre_age_laps)
            self.data["drs_allowed"]   = drs_allowed
            self.data["fuel_mix"]      = fuel_mix
            self.data["ers_percent"]   = ers_pct
            self.data["ers_deploy_mode"] = ers_mode
            self.data["ers_harvested_j"] = harvested_j
            self.data["ers_deployed_j"] = float(deployed_j) if deployed_j is not None else None
            self.data["ers_mguk_w"]    = float(ers_mguk_w) if ers_mguk_w is not None else None

    def _parse_car_damage(self, data: bytes, player_idx: int):
        """
        ID 10 — PacketCarDamageData.
        Contains tyre wear for all 4 corners plus various damage percentages.

        Fields extracted:
          - tyresWear[4] → average across 4 corners → tire_wear (% life remaining)

        NOTE: In the F1 24 spec, tyresWear represents WEAR ACCUMULATED (0% = new,
        100% = destroyed). We convert to LIFE REMAINING to match our race_state
        convention (100% = new, 0% = gone).
        """
        if len(data) != HEADER_SIZE + 22 * CAR_DAMAGE_SIZE or not 0 <= player_idx < 22:
            return
        offset = HEADER_SIZE + player_idx * CAR_DAMAGE_SIZE
        tyre_wear_rl, tyre_wear_rr, tyre_wear_fl, tyre_wear_fr = struct.unpack_from(
            CAR_DAMAGE_FMT, data, offset
        )

        # Average the 4 corners for a single representative wear number.
        # Convert from "wear accumulated" to "life remaining".
        avg_wear_pct    = (tyre_wear_fl + tyre_wear_fr + tyre_wear_rl + tyre_wear_rr) / 4.0
        life_remaining  = round(100.0 - avg_wear_pct, 1)
        life_remaining  = max(0.0, min(100.0, life_remaining))  # clamp to [0, 100]

        with self._lock:
            self.data["tire_wear"] = life_remaining
            self.data["wear_fl"] = round(float(tyre_wear_fl), 1)
            self.data["wear_fr"] = round(float(tyre_wear_fr), 1)
            self.data["wear_rl"] = round(float(tyre_wear_rl), 1)
            self.data["wear_rr"] = round(float(tyre_wear_rr), 1)

    # -----------------------------------------------------------------------
    # Helpers
    # -----------------------------------------------------------------------

    @staticmethod
    def _fmt_laptime(seconds: float) -> str:
        """Convert raw seconds to M:SS.mmm display format. e.g. 92.456 → '1:32.456'"""
        mins = int(seconds // 60)
        secs = seconds % 60
        return f"{mins}:{secs:06.3f}"
