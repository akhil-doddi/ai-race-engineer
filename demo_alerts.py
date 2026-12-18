"""Offline alert demo only. No game connection, network traffic or API key."""
import argparse
import struct
import subprocess
import sys

from check_ps5 import Signal


def demo():
    signal = Signal()
    for i, (code, details) in enumerate([
        (None, ()),
        (b"COLL", (3, 7)),
        (b"PENA", (5, 7, 3, 255, 0, 2, 0)),
        (b"PENA", (10, 25, 3, 255, 0, 3, 0)),
    ]):
        packet = bytearray(45 if code else 1285)
        struct.pack_into("<HBBBBBQfIIBB", packet, 0, 2024, 24, 1, 0, 1,
                         3 if code else 2, 2024, float(i), i, i, 3, 255)
        if code:
            packet[29:33] = code
            packet[33:33+len(details)] = bytes(details)
        signal.receive(packet, float(i), "127.0.0.1")
        if signal.alert:
            yield signal.alert


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--silent", action="store_true")
    args = parser.parse_args()
    for line in demo():
        print("[OFFLINE DEMO]", line, flush=True)
        if sys.platform == "darwin" and not args.silent:
            subprocess.run(["say", line], check=True)
