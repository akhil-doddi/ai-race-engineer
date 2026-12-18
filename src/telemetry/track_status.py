"""Decode track status without loading the optional history package."""

# FastF1 TrackStatus is often concatenated ("14", "26", "67").
# A full-string lookup misses SC/VSC. Inspect each character with priority.
TRACK_STATUS_PRIORITY = (
    ("4", "safety_car"),
    ("5", "safety_car"),
    ("6", "virtual_safety_car"),
    ("7", "virtual_safety_car"),
    ("2", "yellow"),
    ("1", "green"),
)


def parse_track_status(raw) -> str:
    codes = set(str(raw or "1").strip())
    for token, label in TRACK_STATUS_PRIORITY:
        if token in codes:
            return label
    return "green"
