"""
GPT radio layer.

GPT writes the words. It does not decide strategy and it does not invent
telemetry. The planner's decision and the typed race state are injected
into every call so the model can only phrase what we already know.
"""

from __future__ import annotations

import logging

import openai

from config.settings import OPENAI_API_KEY, OPENAI_MODEL
from src.communication.mode import CommMode, instruction_for, max_tokens_for
from src.models.decisions import StrategyDecision
from src.models.race_state import RaceState

log = logging.getLogger("race_engineer.radio.gpt")

_client = None


def get_client():
    """Lazy client — importing this module must not require an API key."""
    global _client
    if _client is None:
        if not OPENAI_API_KEY:
            raise RuntimeError(
                "OPENAI_API_KEY is not set. Put it in a .env file at the project root."
            )
        _client = openai.OpenAI(api_key=OPENAI_API_KEY, timeout=12.0)
    return _client


SYSTEM_MESSAGE = {
    "role": "system",
    "content": (
        "You are a calm, precise British F1 race engineer on the radio. "
        "The driver is racing. Keep every reply to ONE or TWO short sentences. "
        "Never more than 35 words unless COMMUNICATION MODE says otherwise. "
        "You do NOT invent telemetry. You do NOT invent or override strategy. "
        "A STRATEGY DECISION block, when present, is authoritative. Phrase it. "
        "Do not suggest a different pit lap or compound than the one given. "
        "A RACE MEMORY block, when present, is this session only. You may refer "
        "to it ('last stint ran 18 laps') but you must not invent other races. "
        "A COMMUNICATION MODE line, when present, sets tone: "
        "COMMAND = one order, lead with the verb; "
        "ALERT = what is happening and what to do; "
        "ANALYTICAL = you may include the reason. "
        "If asked something you have no data for, say 'No data on that' and stop. "
        "Tone: radio, not a briefing. Urgent calls start with the action "
        "('Box box box', 'Stay out', 'Push'). "
        "Never ask the driver a question back."
    ),
}


def _state_block(s: RaceState | dict) -> str:
    if isinstance(s, RaceState):
        rivals = s.rivals[:4]
        rival_txt = "; ".join(
            f"P{r.position} {r.compound or '?'} age {r.tyre_age if r.tyre_age is not None else '?'} "
            f"gap {r.gap_to_us:+.1f}s"
            + (f" ERS {r.ers_percent:.0f}%" if r.ers_percent is not None else "")
            for r in rivals
        ) or "none"
        weather = f"{s.weather.condition}" + (
            f" track {s.weather.track_temp:.0f}C" if s.weather.track_temp else ""
        )
        ers = f"{s.car.ers_percent:.0f}%" if s.car.ers_percent is not None else "n/a"
        return (
            f"[TELEMETRY Lap {s.lap}/{s.total_laps} | {s.laps_remaining} remaining | "
            f"{s.track.status} | {weather}]\n"
            f"P{s.position} | ahead {s.gap_ahead:.1f}s | behind {s.gap_behind:.1f}s\n"
            f"Tyres {s.tyres.compound} life {s.tyres.life_remaining:.0f}% age {s.tyres.age_laps} "
            f"| Fuel {s.fuel_kg:.1f}kg ({s.fuel_laps_remaining:.1f} laps) | ERS {ers}\n"
            f"Last {s.last_lap_time} {s.lap_delta} | DRS {'ON' if s.drs else 'OFF'}\n"
            f"Rivals: {rival_txt}"
        )
    d = s
    return (
        f"[Telemetry — Lap {d.get('lap')}/{d.get('total_laps')} | "
        f"{d.get('laps_remaining')} laps remaining | Track: {str(d.get('track_status','green')).upper()}]\n"
        f"Position: P{d.get('position')} | Gap ahead: {d.get('gap_ahead')}s | "
        f"Gap behind: {d.get('gap_behind')}s\n"
        f"Last lap: {d.get('last_lap_time')} (delta: {d.get('lap_delta')} vs best {d.get('best_lap_time')})\n"
        f"Tyres: {d.get('tire_compound')} | Life remaining: {d.get('tire_wear')}% | "
        f"Age: {d.get('tire_age_laps')} laps\n"
        f"Fuel: {d.get('fuel')}kg | Burn rate: {d.get('fuel_per_lap')}kg/lap | "
        f"DRS {'ON' if d.get('drs') else 'OFF'}"
    )


def _decision_block(decision: StrategyDecision | None) -> str:
    if decision is None:
        return ""
    alts = ", ".join(
        f"{c.action.value} ({c.expected_remaining_s:.0f}s)"
        for c in decision.candidates[:3]
    )
    return (
        f"\n[STRATEGY DECISION — authoritative, do not contradict]\n"
        f"Action: {decision.action.value}\n"
        f"Mode: {decision.mode.value}\n"
        f"Pit lap: {decision.pit_lap} | Compound: {decision.compound}\n"
        f"Confidence: {decision.confidence:.2f}\n"
        f"Why: {decision.rationale}\n"
        f"ERS: {decision.ers.mode.value if decision.ers else 'n/a'}"
        f"{(' — ' + decision.ers.rationale) if decision.ers else ''}\n"
        f"Target: {decision.target_car or 'n/a'} | Threat: {decision.threat_car or 'n/a'}\n"
        f"Candidates: {alts or 'n/a'}\n"
    )


def build_user_message(
    driver_input: str,
    race_state,
    decision: StrategyDecision | None = None,
    comm_mode: CommMode | None = None,
    memory_block: str = "",
) -> dict:
    parts = []
    if comm_mode is not None:
        parts.append(instruction_for(comm_mode))
    if memory_block:
        parts.append(memory_block)
    parts.append(_state_block(race_state))
    parts.append(_decision_block(decision))
    parts.append(f"\nDriver: {driver_input}")
    return {"role": "user", "content": "\n".join(p for p in parts if p)}


def ask_engineer(
    driver_input: str,
    race_state,
    history: list,
    decision: StrategyDecision | None = None,
    comm_mode: CommMode | None = None,
    memory_block: str = "",
) -> tuple[str, list]:
    user_message = build_user_message(
        driver_input, race_state, decision,
        comm_mode=comm_mode, memory_block=memory_block,
    )
    history.append(user_message)
    recent_history = history[-20:]
    tokens = max_tokens_for(comm_mode or CommMode.ANALYTICAL)
    response = get_client().chat.completions.create(
        model=OPENAI_MODEL,
        messages=[SYSTEM_MESSAGE] + recent_history,
        max_tokens=tokens,
        temperature=0.55,
    )
    reply = (response.choices[0].message.content or "").strip()
    history.append({"role": "assistant", "content": reply})
    return reply, history


def fallback_line(decision: StrategyDecision | None, trigger: str) -> str:
    """Offline / API-failure radio. Deterministic, never silent on a box call."""
    if decision is None:
        return "Stand by."
    if trigger == "ERS_MODE" and decision.ers:
        return decision.ers.radio_line or decision.ers.rationale.split(".")[0]
    if trigger == "FASTEST_LAP":
        return "Fastest lap is on. Push this lap."
    if trigger == "CHEQUERED":
        return "Chequered flag. Bring it home."
    if decision.is_box_call:
        cpd = decision.compound or "the next set"
        return f"Box box box. We're going onto {cpd}."
    if decision.action.value.endswith("_STAY") or decision.is_stay:
        return "Stay out. Hold position."
    if trigger == "PUSH_MODE" or decision.mode.value == "PUSH":
        return "Push now. You have pace on the car ahead."
    if decision.mode.value == "FUEL_SAVE":
        return "Fuel save. Lift and coast."
    return decision.rationale.split(".")[0][:140]
