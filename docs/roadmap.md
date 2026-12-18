# Development Roadmap

---

## Phase 1 — Simulation ✅ Complete

**Goal:** Build a fully working AI race engineer using simulated telemetry.

**Delivered:**
- Realistic telemetry simulator (tyre degradation, fuel burn, lap time physics)
- GPT-4o-mini powered race engineer with conversation memory
- Proactive pit window alerts (green / yellow / red urgency system)
- Voice output (TTS) and voice input (speech recognition)
- Text mode fallback for testing without microphone
- Modular, layered architecture ready for Phase 2 integration

**Run:** `python3 -m src.main`

---

## Phase 2 — Live PS5 telemetry • hardware validation pending

Before closing this milestone, [run the Mac checks](../START-HERE.md) and verify the sender IP, speed under braking, formation hold, lap changes, tyre readings and recovery after a signal interruption. Record the game settings and observed result without publishing personal network details.

**Goal:** Replace the simulator with real telemetry from the F1 game on PS5.

**Delivered:**
- `src/telemetry/udp_listener.py` — parses Codemasters F1 24 binary UDP packets
- `src/telemetry/udp_sender.py` — race simulation sender for testing without a PS5
- `src/telemetry/pit_state_machine.py` — FSM (RACING → PIT_ENTRY → PIT_STOP → PIT_EXIT → RACING)
- `src/telemetry/telemetry_controller.py` — wrapper that applies pit overrides transparently
- `src/strategy/strategy_tracker.py` — proactive trigger engine (INITIAL_BRIEF, PLAN_CHANGED, PIT_APPROACHING, PIT_NOW, SC_OPPORTUNITY)
- Safety car detection via `safetyCarStatus` at the correct PacketSessionData offset
- Truthful live tyres — UDP never overlays fabricated post-pit state
- Pit FSM overlay only for the Python simulator (`emulates_pits = True`)
- One pit-decision path: the planner (or an explicit driver `box`) — the 50% auto-pit path is gone
- macOS TTS fixed — replaced pyttsx3 (thread-unsafe) with `say` subprocess
- Separate UDP listener, strategy monitor, radio worker and main input loop
- Strategy tracker guards — no duplicate BOX calls, no triggers while pitting

**PS5 Setup:**
1. F1 Game → Settings → Telemetry Settings → UDP Telemetry: ON
2. Set broadcast IP to your PC's local IP address
3. Port: 20777

**Reference:** Codemasters F1 2024 UDP Specification

---

## Phase 3 — Event detection • tested with synthetic packets

Player contact and relevant steward events now bypass GPT. Verify the terminal and Mac speech during a real session. A collision packet covers vehicle contact, and the game may omit wall hits or minor cuts.

**Goal:** Expand event coverage without giving the event detector authority over the pit call.

**Delivered:**
- ✅ **#1 — Endgame race strategy** (v0.3.1) — final 10 laps suppress pit calls; `ENDGAME_MANAGE` trigger
- ✅ **#2 — FINISH_RACE trigger** (v0.3.2) — cancels planned pit windows that arrive in endgame phase
- ✅ **#3 — Position, DRS, Fuel triggers** (v0.3.0) — `POSITION_GAINED`, `POSITION_LOST`, `DRS_ENABLED`, `FUEL_SAVE`
- ✅ **#4 — Gap alert cooldown** (v0.3.3) — 3-lap cooldown on gap alerts
- ✅ **#5 — VSC + Real PS5 SC detection** (v0.3.4) — evaluate-then-choose, never auto-box
- ✅ **#6 — Push mode** (v0.3.5) — rolling 3-lap gap_ahead buffer
- **Historical analysis** moved from the live app to the optional FastF1 comparison tool.
- ✅ **#7 — Fastest lap opportunity** (v0.4.3) — last stint, within 0.4s of session best (UDP grid min last-lap, or FastF1). No session best → silent. Simulator does not invent one.

---

## Phase 4 — Adaptive Communication Modes ✅ Complete

**Goal:** Engineer's tone and language adapt to race urgency.

**Delivered:**
- `ANALYTICAL` — INITIAL_BRIEF, questions, status. Up to two sentences with the reason
- `ALERT` — pit approaching, ERS change, fastest lap, fuel save. What is happening and what to do
- `COMMAND` — box, SC pit, driver box, chequered. One short order, lead with the verb
- Mode is chosen by `mode_for_trigger()`. GPT never picks it. Token cap follows the mode

---

## Phase 5 — Persistent Race Memory ✅ Complete

**Goal:** Engineer remembers this race, not a rolling 20-message window alone.

**Delivered:**
- `src/session/memory.py` — pits, stint lengths, position start/now/best
- Compact `[RACE MEMORY]` block on every GPT call
- JSONL transcript remains the durable log. No database

**Not invented:** other weekends, other drivers' stints, FastF1 strategy notes that are not in our snapshots.

---

## Phase 6 — Voice during a race ✅ Practical subset

**Delivered:**
- Push-to-talk: `python3 -m src.main --mode v --ptt`
- Mic does not open while `RadioQueue.speaking` is set (no feedback loop)

**Not in scope:** ElevenLabs / Azure cloud TTS. macOS `say` + pyttsx3 fallback stays.

---

## Phase 7 — Dockerization

**Out of scope.** Original build spec excluded K8s/dashboards/Docker.

---

## Phase 8 — CI/CD ✅ Tests + lint

**Delivered:**
- GitHub Actions: pytest + ruff on Python 3.10 and 3.11 (`/.github/workflows/ci.yml`)

**Not in scope:** coverage gates, cloud VM deploy, Docker. The original spec excluded K8s/dashboards; CI is the tests.
