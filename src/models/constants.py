"""
Shared racing constants.

WHY ONE FILE:
Compound stint tables, pit loss, and weather maps were duplicated across
simulator, udp_sender, fastf1_replay, and event_detector with slightly
different numbers. Strategy must use a single source of truth.
"""

from __future__ import annotations

# --- Tyres -----------------------------------------------------------------
# Maximum useful stint length. Used only as a fallback when we do not yet
# have enough in-stint lap times to estimate degradation from data.
COMPOUND_MAX_LAPS: dict[str, int] = {
    "Soft": 22,
    "Medium": 35,
    "Hard": 50,
    "Inter": 30,
    "Intermediate": 30,
    "Wet": 25,
    "Unknown": 35,
}

# Expected "natural" pit window (laps) — prior only, not a decision.
COMPOUND_PIT_WINDOW: dict[str, int] = {
    "Soft": 15,
    "Medium": 25,
    "Hard": 38,
    "Inter": 22,
    "Intermediate": 22,
    "Wet": 18,
    "Unknown": 25,
}

# Fallback deg (seconds of lap-time loss per lap of tyre age) when we have
# no observed pace data yet. These are conservative priors, not the model.
COMPOUND_DEG_PRIOR_S: dict[str, float] = {
    "Soft": 0.11,
    "Medium": 0.07,
    "Hard": 0.04,
    "Inter": 0.06,
    "Intermediate": 0.06,
    "Wet": 0.08,
    "Unknown": 0.07,
}

# Compound rotation preference when the planner must pick a next set.
NEXT_COMPOUND: dict[str, str] = {
    "Soft": "Medium",
    "Medium": "Hard",
    "Hard": "Medium",
    "Inter": "Inter",
    "Intermediate": "Intermediate",
    "Wet": "Wet",
}

# Visual compound IDs in F1 24 UDP.
TYRE_COMPOUND_MAP: dict[int, str] = {
    16: "Soft",
    17: "Medium",
    18: "Hard",
    7: "Inter",
    8: "Wet",
}

# --- Pit loss --------------------------------------------------------------
# Time lost vs a racing lap to enter, stop, and rejoin. Track-specific
# values beat the default when we know the circuit.
DEFAULT_PIT_LOSS_S = 21.5
TRACK_PIT_LOSS_S: dict[str, float] = {
    "monaco": 24.5,
    "monza": 19.5,
    "monza circuit": 19.5,
    "italian grand prix": 19.5,
    "silverstone": 21.0,
    "spa": 22.5,
    "spa-francorchamps": 22.5,
    "hungaroring": 21.5,
    "singapore": 23.5,
    "bahrain": 21.0,
    "catalunya": 21.5,
    "barcelona": 21.5,
    "suzuka": 22.0,
    "interlagos": 20.5,
    "austin": 21.5,
    "jeddah": 22.0,
    "miami": 21.5,
    "las vegas": 20.0,
    "yas marina": 21.0,
    "imola": 22.0,
    "zandvoort": 21.0,
    "baku": 20.5,
    "melbourne": 21.0,
    "shanghai": 21.5,
    "montreal": 18.5,
    "red bull ring": 19.5,
    "spielberg": 19.5,
    "mexico": 21.5,
    "losail": 22.0,
    "qatar": 22.0,
}

# Under SC the field is bunched and lost time is mostly the stationary stop.
SC_PIT_LOSS_FACTOR = 0.18
# VSC reduces speed everywhere; the stop still costs track position.
VSC_PIT_LOSS_FACTOR = 0.55

# --- Race phase ------------------------------------------------------------
ENDGAME_LAP_THRESHOLD = 10
ENDGAME_CRITICAL_TYRE = 15.0
SC_MIN_TYRE_AGE = 5

# --- Fastest lap (Phase 3 #7) ----------------------------------------------
# Only call it in the last N laps, and only if we are within this many
# seconds of the session best — or on a fresh enough set to actually take it.
FASTEST_LAP_ENDGAME_LAPS = 10
FASTEST_LAP_WINDOW_S = 0.40
FASTEST_LAP_MAX_AGE = 8
FASTEST_LAP_MIN_LIFE = 50.0

# --- Fuel ------------------------------------------------------------------
DEFAULT_FUEL_PER_LAP = 2.0
STARTING_FUEL_KG = 105.0

# --- ERS -------------------------------------------------------------------
# F1 24 PacketCarStatusData: ersStoreEnergy is joules. Typical usable store ~4 MJ.
ERS_CAPACITY_J = 4_000_000.0

# UDP ersDeployMode byte.
# 0 is "none" in the spec, not a dedicated harvest mode. We treat it as harvest
# because the driver is not in medium/hotlap/overtake — they are not deploying.
ERS_DEPLOY_MODE_MAP: dict[int, str] = {
    0: "none",
    1: "medium",
    2: "hotlap",
    3: "overtake",
}

# Advice → UDP ersDeployMode byte.
ERS_ADVICE_TO_UDP: dict[str, int] = {
    "HARVEST": 0,
    "BALANCED": 1,
    "DEPLOY": 2,
    "OVERTAKE": 3,
    "DUMP": 3,
}

# Store % below which we harvest unless we are being passed this corner.
ERS_CRITICAL_PCT = 12.0
# Full overtake needs enough battery to finish the move.
ERS_OVERTAKE_MIN_PCT = 30.0
# Partial deploy (cover DRS / out-lap) needs less.
ERS_DEPLOY_MIN_PCT = 15.0
# Last-N-laps dump: don't take joules home.
ERS_DUMP_LAPS = 2
ERS_DEPLOY_ENDGAME_LAPS = 5
# DRS / attack window (seconds).
ERS_ATTACK_GAP_S = 1.2
ERS_DEFEND_GAP_S = 0.9

# This-lap harvest/deploy joules are cumulative at 60 Hz. Early in the lap
# the ratio is noise. Ignore the trend until we have ~5% of a full store.
ERS_TREND_MIN_J = 200_000.0
# Instant MGU-K output that means we are still deploying, even if the
# ersDeployMode byte is 0 (none). FIA MGU-K cap is 120 kW.
ERS_MGUK_DEPLOY_W = 60_000.0
# If the car we are attacking has this much more store than us, full
# overtake is a waste — they can cover. Drop to DEPLOY.
ERS_RIVAL_BATTERY_ADVANTAGE_PCT = 20.0

# --- Weather (F1 24 PacketSessionData weather byte) ------------------------
WEATHER_MAP: dict[int, str] = {
    0: "clear",
    1: "light_cloud",
    2: "overcast",
    3: "light_rain",
    4: "heavy_rain",
    5: "storm",
}

# --- UDP -------------------------------------------------------------------
UDP_HEADER_FMT = "<HBBBBBQfIIBB"
UDP_HEADER_SIZE = 29
PACKET_ID_SESSION = 1
PACKET_ID_LAP_DATA = 2
PACKET_ID_CAR_TELEMETRY = 6
PACKET_ID_CAR_STATUS = 7
PACKET_ID_CAR_DAMAGE = 10
PACKET_ID_SESSION_HISTORY = 11

# CarStatusData (F1 24), 55 bytes. After vehicleFiaFlags the spec is three
# floats (ICE power W, MGU-K power W, ERS store J), NOT two uint16s then a
# float. The old `<...bHHfBfffB>` 51-byte layout shifted every ERS field
# on live PS5 packets.
UDP_CAR_STATUS_FMT = "<BBBBBfffHHBBHBBBbfffBfffB"

# F1 24 packet 10: 22 rows after the 29-byte header. Wheel order RL, RR, FL, FR.
UDP_CAR_DAMAGE_FMT = "<4f26x"  # skip the 26 non-wear fields
