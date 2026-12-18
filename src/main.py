"""
AI Race Engineer — entry point.

Telemetry loop and radio worker are separate threads.
GPT / TTS never block perception.
"""

from __future__ import annotations

import argparse
from check_ps5 import console_ip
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
    parser.add_argument("--source", choices=["s", "u"], help="s=simulator u=udp")
    parser.add_argument("--mode", choices=["t", "v"], help="t=text v=voice")
    parser.add_argument("--no-voice", action="store_true")
    parser.add_argument("--ptt", action="store_true", help="Push-to-talk: Enter, then speak")
    parser.add_argument("--transcript", type=str, default=None)
    parser.add_argument("--headless", action="store_true", help="No driver input loop")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--ps5-ip", type=console_ip, help="Only receive from this PS5 IPv4 address")
    group.add_argument("--test-udp", action="store_true", help="Local UDP simulator only")
    args = parser.parse_args(argv)
    if args.ps5_ip or args.test_udp:
        if args.source and args.source != "u":
            parser.error("--ps5-ip and --test-udp require UDP mode")
        args.source = "u"

    print("🏎️  AI Race Engineer")
    print("─" * 42)

    raw_telem = args.source or input(
        "Telemetry source — 's' simulator, 'u' UDP (PS5): "
    ).strip().lower()

    if raw_telem not in ("s", "u"):
        parser.error("Choose u for console, s for simulator")
    if raw_telem == "u":
        expected = "127.0.0.1" if args.test_udp else args.ps5_ip
        raw_source = UDPTelemetryListener(expected=expected, allow_local=args.test_udp)
        if args.test_udp:
            print("LOCAL UDP SIMULATOR ONLY")
        else:
            print("Console UDP | local simulator blocked | source:", expected or "any network sender")
    else:
        raw_source = TelemetrySimulator()
        print("📡 Simulator mode — pit overlay enabled (source cannot pit itself).")

    radio = RadioQueue()
    if raw_telem == "u" and not args.no_voice:
        def queue_alert(text):
            radio.put(RadioMessage(priority=Priority.CRITICAL, created_at=time.time(),
                                   trigger="INCIDENT", direct_text=text))
        raw_source.on_alert = queue_alert

    controller = TelemetryController(raw_source)
    try:
        controller.start()
    except OSError as exc:
        if raw_telem != "u":
            raise
        raise SystemExit(f"UDP listener failed: {exc}. Close other telemetry listeners and retry.") from exc

    mode = "voice" if (args.mode or "t") == "v" else "text"
    if not args.mode and not args.headless:
        raw_mode = input("Input mode — 'v' for voice, 't' for text: ").strip().lower()
        mode = "voice" if raw_mode == "v" else "text"
    if args.no_voice:
        mode = "text"

    transcript = Transcript(args.transcript)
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
    print(f"{'🎙️  Voice' if mode == 'voice' else '⌨️  Text'} mode.{ptt_note}\n")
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

            if raw_telem == "u":
                snap = raw_source.get_snapshot()
                if snap.get("track_status") == "formation" and not snap.get("udp_missing"):
                    print("Formation lap. Race strategy will start after formation.")
                    continue
                if engine.latest_state is None or snap.get("udp_missing") or not snap.get("lap"):
                    print("Waiting for fresh race telemetry. Run check_ps5.py separately to diagnose.")
                    continue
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
