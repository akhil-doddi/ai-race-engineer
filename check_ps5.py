"""F1 24 receiver check. Run with Python 3.10+ on the computer beside the PS5."""
import argparse
from ipaddress import IPv4Address
import socket
import struct
import time
from collections import Counter

NAMES = {1: "session", 2: "laps", 6: "car telemetry", 7: "car status", 10: "tyre damage"}
# The simulator sends a shortened session ending after safetyCarStatus.
LENGTHS = {2: 1285, 6: 1352, 7: 1239, 10: 953}
HEADER = struct.Struct("<HBBBBBQfIIBB")


def console_ip(value):
    try:
        ip = IPv4Address(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("Enter the PS5's IPv4 address") from exc
    if ip.is_loopback or ip.is_unspecified or ip.is_multicast or int(ip) == 0xffffffff:
        raise argparse.ArgumentTypeError("Use the PS5's LAN IPv4 address")
    return str(ip)


PENALTIES = {
    0: "Drive-through penalty", 1: "Stop-go penalty", 2: "Grid penalty",
    3: "Penalty reminder", 4: "Time penalty", 5: "Warning", 6: "Disqualified",
    10: "Lap invalidated", 11: "This and next lap invalidated",
    12: "Lap invalidated", 13: "This and next lap invalidated",
    14: "This and previous lap invalidated", 15: "This and previous lap invalidated",
}


class Incidents:
    """Packet 3 events plus packet 2's cumulative track-limits counter."""
    def __init__(self):
        self.warnings = None
        self.last = {}
        self.last_warning = None

    def read(self, data, kind, slot, now):
        if kind == 2:
            count = data[HEADER.size + 57 * slot + 40]
            previous, self.warnings = self.warnings, count
            if previous is None or count <= previous:
                return
            source = "counter"
            line = f"Track limits warning. Corner-cutting warnings: {count}."
        elif kind == 3:
            code = data[29:33]
            if code == b"COLL":
                a, b = data[33:35]
                if slot not in (a, b) or a == b or max(a, b) >= 22:
                    return
                key = ("contact", min(a, b), max(a, b))
                line = "Car contact detected. Check the car."
            elif code == b"PENA":
                penalty, reason, car, other, _, lap, _ = data[33:40]
                if car != slot:
                    return
                if reason in (7, 8, 9, 25, 26, 27, 28, 29):
                    cause = "Track limits"
                elif reason in (3, 4, 5, 6, 35):
                    cause = "Collision"
                else:
                    return
                key = (penalty, reason, other, lap)
                line = f"{cause}. {PENALTIES.get(penalty, 'Steward decision')}. "
                if lap:
                    line += f"Lap {lap}."
                line = line.strip()
            else:
                return
            self.last = {k: t for k, t in self.last.items() if now - t < 1.5}
            if key in self.last:
                return
            self.last[key] = now
            if code != b"PENA" or penalty != 5 or cause != "Track limits":
                return line
            source = "event"
        else:
            return
        # Merge matching counter/event reports in either arrival order.
        if self.last_warning:
            previous_source, when = self.last_warning
            if previous_source != source and now - when < 1.5:
                self.last_warning = None
                return
        self.last_warning = (source, now)
        return line


class Signal:
    def __init__(self, expected=None, allow_local=True):
        self.expected = expected
        self.allow_local = allow_local
        self.counts = Counter()
        self.last = {}
        self.identity = None
        self.errors = Counter()
        self.sample = {}
        self.incidents = Incidents()
        self.alert = None

    def receive(self, data, now, host):
        self.alert = None
        if not self.allow_local and host.startswith("127."):
            self.errors["Ignored local test sender"] += 1
            return None
        if self.expected and host != self.expected:
            self.errors["Ignored different sender IP"] += 1
            return None
        if len(data) < HEADER.size:
            self.errors["Short datagram"] += 1
            return None
        h = HEADER.unpack_from(data)
        kind, uid, slot = h[5], h[6], h[10]
        if h[0] != 2024:
            self.errors[f"Unexpected format {h[0]} (select 2024)"] += 1
            return None
        # Events are sporadic. Never count them toward the five periodic streams.
        if kind == 3:
            if len(data) != 45 or slot >= 22 or h[4] != 1:
                self.errors["Invalid event packet"] += 1
                return None
            if self.identity != (host, uid, slot) or not self.last or now - max(self.last.values()) > 5:
                return None
            self.alert = self.incidents.read(data, kind, slot, now)
            return kind, slot
        if kind not in NAMES:
            self.errors["Other F1 packets"] += 1
            return None
        if slot >= 22 or (len(data) < 154 if kind == 1 else len(data) != LENGTHS[kind]):
            self.errors["Invalid player index or packet length"] += 1
            return None
        identity = host, uid, slot
        if identity != self.identity:
            self.identity = identity
            self.incidents = Incidents()
            self.sample.clear()
            self.last.clear()
            self.counts.clear()
        if kind == 1:
            self.sample["formation"] = data[HEADER.size + 124] == 3
        elif kind == 2:
            self.sample["lap"] = data[HEADER.size + 57 * slot + 33]
        elif kind == 6:
            self.sample["speed"] = struct.unpack_from("<H", data, HEADER.size + 60 * slot)[0]
        self.alert = self.incidents.read(data, kind, slot, now)
        self.last[kind] = now
        self.counts[kind] += 1
        return kind, slot

    def missing(self, now):
        return [name for k, name in NAMES.items() if k not in self.last or now - self.last[k] > 5]

    def preview(self, now):
        if not self.identity:
            return None
        def fresh(kind):
            return kind in self.last and now - self.last[kind] <= 2
        lap = self.sample.get("lap") if fresh(2) else None
        speed = self.sample.get("speed") if fresh(6) else None
        phase = "FORMATION" if fresh(1) and self.sample.get("formation") else f"Lap {lap or '--'}"
        return f"{self.identity[0]} | {phase} | {speed if speed is not None else '--'} km/h"

    def report(self, now):
        if not self.last and not self.errors:
            return "NO DATA. Check the computer's LAN IP, UDP port, game settings and firewall permission."
        lines = [f"{name}: {self.counts[k]}" for k, name in NAMES.items()]
        if self.identity:
            lines.insert(0, f"Sender IP: {self.identity[0]}")
        lines.extend(f"{reason}: {n}" for reason, n in self.errors.most_common(5))
        missing = self.missing(now)
        if missing:
            lines.append("MISSING OR STALE: " + ", ".join(missing))
        else:
            lines.append("RECEIVING F1 24. All five packet types arrived recently.")
        return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=20777)
    parser.add_argument("--seconds", type=int, default=20)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--test-udp", action="store_true", help="Check only the local simulator")
    group.add_argument("--ps5-ip", type=console_ip, help="Only accept this console address")
    args = parser.parse_args()
    if not 0 < args.port <= 65535 or args.seconds < 1:
        parser.error("Use a valid port and a positive duration.")
    signal = Signal(expected="127.0.0.1" if args.test_udp else args.ps5_ip, allow_local=args.test_udp)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        try:
            sock.bind(("0.0.0.0", args.port))
        except OSError as exc:
            print(f"Cannot listen on UDP {args.port}: {exc}. Close other telemetry listeners and retry.")
            return 2
        print(f"Listening on UDP {args.port} for {args.seconds}s. Drive on track now.", flush=True)
        end = time.monotonic() + args.seconds
        next_sample = 0.0
        sock.settimeout(.25)
        while time.monotonic() < end:
            now = time.monotonic()
            if now >= next_sample and signal.identity:
                print(signal.preview(now), flush=True)
                next_sample = now + 1
            try:
                data, address = sock.recvfrom(4096)
            except socket.timeout:
                continue
            result = signal.receive(data, time.monotonic(), address[0])
            if signal.alert:
                print("[ALERT]", signal.alert, flush=True)
            if result and signal.counts[result[0]] == 1:
                print("Received", NAMES[result[0]], "from", address[0], flush=True)
    now = time.monotonic()
    print(signal.report(now))
    return int(bool(signal.missing(now)))


if __name__ == "__main__":
    raise SystemExit(main())
