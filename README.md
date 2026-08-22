# AI Race Engineer

A real-time AI-powered Formula 1 race engineer — built to monitor live PS5 telemetry, reason about race strategy, and communicate decisions by voice the way a real pit wall engineer would.

---

## Overview

Most racing games give you a static pit timer and a generic message. This project replaces that entirely with a **live, event-driven AI engineer** that monitors your telemetry, detects meaningful race events, and speaks to you through your speakers — calm when things are nominal, decisive when they aren't.

The system connects directly to the Codemasters F1 24 UDP telemetry broadcast from a PS5 on the same local network. It parses binary packets in real time, builds a clean race state, evaluates strategy conditions every second, and calls GPT-4o-mini only when something worth saying has happened. The engineer stays silent unless the situation warrants it.

**This is an engineering project, not a chatbot wrapper.** The AI generates the language. Deterministic rules decide when and why.

---

## Key Features

- **Live PS5 telemetry** — binary Codemasters F1 24 UDP packets parsed at runtime on port 20777. Live tyre compound, age, wear, pitStatus, weather, ERS, and rivals are source of truth.
- **Dynamic strategy planner** — compares stay / pit-now / pit-window / undercut / overcut / SC / VSC / weather-compound candidates by estimated remaining race time. Not a "Medium = 25 laps" table.
- **Observed tyre degradation** — rolling in-stint lap-time slope, cliff detection, priors only until enough samples exist.
- **Rival picture** — target, threat, undercut/overcut, out-lap traffic.
- **ERS** — harvest / deploy / overtake / dump from store, MGU-K watts, and rival battery. FastF1 stays silent.
- **Fastest lap** — last-stint radio when session best is real (UDP grid or FastF1). Simulator has no grid — no invented time.
- **Truthful telemetry** — UDP and FastF1 never overlay fabricated post-pit tyre state. Simulator-only pit FSM remains, because that source cannot pit itself.
- **Intent layer** — "Box" / "Stay out" / "Push" are commands. GPT does not decide them.
- **Adaptive radio** — COMMAND / ALERT / ANALYTICAL from the trigger. GPT phrases; it does not pick the tone.
- **Race memory** — this session's pits and stint lengths go on the radio. No other weekends.
- **Non-blocking radio** — telemetry loop never waits on GPT or TTS. Priority queue drops stale chatter. Mic stays closed while the engineer is speaking (`--ptt` for push-to-talk).
- **Session transcript** — JSONL of decisions, pits, and driver radio.
- **FastF1 harness** — replay a historical (or fixture) race through the same planner and compare AI calls to observed stops.

---

## System Architecture

The system is split into two independent processes connected by a UDP socket, and two threads within the main process. Understanding these boundaries is the key to understanding the design.

```
PROCESS 1: Telemetry Source
────────────────────────────
PS5 (Codemasters F1 24)              ← live race
       OR
src/telemetry/udp_sender.py          ← simulated race (no PS5 required)
       OR
FastF1Replay                         ← historical race, lap by lap

PROCESS 2: AI Race Engineer
────────────────────────────
THREAD 1  RaceEngine tick (1 Hz)
          snapshot → RaceState → perception → planner → decision
          → StrategyTracker trigger → RadioQueue
          (never calls GPT or TTS)

THREAD 2  RadioWorker
          dequeues → GPT phrases the decision → TTS
```

Data flow within the engineer process:

```
F1 24 UDP / FastF1 / Simulator
        ↓
TelemetryController          emulates_pits=True only for the Python simulator
        ↓
RaceState                    typed contract (dict-compatible)
        ↓
Perception                   degradation + rivals + ERS + fastest-lap window
        ↓
StrategyPlanner              candidate remaining-time model → StrategyDecision
        ↓
StrategyTracker              maps decision → radio trigger (anti-spam)
        ↓
RadioQueue  ──worker──►  GPT phrases the decision  ──►  TTS
        ↑
Intent router (driver commands never wait on GPT to decide)
```

Run:

```
python3 -m src.main                  # interactive
python3 -m src.main --source s --headless --no-voice
python3 -m src.main --source u --mode v --ptt
python3 -m src.harness.compare --year 2023 --event Monza --driver VER
```


---

## Architecture Diagram

See [`docs/architecture.md`](docs/architecture.md) for the full annotated ASCII diagram.

---

## Component Breakdown

### Telemetry Source
`src/telemetry/udp_listener.py` | `src/telemetry/udp_sender.py` | `src/telemetry/simulator.py`

Responsible for producing raw telemetry data. In production, `UDPTelemetryListener` opens a UDP socket and parses Codemasters F1 24 binary packets into Python dicts. `udp_sender.py` is a self-contained alternative that broadcasts realistic lap-by-lap race data for offline development. `simulator.py` (Phase 1) is still available as a lightweight test source with no networking at all.

All three implement the same interface: `start()`, `stop()`, `get_snapshot()`.

---

### Telemetry Controller
`src/telemetry/telemetry_controller.py` | `src/telemetry/pit_state_machine.py`

A transparent proxy that wraps any telemetry source. Live UDP and FastF1 snapshots pass through unchanged — the game already reports compound, wear, and pitStatus. The embedded `PitStateMachine` overlay is used **only** when the source sets `emulates_pits = True` (the Python simulator).

Thread-safe: `trigger_pit()` and `get_snapshot()` share a `threading.Lock()`.

---

### Race State Builder
`src/race_state/state_manager.py`

Normalises the raw telemetry dict from any source into a typed `RaceState`. Applies defaults for missing keys, casts types, and ensures all downstream layers receive the same structure regardless of which telemetry source is active.

---

### Perception
`src/perception/degradation.py` | `rivals.py` | `ers.py` | `pace.py`

Observed tyre degradation, rival classification, ERS harvest/deploy advice, and the fastest-lap window. No data → no advice. FastF1 has no ERS; we do not invent a battery.

---

### Strategy Planner
`src/strategy/planner.py`

Compares stay / pit-now / pit-window / undercut / overcut / SC / VSC / weather-compound candidates by estimated remaining race time. SC/VSC is evaluate-then-choose, never auto-box. Slicks in rain (or wets in the dry) is a pit, not a remaining-time debate. The planner is the only thing that calls a stop; GPT never does.

---

### Strategy Tracker
`src/strategy/strategy_tracker.py`

Maps the planner's `StrategyDecision` onto radio triggers and anti-spam flags. Called every tick. Does not decide strategy.

---

### AI Engineer
`src/communication/response_generator.py`

GPT-4o-mini phrases an authoritative decision. The `build_prompt()` method constructs tightly scoped radio copy. Offline fallback lines cover every trigger including ERS and fastest lap.

---

### Voice Interface
`src/voice/tts_engine.py` | `src/voice/voice_input.py`

`speak()` passes text through `clean_for_speech()` (which expands abbreviations like `P14 → Position 14` and `DRS → D R S`) and calls the macOS `say` subprocess with the configured voice and rate. This is a deliberate departure from pyttsx3, which raises `RuntimeError: run loop already started` when called from a background thread on macOS.

`listen()` wraps Google Speech Recognition with error handling — returning an empty string (not raising an exception) when the microphone fails, allowing the main loop to continue.

---

## Engineering Challenges Solved

### Truthful live telemetry
The PS5 UDP stream is read-only. Live UDP and FastF1 never overlay fabricated post-pit tyre state — the game (or FastF1) already reports compound, wear, and pitStatus. The PitStateMachine overlay exists only for the Python simulator, which cannot pit itself.

### Dual-Thread Synchronisation
The race loop and the driver-input thread both call `get_snapshot()` concurrently. The PitStateMachine's `tick()` advances on every call, so concurrent access without locking would corrupt state. A single `threading.Lock()` in the controller serialises FSM access. GPT and TTS run on a third worker and never block the tick.

### Proactive AI Decision Model
Standard LLM integrations are reactive: user sends a message, AI responds. Race engineering requires the opposite. The planner decides WHAT; the tracker decides WHEN to speak; GPT only phrases. Trigger latency stays near zero.

### Pit Stop Finite State Machine
A boolean `is_pitting` flag cannot represent the ordered phases of a pit stop. The FSM is simulator-only. Duplicate `trigger_pit()` while already in `PIT_STOP` returns `False`.

### Safety Car Event Handling
SC/VSC is evaluate-then-choose. Fresh tyres stay out. Old tyres take the cheap stop. VSC does not auto-box healthy Mediums just because discounted pit loss looks cheap. The tracker fires one radio call per period.

---

## Demo

> **Note:** Full demo GIF and video recording coming in a future update.

### Terminal Output Example

```
[LAP 2]  🟢  Engineer: "You're running P8 on Medium tyres, fuel looking good.
                         Planning to box around lap 24. Focus on tyre management
                         through sector two."

[LAP 21] 🟡  Engineer: "Heads up — pit stop in 3 laps. Box lap 24, we're going
                         onto Hard tyres."

[LAP 24] 🔴  Engineer: "Box box box. Tyres at 28 percent. Come in this lap,
                         Hard tyres ready."

🔴 PIT STOP — entering pit lane  (current: Medium  →  new: Hard)
🔧 PIT STOP — stationary, tyres being changed  (5s)
   ⏱  4s  ·  fitting Hard tyres...
   ⏱  3s  ·  fitting Hard tyres...
✅ TYRES FITTED — Hard at 100% life  |  exiting pit lane
🟢 PIT EXIT COMPLETE — rejoining on fresh Hard tyres

[LAP 38] SC Engineer: "Safety car on lap 38, this is a free pit window.
                         Box box box — we're going onto Soft tyres,
                         14 laps remaining, use them."
```

### Voice Interaction Example

```
Driver:   "How are the tyres looking?"
Engineer: "Tyres at sixty-two percent, Medium, about eleven laps left on
           this set before we're into the pit window. You're looking good
           for now — just watch the rear left through Sector 3."

Driver:   "Is the guy behind a threat?"
Engineer: "Car behind is 1.8 seconds, not a threat yet. If we keep this
           pace through the next two sectors, we maintain the gap."
```

### Running in Test Mode (No PS5 Required)

```bash
# Terminal 1 — start the telemetry simulation
python3 -m src.telemetry.udp_sender

# Terminal 2 — start the AI engineer
python3 -m src.main
# → choose 'u' (UDP) then 't' (text mode)
```

---

## Running the Project

### Requirements

- Python 3.11+
- macOS (for `say` TTS — Linux/Windows fall back to pyttsx3)
- OpenAI API key

### Installation

```bash
git clone https://github.com/akhil-doddi/ai-race-engineer.git
cd ai-race-engineer
pip install -r requirements.txt
```

### Configuration

Create a `.env` file in the project root:

```
OPENAI_API_KEY=your-key-here
```

Voice and rate can be adjusted in `config/settings.py`.

### PS5 Setup

1. F1 Game → Settings → Telemetry Settings → **UDP Telemetry: ON**
2. Set **Broadcast IP** to your PC's local IP address (e.g. `192.168.1.50`)
3. Set **UDP Port: 20777**
4. PC and PS5 must be on the same local network

### Run with Live PS5 Telemetry

**Terminal 1:**
```bash
python3 -m src.main
# → select 'u' for UDP telemetry
# → select 'v' for voice input or 't' for text input
```

Start your race on the PS5. The engineer will brief you on lap 2.

### Run in Simulator Mode (No PS5)

**Terminal 1:**
```bash
python3 -m src.telemetry.udp_sender
```

**Terminal 2:**
```bash
python3 -m src.main
# → select 'u' then 't'
```

### Run Tests

```bash
pytest tests/ -v
```

---

## Project Structure

```
ai-race-engineer/
├── src/
│   ├── telemetry/          UDP / simulator / FastF1 / pit FSM (simulator-only)
│   ├── race_state/         raw snapshot → typed RaceState
│   ├── models/             RaceState, StrategyDecision, constants
│   ├── perception/         degradation, rivals, ERS, fastest-lap window
│   ├── strategy/           planner + trigger tracker
│   ├── runtime/            RaceEngine tick + RadioQueue
│   ├── communication/      intent router + GPT phrasing
│   ├── session/            JSONL transcript
│   ├── harness/            FastF1 / fixture compare
│   ├── events/             legacy urgency helper (planner is authoritative)
│   ├── voice/              TTS + listen
│   └── main.py
├── tests/
├── docs/
├── .github/workflows/ci.yml
├── CHANGELOG.md
└── requirements.txt
```

---

## Proactive Triggers

The strategy engine speaks without being asked when any of these conditions are met:

| Trigger | Condition | Fires |
|---|---|---|
| `INITIAL_BRIEF` | Lap 2 reached | Once per race |
| `PLAN_CHANGED` | Pit window shifts by 3+ laps | Once per shift |
| `PIT_APPROACHING` | 3 laps before planned box lap | Once per stint |
| `PIT_NOW` | Planner boxes (tyre, undercut, or weather) | Once per stint |
| `SC_OPPORTUNITY` | SC deployed, planner wants the stop | Once per SC period |
| `VSC_OPPORTUNITY` / `SC_STAY` / `VSC_STAY` | SC/VSC evaluate-then-choose | Once per period |
| `ERS_MODE` | ERS advice changes | On change, not on balanced |
| `FASTEST_LAP` | Last stint, within range of session best | Once per race |
| `PUSH_MODE` / `FUEL_SAVE` / `FINISH_RACE` | Pace, fuel, endgame | Once per stint / race |

---

## Status

| Phase | Status | Goal |
|---|---|---|
| 1 | ✅ Complete | Simulated telemetry, GPT engineer, voice I/O |
| 2 | ✅ Complete | Live UDP, truthful tyres, pit FSM for simulator only |
| 3 | ✅ Complete | VSC, DRS, position, fuel save, push, FastF1 replay, fastest lap |
| 4 | ✅ Complete | Adaptive radio: COMMAND / ALERT / ANALYTICAL |
| 5 | ✅ Complete | In-session race memory (pits, stints, position) |
| 6 | ✅ Practical | Push-to-talk `--ptt`; mic muted during TTS. No cloud TTS |
| 7 | Out of scope | Docker / K8s — not part of this project |
| 8 | ✅ Complete | GitHub Actions: pytest + ruff on 3.10 / 3.11 |


Full phase detail in [`docs/roadmap.md`](docs/roadmap.md).

---

## Architecture Decisions

Key design choices are documented with full reasoning in [`docs/decisions.md`](docs/decisions.md). This covers: event-driven triggering, the hybrid rule + AI model, the abstraction layer approach, why pyttsx3 was replaced, how the FSM was chosen over a boolean flag, and more (ADR-001 through ADR-012).

---

## Author

Built by Akhil — F1 fan and Python developer learning systems engineering by building something real.
