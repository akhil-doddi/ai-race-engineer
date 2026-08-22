"""
AI Race Engineer — entry point.

Telemetry loop and radio worker are separate threads.
GPT / TTS never block perception.
"""

from __future__ import annotations

import argparse
import logging
import threading
import time

from src.communication.intent import Command, IntentKind, parse_intent
from src.communication.mode import mode_for_trigger
from src.communication.response_generator import ask_engineer, fallback_line
from src.race_state.state_manager import build_race_state
from src.runtime.engine import RaceEngine, monitor_loop
from src.runtime.queues import Priority, RadioMessage, RadioQueue, RadioWorker
from src.session.transcript import Transcript
from src.telemetry.fastf1_replay import FastF1Replay, list_drivers
from src.telemetry.simulator import TelemetrySimulator
from src.telemetry.telemetry_controller import TelemetryController
from src.telemetry.udp_listener import UDPTelemetryListener
from src.voice.tts_engine import speak
from src.voice.voice_input import listen

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)
log = logging.getLogger("race_engineer")


def get_driver_input(mode: str, *, ptt: bool = False, speaking=None) -> str:
    if mode == "text":
        try:
            return input("⌨️  You: ").strip()
        except EOFError:
            return "quit"
    # Do not open the mic over TTS — that is the feedback loop.
    if speaking is not None and speaking.is_set():
        time.sleep(0.25)
        return ""
    if ptt:
        try:
            input("PTT — press Enter, then speak (or type quit): ")
        except EOFError:
            return "quit"
        if speaking is not None and speaking.is_set():
            return ""
    return listen()


def _setup_fastf1_replay(year=None, event=None, driver=None, speed=3.0) -> FastF1Replay | None:
    print("\n📼 FastF1 Replay Mode")
    try:
        year = int(year if year is not None else input("Year (e.g. 2023): ").strip())
    except ValueError:
        print("Invalid year.")
        return None
    event = event or input("Race (e.g. 'Monza'): ").strip()
    if not event:
        return None
    try:
        drivers = list_drivers(year, event)
    except Exception as exc:
        print(f"❌ Could not load driver list: {exc}")
        return None
    print(f"\n{'No.':<4} {'Abbr':<6} {'Driver':<28} {'Team'}")
    print("─" * 60)
    for i, d in enumerate(drivers, 1):
        print(f"{i:<4} {d['abbr']:<6} {d['full_name']:<28} {d['team']}")
    abbr = (driver or input("\nDriver abbreviation (e.g. VER): ").strip()).upper()
    if abbr not in [d["abbr"] for d in drivers]:
        print(f"'{abbr}' not found.")
        return None
    replay = FastF1Replay()
    try:
        replay.load_session(year=year, event=event, driver_abbr=abbr, lap_interval=float(speed))
    except Exception as exc:
        print(f"❌ Failed to load session: {exc}")
        return None
    return replay


def _command_prompt(command: Command, engine: RaceEngine) -> str:
    d = engine.latest_decision
    if command == Command.BOX:
        cpd = (d.compound if d else None) or "the next set"
        return (
            f"[ENGINEER BRIEFING] Driver confirmed boxing. "
            f"Call box box box, going onto {cpd}. One sentence."
        )
    if command == Command.STAY_OUT:
        return "[ENGINEER BRIEFING] Driver wants to stay out. Confirm staying out. One sentence."
    if command == Command.PUSH:
        return "[ENGINEER BRIEFING] Driver will push. Confirm, mention gap ahead if we have it. One sentence."
    if command == Command.CONSERVE:
        return "[ENGINEER BRIEFING] Driver will conserve tyres. Confirm. One sentence."
    if command == Command.FUEL_SAVE:
        return "[ENGINEER BRIEFING] Driver switching to fuel save. Confirm lift and coast. One sentence."
    if command == Command.HARVEST:
        return "[ENGINEER BRIEFING] Driver will harvest ERS. Confirm harvest, charge the battery. One sentence."
    if command == Command.DEPLOY:
        return "[ENGINEER BRIEFING] Driver will deploy ERS. Confirm, use the battery. One sentence."
    if command == Command.STATUS:
        return (
            f"[ENGINEER BRIEFING] Status request. "
            f"{(d.rationale if d else 'Give position, tyres, gap.')} One sentence."
        )
    return "[ENGINEER BRIEFING] Acknowledge. One sentence."


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description="AI Race Engineer")
    parser.add_argument("--source", choices=["s", "u", "f"], help="s=simulator u=udp f=fastf1")
    parser.add_argument("--mode", choices=["t", "v"], help="t=text v=voice")
    parser.add_argument("--year", type=int)
    parser.add_argument("--event", type=str)
    parser.add_argument("--driver", type=str)
    parser.add_argument("--speed", type=float, default=3.0, help="FastF1 seconds per lap")
    parser.add_argument("--no-voice", action="store_true")
    parser.add_argument("--ptt", action="store_true", help="Push-to-talk: Enter, then speak")
    parser.add_argument("--transcript", type=str, default=None)
    parser.add_argument("--headless", action="store_true", help="No driver input loop (replay/demo)")
    args = parser.parse_args(argv)

    print("🏎️  AI Race Engineer")
    print("─" * 42)

    raw_telem = args.source or input(
        "Telemetry source — 's' simulator, 'u' UDP (PS5), 'f' FastF1 replay: "
    ).strip().lower()

    if raw_telem == "u":
        raw_source = UDPTelemetryListener()
        print("📡 UDP mode — live F1 24 packets. Tyre state is source of truth.")
    elif raw_telem == "f":
        raw_source = _setup_fastf1_replay(args.year, args.event, args.driver, args.speed)
        if raw_source is None:
            print("FastF1 setup failed — falling back to simulator.")
            raw_source = TelemetrySimulator()
    else:
        raw_source = TelemetrySimulator()
        print("📡 Simulator mode — pit overlay enabled (source cannot pit itself).")

    controller = TelemetryController(raw_source)
    controller.start()

    mode = "voice" if (args.mode or "t") == "v" else "text"
    if not args.mode and not args.headless:
        raw_mode = input("Input mode — 'v' for voice, 't' for text: ").strip().lower()
        mode = "voice" if raw_mode == "v" else "text"
    if args.no_voice:
        mode = "text"

    transcript = Transcript(args.transcript)
    radio = RadioQueue()
    engine = RaceEngine(controller, radio, transcript)
    stop_event = threading.Event()
    history: list = []
    history_lock = threading.Lock()

    def on_pit_complete():
        engine.reset_stint()
        print("ℹ️  Pit complete — new stint\n")
        transcript.record("pit_complete", lap=getattr(engine.latest_state, "lap", None))

    controller.on_pit_complete = on_pit_complete

    def get_context():
        return engine.latest_state, history, history_lock

    def ask_fn(msg, state, hist):
        trigger = getattr(msg, "trigger", "RADIO")
        comm = mode_for_trigger(trigger)
        try:
            return ask_engineer(
                msg.prompt, state, hist, engine.latest_decision,
                comm_mode=comm,
                memory_block=engine.memory.radio_block(),
            )
        except Exception as exc:
            log.warning("GPT unavailable: %s", exc)
            return fallback_line(engine.latest_decision, trigger), hist

    def speak_fn(text):
        if args.no_voice:
            return
        speak(text)

    worker = RadioWorker(radio, speak_fn, ask_fn, stop_event, get_context)
    worker.start()

    monitor = threading.Thread(
        target=monitor_loop,
        args=(engine, stop_event, 1.0),
        daemon=True,
        name="RaceLoop",
    )
    monitor.start()

    ptt_note = " | PTT: Enter then speak" if args.ptt else ""
    print(f"{'🎙️  Voice' if mode == 'voice' else '⌨️  Text'} mode. Engineer is live.{ptt_note}\n")
    print("Commands: box | stay out | push | save tyres | fuel save | harvest | deploy | status | quit\n")

    if args.headless:
        try:
            while not stop_event.is_set():
                state = engine.latest_state
                if state and state.laps_remaining == 0:
                    time.sleep(2)
                    break
                time.sleep(0.5)
        except KeyboardInterrupt:
            pass
        stop_event.set()
        monitor.join(timeout=3)
        controller.stop()
        print(f"Transcript: {transcript.path}")
        return

    try:
        while True:
            driver_input = get_driver_input(mode, ptt=args.ptt, speaking=radio.speaking)
            if not driver_input:
                continue
            if driver_input.lower() in {"quit", "exit", "q"}:
                break
            if mode == "voice":
                print(f"🎙️  Driver: {driver_input}")

            intent = parse_intent(driver_input)
            transcript.record("driver", text=driver_input, kind=intent.kind.value,
                              command=intent.command.value if intent.command else None)

            state = engine.latest_state or build_race_state(controller.get_snapshot())
            trigger = (
                f"DRIVER_{intent.command.value}"
                if intent.kind == IntentKind.COMMAND and intent.command
                else "DRIVER_Q"
            )

            if intent.kind == IntentKind.COMMAND and intent.command == Command.BOX:
                if controller.emulates_pits and not controller.is_pitting:
                    controller.trigger_pit(state.tyres.compound)
                engine.planner.plan.planned_pit_lap = state.lap
                radio.clear_lower_than(int(Priority.CRITICAL))
                radio.put(RadioMessage(
                    priority=int(Priority.CRITICAL),
                    created_at=time.time(),
                    trigger="DRIVER_BOX",
                    prompt=_command_prompt(Command.BOX, engine),
                    created_lap=state.lap,
                    ttl_laps=2,
                    droppable=False,
                    comm_mode=mode_for_trigger("DRIVER_BOX").value,
                ))
                continue

            if intent.kind == IntentKind.COMMAND and intent.command:
                radio.put(RadioMessage(
                    priority=int(Priority.HIGH),
                    created_at=time.time(),
                    trigger=trigger,
                    prompt=_command_prompt(intent.command, engine) or (
                        f"[ENGINEER BRIEFING] Driver said: {driver_input}. "
                        f"Acknowledge using the current plan. One sentence."
                    ),
                    created_lap=state.lap,
                    ttl_laps=2,
                    droppable=False,
                    comm_mode=mode_for_trigger(trigger).value,
                ))
                continue

            # Question / open radio — still queued, never blocks the race loop.
            radio.put(RadioMessage(
                priority=int(Priority.NORMAL),
                created_at=time.time(),
                trigger="DRIVER_Q",
                prompt=driver_input,
                created_lap=state.lap,
                ttl_laps=3,
                droppable=True,
                comm_mode=mode_for_trigger("DRIVER_Q").value,
            ))
    except KeyboardInterrupt:
        print("\n🛑 Session ended.")
    finally:
        stop_event.set()
        monitor.join(timeout=3)
        controller.stop()
        print(f"Transcript: {transcript.path}")


if __name__ == "__main__":
    main()
