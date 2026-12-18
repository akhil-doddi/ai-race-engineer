"""
FastF1 / fixture harness: run the planner over a race and compare
AI decisions to observed pit stops.

Usage:
    python -m src.harness.compare --fixture tests/fixtures/synthetic_race.json
    python -m src.harness.compare --year 2023 --event Monza --driver VER

Network is optional. Fixture mode is the testable path.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from src.perception.degradation import DegradationTracker
from src.perception.rivals import classify
from src.race_state.state_manager import build_race_state
from src.strategy.planner import StrategyPlanner, effective_pit_loss


def replay_decisions(snapshots: list[dict]) -> list[dict]:
    """
    Feed a sequence of telemetry snapshots through perception + planner.

    Returns one row per lap with the AI action and whether a pit was observed.
    """
    planner = StrategyPlanner()
    deg = DegradationTracker()
    log: list[dict] = []

    for raw in snapshots:
        state = build_race_state(raw)
        if state.pit_this_lap or state.car.in_pits:
            planner.reset_stint()
            deg.reset()
        estimate = deg.observe(state)
        picture = classify(state, effective_pit_loss(state))
        decision = planner.evaluate(state, estimate, picture)
        log.append({
            "lap": state.lap,
            "position": state.position,
            "compound": state.tyres.compound,
            "age": state.tyres.age_laps,
            "life": state.tyres.life_remaining,
            "track": state.track.status,
            "action": decision.action.value,
            "mode": decision.mode.value,
            "pit_lap": decision.pit_lap,
            "next_compound": decision.compound,
            "confidence": decision.confidence,
            "rationale": decision.rationale,
            "observed_pit": bool(state.pit_this_lap or state.car.in_pits),
            "deg_rate": estimate.rate_s_per_lap,
            "deg_trend": estimate.trend,
        })
    return log


def summarise_vs_observed(log: list[dict], lookback: int = 5) -> dict:
    """
    For every observed pit, did the planner recommend boxing in the
    lookback window before the stop?
    """
    pit_laps = [row["lap"] for row in log if row["observed_pit"]]
    box_actions = {"PIT_NOW", "UNDERCUT", "SC_PIT", "VSC_PIT", "PIT_WINDOW"}
    hits = 0
    misses = []
    by_lap = {row["lap"]: row for row in log}
    for pit_lap in pit_laps:
        # The pit lap snapshot is already on the new set. Score the laps before it.
        window = range(max(1, pit_lap - lookback), pit_lap)
        recommended = any(
            by_lap.get(lap, {}).get("action") in box_actions for lap in window
        )
        if recommended:
            hits += 1
        else:
            misses.append(pit_lap)
    return {
        "laps": len(log),
        "observed_pits": len(pit_laps),
        "ai_agreed": hits,
        "ai_missed_laps": misses,
        "agreement": (hits / len(pit_laps)) if pit_laps else None,
        "ai_box_calls": sum(1 for r in log if r["action"] in box_actions),
    }


def _load_fastf1(year: int, event: str, driver: str) -> list[dict]:
    from src.telemetry.fastf1_replay import FastF1Replay
    replay = FastF1Replay()
    replay.load_session(year=year, event=event, driver_abbr=driver, lap_interval=0.01)
    return list(replay._laps_list)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Compare AI engineer vs observed race")
    parser.add_argument("--fixture", type=str, help="JSON list of snapshots")
    parser.add_argument("--year", type=int)
    parser.add_argument("--event", type=str)
    parser.add_argument("--driver", type=str)
    parser.add_argument("--out", type=str, default=None, help="Write JSONL log")
    args = parser.parse_args(argv)

    if args.fixture:
        snapshots = json.loads(Path(args.fixture).read_text(encoding="utf-8"))
    elif args.year and args.event and args.driver:
        try:
            snapshots = _load_fastf1(args.year, args.event, args.driver.upper())
        except ModuleNotFoundError as exc:
            if exc.name not in {"fastf1", "pandas"}:
                raise
            parser.error("Historical comparison requires: python -m pip install -r requirements-replay.txt")
    else:
        parser.error("Provide --fixture or --year --event --driver")
        return 2

    log = replay_decisions(snapshots)
    summary = summarise_vs_observed(log)

    out_path = Path(args.out) if args.out else None
    if out_path:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with out_path.open("w", encoding="utf-8") as fh:
            for row in log:
                fh.write(json.dumps(row) + "\n")
        print(f"Wrote {len(log)} rows → {out_path}")

    print(json.dumps(summary, indent=2))
    print()
    for row in log:
        mark = " PIT" if row["observed_pit"] else ""
        print(
            f"L{row['lap']:02d} P{row['position']:02d} {row['compound']:<6} "
            f"age {row['age']:2d} {row['track']:<18} → {row['action']:<12}{mark}"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
