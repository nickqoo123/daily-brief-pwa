#!/usr/bin/env python3
"""
Automatic Running Difficulty & Pace Progression Engine.

Reads the user's live Garmin 5K / 10K race predictions and dynamically computes
evidence-based training targets:
- Day 6 Intervals (Day6 4x1km間歇跑): 5K predicted pace ±5 s/km; scales 4x1km -> 5x1km once 5K <= 25:00
- Day 6 Tempo (Day6 節奏跑): 10K predicted pace +5..+20 s/km; scales 20 min -> 25 min once 10K <= 55:00
- Day 2 Easy Run (Day2 輕鬆有氧跑): keeps aerobic HR target 138-150 bpm (naturally speeds up with fitness)
  and provides dynamic easy pace guidance (10K pace +30..+60 s/km) for the PWA.

Anti-jitter rule: only updates Garmin Connect workouts and pushes to the watch when
target pace shifts by >= 5 s/km or volume tier (reps / tempo duration) changes.
"""
from __future__ import annotations

import copy
from typing import Any

RUNNING_WORKOUTS = {
    "easy": {"workoutId": 1795118900, "workoutName": "Day2 輕鬆有氧跑"},
    "tempo": {"workoutId": 1795118903, "workoutName": "Day6 節奏跑"},
    "interval": {"workoutId": 1795118905, "workoutName": "Day6 4x1km間歇跑"},
}


def _round5(sec: float) -> int:
    return int(round(sec / 5.0) * 5)


def _fmt_pace(sec: int) -> str:
    m, s = divmod(int(sec), 60)
    return f"{m}:{s:02d}"


def _pace_to_mps(sec: int) -> float:
    return round(1000.0 / float(sec), 6)


def compute_running_targets(time_5k_sec: float | None, time_10k_sec: float | None) -> dict[str, Any] | None:
    if not time_5k_sec or not time_10k_sec:
        return None
    t5 = float(time_5k_sec)
    t10 = float(time_10k_sec)
    if not (750 <= t5 <= 3600) or not (1600 <= t10 <= 7500):
        return None

    p5k = _round5(t5 / 5.0)
    p10k = _round5(t10 / 10.0)

    # Intervals anchored to 5K pace (±5s/km), volume upgrades 4 -> 5 reps at sub-25 5K
    int_fast = max(210, p5k - 5)
    int_slow = p5k + 5
    int_reps = 5 if t5 <= 1500 else 4

    # Tempo anchored to 10K pace (+5..+20s/km), duration upgrades 20 -> 25 min at sub-55 10K
    tmp_fast = max(230, p10k + 5)
    tmp_slow = p10k + 20
    tmp_min = 25 if t10 <= 3300 else 20

    # Easy pace reference (HR 138-150 bpm remains primary cue)
    easy_fast = p10k + 30
    easy_slow = p10k + 60

    return {
        "pred5kSec": int(round(t5)),
        "pred10kSec": int(round(t10)),
        "intervalFastSec": int_fast,
        "intervalSlowSec": int_slow,
        "intervalReps": int_reps,
        "intervalPaceRange": f"{_fmt_pace(int_fast)}–{_fmt_pace(int_slow)}",
        "tempoFastSec": tmp_fast,
        "tempoSlowSec": tmp_slow,
        "tempoMin": tmp_min,
        "tempoPaceRange": f"{_fmt_pace(tmp_fast)}–{_fmt_pace(tmp_slow)}",
        "easyFastSec": easy_fast,
        "easySlowSec": easy_slow,
        "easyPaceRange": f"{_fmt_pace(easy_fast)}–{_fmt_pace(easy_slow)}",
    }


def _update_tempo_template(tpl: dict[str, Any], targets: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(tpl)
    segs = out.get("workoutSegments") or []
    if not segs:
        return out
    out["description"] = (
        f"Day 6 高品質節奏跑：1.5km 暖身 → {targets['tempoMin']}分節奏跑"
        f"（{targets['tempoPaceRange']}/km，依 Garmin 預測自動調速）→ 1.5km 緩和"
    )
    for st in segs[0].get("workoutSteps") or []:
        if (st.get("stepType") or {}).get("stepTypeKey") == "interval":
            st["endConditionValue"] = float(targets["tempoMin"] * 60)
            st["targetType"] = {"workoutTargetTypeId": 6, "workoutTargetTypeKey": "pace.zone", "displayOrder": 6}
            st["targetValueOne"] = _pace_to_mps(targets["tempoSlowSec"])
            st["targetValueTwo"] = _pace_to_mps(targets["tempoFastSec"])
            st["description"] = f"節奏跑 {targets['tempoPaceRange']}/km（自動調速）"
    return out


def _update_interval_template(tpl: dict[str, Any], targets: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(tpl)
    segs = out.get("workoutSegments") or []
    if not segs:
        return out
    out["description"] = (
        f"Day 6 高品質間歇：1.5km 暖身 → {targets['intervalReps']}×"
        f"(1km {targets['intervalPaceRange']}/km + 2:30 慢跑恢復) → 1.5km 緩和"
    )
    for st in segs[0].get("workoutSteps") or []:
        if st.get("type") == "RepeatGroupDTO":
            st["numberOfIterations"] = int(targets["intervalReps"])
            st["endConditionValue"] = float(targets["intervalReps"])
            for sub in st.get("workoutSteps") or []:
                if (sub.get("stepType") or {}).get("stepTypeKey") == "interval":
                    sub["targetType"] = {"workoutTargetTypeId": 6, "workoutTargetTypeKey": "pace.zone", "displayOrder": 6}
                    sub["targetValueOne"] = _pace_to_mps(targets["intervalSlowSec"])
                    sub["targetValueTwo"] = _pace_to_mps(targets["intervalFastSec"])
                    sub["description"] = f"1 km 間歇 {targets['intervalPaceRange']}/km（自動調速）"
    return out


def sync_running_progression(
    api: Any,
    payload: dict[str, Any],
    today_str: str,
    allow_garmin_push: bool = True,
) -> list[dict[str, Any]]:
    """
    Compute latest running targets from Garmin race predictions and, if changed by >= 5 s/km
    or volume tier changed, update Garmin Connect running workouts in place + push to watch.
    """
    rp = (payload.get("benchmarks") or {}).get("racePredictions") or {}
    targets = compute_running_targets(rp.get("time5K"), rp.get("time10K"))
    if not targets:
        return []

    run_state = payload.setdefault("running", {})
    run_state.setdefault("workouts", {k: dict(v) for k, v in RUNNING_WORKOUTS.items()})
    run_state.setdefault("progressionLog", [])
    prev = run_state.get("targets")

    # Discover workout IDs by name in case recreated
    if allow_garmin_push:
        try:
            all_w = api.get_workouts(0, 50) or []
            by_name = {
                (w.get("workoutName") or "").strip(): int(w["workoutId"])
                for w in all_w
                if (w.get("sportType") or {}).get("sportTypeKey") == "running" and w.get("workoutId")
            }
            for k, cfg in RUNNING_WORKOUTS.items():
                if cfg["workoutName"] in by_name:
                    run_state["workouts"][k]["workoutId"] = by_name[cfg["workoutName"]]
        except Exception:
            pass

    tempo_changed = (
        prev is None
        or abs(targets["tempoFastSec"] - int(prev.get("tempoFastSec", targets["tempoFastSec"]))) >= 5
        or targets["tempoMin"] != int(prev.get("tempoMin", targets["tempoMin"]))
    )
    interval_changed = (
        prev is None
        or abs(targets["intervalFastSec"] - int(prev.get("intervalFastSec", targets["intervalFastSec"]))) >= 5
        or targets["intervalReps"] != int(prev.get("intervalReps", targets["intervalReps"]))
    )

    events: list[dict[str, Any]] = []
    is_initial_seed = prev is None

    if allow_garmin_push and (tempo_changed or interval_changed):
        if tempo_changed:
            wid = int(run_state["workouts"]["tempo"]["workoutId"])
            try:
                tpl = api.get_workout_by_id(wid)
                updated = _update_tempo_template(tpl, targets)
                api.update_workout(wid, updated)
                try:
                    api.push_workout_to_device(wid)
                except Exception as exc:
                    print(f"[warn] push_workout_to_device(tempo) skipped: {type(exc).__name__}: {exc}")
                print(f"[info] Synced Garmin Tempo workout ({targets['tempoMin']}m @ {targets['tempoPaceRange']}/km)")
                if not is_initial_seed:
                    ev = {
                        "date": today_str,
                        "workout": "Day6 節奏跑",
                        "from": f"{prev.get('tempoMin')}分 @ {prev.get('tempoPaceRange')}/km",
                        "to": f"{targets['tempoMin']}分 @ {targets['tempoPaceRange']}/km",
                    }
                    events.append(ev)
                    run_state["progressionLog"].insert(0, ev)
            except Exception as exc:
                print(f"[warn] update_workout(tempo) failed: {type(exc).__name__}: {exc}")

        if interval_changed:
            wid = int(run_state["workouts"]["interval"]["workoutId"])
            try:
                tpl = api.get_workout_by_id(wid)
                updated = _update_interval_template(tpl, targets)
                api.update_workout(wid, updated)
                try:
                    api.push_workout_to_device(wid)
                except Exception as exc:
                    print(f"[warn] push_workout_to_device(interval) skipped: {type(exc).__name__}: {exc}")
                print(f"[info] Synced Garmin Interval workout ({targets['intervalReps']}x1km @ {targets['intervalPaceRange']}/km)")
                if not is_initial_seed:
                    ev = {
                        "date": today_str,
                        "workout": "Day6 間歇跑",
                        "from": f"{prev.get('intervalReps')}×1km @ {prev.get('intervalPaceRange')}/km",
                        "to": f"{targets['intervalReps']}×1km @ {targets['intervalPaceRange']}/km",
                    }
                    events.append(ev)
                    run_state["progressionLog"].insert(0, ev)
            except Exception as exc:
                print(f"[warn] update_workout(interval) failed: {type(exc).__name__}: {exc}")

    # Always store latest targets (keep prev pace if jitter < 5s so UI matches watch!)
    if prev is not None:
        merged_targets = dict(prev)
        merged_targets["pred5kSec"] = targets["pred5kSec"]
        merged_targets["pred10kSec"] = targets["pred10kSec"]
        merged_targets["easyFastSec"] = targets["easyFastSec"]
        merged_targets["easySlowSec"] = targets["easySlowSec"]
        merged_targets["easyPaceRange"] = targets["easyPaceRange"]
        if tempo_changed:
            merged_targets.update({
                "tempoFastSec": targets["tempoFastSec"],
                "tempoSlowSec": targets["tempoSlowSec"],
                "tempoMin": targets["tempoMin"],
                "tempoPaceRange": targets["tempoPaceRange"],
            })
        if interval_changed:
            merged_targets.update({
                "intervalFastSec": targets["intervalFastSec"],
                "intervalSlowSec": targets["intervalSlowSec"],
                "intervalReps": targets["intervalReps"],
                "intervalPaceRange": targets["intervalPaceRange"],
            })
        run_state["targets"] = merged_targets
    else:
        run_state["targets"] = targets

    run_state["progressionLog"] = run_state["progressionLog"][:20]
    run_state["updatedDate"] = today_str
    if events:
        run_state["lastUpgraded"] = {"date": today_str, "events": events}
    return events
