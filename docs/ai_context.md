# AI Assistant Context File

Real-time AI race engineer for F1 24. Not a chatbot. The planner decides; GPT phrases.

## Live validation

Read [START-HERE.md](../START-HERE.md). PS5 hardware and Mac speech remain unverified. FastF1 belongs only to the optional comparison harness. Keep the local UDP sender behind `--test-udp`. Player incident packets use the direct local alert path in `check_ps5.py` and `udp_listener.py`, independent of the strategy tick.

## Architecture

```
F1 24 UDP / explicit simulator
        ↓
Telemetry ingestion (start/stop/get_snapshot)
        ↓
RaceState (typed, source-of-truth)
        ↓
Perception (degradation, rivals, ERS)
        ↓
Strategy planner (candidate remaining-time model + ERS advice)
        ↓
StrategyDecision
        ↓
Intent router (driver commands)     GPT radio copy
        ↓                                  ↓
              RadioQueue → TTS
```

Invariant: live UDP and FastF1 never overlay fabricated tyre state. Only the Python simulator sets `emulates_pits = True`.

GPT never invents telemetry or overrides the plan.

## Key files

- `src/main.py` — argparse entry, RaceEngine + RadioWorker
- `src/runtime/engine.py` — telemetry loop (no GPT/TTS)
- `src/runtime/queues.py` — priority radio queue
- `src/models/race_state.py` — RaceState / TyreState / RivalState / …
- `src/strategy/planner.py` — candidate evaluation
- `src/perception/degradation.py` — observed deg, not a 25-lap table
- `src/perception/ers.py` — harvest / deploy / overtake / dump from store %, MGU-K watts, rival store. No ERS data → no advice.
- `src/perception/pace.py` — fastest-lap window. No session best → silent.
- `src/communication/intent.py` — command vs question vs radio
- `src/communication/mode.py` — ANALYTICAL / ALERT / COMMAND from the trigger
- `src/communication/response_generator.py` — GPT phrasing only
- `src/session/memory.py` — this-race pits and stint lengths
- `src/harness/compare.py` — replay planner vs observed pits
- `src/telemetry/telemetry_controller.py` — `emulates_pits` gate


## Rules

1. Strategy engine decides WHAT. GPT decides HOW TO SAY IT.
2. Do not fabricate live race state.
3. SC/VSC is evaluate-then-choose, never auto-box.
4. Race loop must not block on GPT, TTS, or the microphone.
5. No LangChain, Kafka, K8s, dashboards, or databases.
