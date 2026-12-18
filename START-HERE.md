# AI Race Engineer • F1 24 telemetry fixes
Run commands from the repository root. Use Python 3.10 or later. Start with the standalone check before installing the full app.

## Mac quick check
Close the app. In Terminal, from the repository root, run python3 check_ps5.py --seconds 60. Compare the sender address with your console. Accelerate and brake on track. Speed should follow the game. A dash indicates missing or stale readings. Formation is shown when the game sends the formation safety-car flag. The engineer holds new strategy calls while that flag is active or the lap is zero. The checker never calls GPT.

## Historical race isolation
The main app no longer imports FastF1 or accepts --source f. Historical comparison is a separate optional tool only. No uninstall or cache deletion is needed.

## First check on your computer
Close the simulator and main app. Start a race on the PS5 and drive on track. On the same LAN, enable F1 24 UDP telemetry with format 2024, destination set to the computer’s local IPv4 address, port 20777. Open a terminal in this folder and run python3 check_ps5.py (Windows: py check_ps5.py). It exits after 20 seconds. No package installation or key needed with Python 3.10+.

- NO DATA means no datagrams reached this port. Check the IP address, port, local firewall permission and guest network isolation.
- Unexpected format means check the selected UDP year. Missing or stale means some required streams did not arrive recently. Retry during active driving.
- RECEIVING confirms recent packet types only. It does not prove audio, radio strategy or console origin. Close the checker before running the app.
- Live strategy waits for session, laps, car telemetry, status and damage from the same source, session and player. A five-second timeout pauses new decisions. Already in-flight speech may finish. Restart the engineer between races.

## Separate console and simulator feeds
The game sends TO the computer. The engineer receives FROM the console. These addresses differ. For a strict match replace 192.168.1.8 with the PS5's address in both commands. Run one at a time.

    python3 check_ps5.py --ps5-ip 192.168.1.8
    python3 -m src.main --ps5-ip 192.168.1.8 --mode t --no-voice

The standalone diagnostic does not call OpenAI. The full app may use API credit if configured, even with --no-voice. Without a source filter, console mode accepts network senders but ignores loopback. For the bundled UDP simulator only, use --test-udp instead of --ps5-ip.

## Offline verification on macOS
From the repository root run

    python3 -m venv .venv
    source .venv/bin/activate
    python -m pip install -r requirements.txt
    python -m pytest -q
    python -m src.harness.compare --fixture tests/fixtures/synthetic_race.json

The replay ends on lap 50. The tests in tests/test_udp_wire.py exercise the packet layout separately, including a local socket test. No PS5 or OpenAI key is needed for these checks.

## Live check
Follow README.md for the PS5 network settings. Select F1 24 packet format, port 20777. Run python -m src.main --source u --mode t --no-voice. Check tyre life and front/rear wear against the game, and check gaps over a minute. Test speech separately on your target computer.

## Scope
Correct packet 10 stride (42 bytes), wheel order (RL RR FL FR), incomplete damage packet handling and whole-minute gaps in both directions. Update the matching offline sender. Older 865-byte mock damage packets are ignored. Incident speech uses local phrases. The live PS5 and voice paths still require device testing.

## Incident alerts
Run python3 demo_alerts.py on macOS for three synthetic calls through the packet decoder and the Mac's say command. Use --silent for text only. This is separate from the live listener.

For a free live text check use python3 check_ps5.py --seconds 90 while driving, with the main app closed. Check sender, lap and speed before relying on alerts. For normal radio use python3 -m src.main --source u --mode t without --no-voice. The main app may call GPT for regular strategy radio. Incident alerts use fixed local phrases.

The listener prints player car-to-car contact, collision rulings, track limits warnings and related penalties when reported. It also monitors increases in the corner-cutting warning count. After at least one recent matching telemetry packet it accepts events for the same IP, player and session. It cannot anticipate contact, detect every wall hit, or infer unreported cuts. Repeated matching alerts within 1.5 seconds may merge. Voice has queue priority, but cannot interrupt a current call or GPT request. Voice alerts older than four seconds are skipped. PS5 and Mac audio validation pending.
