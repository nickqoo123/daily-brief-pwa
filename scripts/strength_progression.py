#!/usr/bin/env python3
"""
Automatic Double-Progression Strength Tracker & Garmin Workout Auto-Weight Updater.

For each of the 4 strength workouts (upper1, upper2, lower1, lower2):
- Reads live target weights from the user's Garmin Connect workout templates
- Inspects new (unprocessed) strength_training activities and their ACTIVE exercise sets
- Records last-session actual reps/weights and sets-at-ceiling count for PWA display
- When ALL target sets (e.g. 4/4) hit >= target weight AND >= repMax:
  - Automatically increases the exercise weight by stepKg (+5 kg for heavy barbell/Smith compounds, +2.5 kg for others)
  - Updates the Garmin Connect workout template in place via api.update_workout(...)
  - Queues the updated workout to the user's watch via api.push_workout_to_device(...)
- Tracks processedActivityIds so no activity can ever trigger a duplicate weight increase.
"""
from __future__ import annotations

import copy
from typing import Any

STRENGTH_PROGRAM: dict[str, dict[str, Any]] = {
    "upper1": {
        "workoutId": 1792375556,
        "workoutName": "上半身1",
        "exercises": [
            {
                "id": "incline_db_bench",
                "name": "上斜啞鈴臥推（單手）",
                "category": "BENCH_PRESS",
                "exerciseName": "INCLINE_DUMBBELL_BENCH_PRESS",
                "sets": 4,
                "repMin": 8,
                "repMax": 12,
                "defaultWeight": 40.0,
                "stepKg": 2.5,
                "prefix": "",
                "note": "雙進階模式",
            },
            {
                "id": "seated_cable_row",
                "name": "坐姿划船（中窄握）",
                "category": "ROW",
                "exerciseName": "SEATED_CABLE_ROW",
                "sets": 4,
                "repMin": 10,
                "repMax": 15,
                "defaultWeight": 65.0,
                "stepKg": 2.5,
                "prefix": "",
                "note": "雙進階模式",
            },
            {
                "id": "cable_lateral_raise",
                "name": "線纜側平舉",
                "category": "LATERAL_RAISE",
                "exerciseName": "ONE_ARM_CABLE_LATERAL_RAISE",
                "sets": 4,
                "repMin": 15,
                "repMax": 20,
                "defaultWeight": 27.5,
                "stepKg": 2.5,
                "prefix": "",
                "note": "雙進階模式",
            },
            {
                "id": "triceps_pressdown",
                "name": "三頭下壓",
                "category": "TRICEPS_EXTENSION",
                "exerciseName": "TRICEPS_PRESSDOWN",
                "sets": 4,
                "repMin": 12,
                "repMax": 15,
                "defaultWeight": 20.0,
                "stepKg": 2.5,
                "prefix": "",
                "note": "雙進階模式",
            },
        ],
    },
    "upper2": {
        "workoutId": 1794450992,
        "workoutName": "上半身2",
        "exercises": [
            {
                "id": "machine_chest_press",
                "name": "器械胸推",
                "category": "BENCH_PRESS",
                "exerciseName": "",
                "sets": 4,
                "repMin": 10,
                "repMax": 15,
                "defaultWeight": 80.0,
                "stepKg": 2.5,
                "prefix": "",
                "note": "雙進階模式",
            },
            {
                "id": "weighted_pull_up",
                "name": "負重引體向上",
                "category": "PULL_UP",
                "exerciseName": "WEIGHTED_PULL_UP",
                "sets": 4,
                "repMin": 8,
                "repMax": 12,
                "defaultWeight": 5.0,
                "stepKg": 2.5,
                "prefix": "+",
                "note": "不使用拉力帶",
            },
            {
                "id": "face_pull",
                "name": "面拉 Face Pull",
                "category": "ROW",
                "exerciseName": "FACE_PULL",
                "sets": 4,
                "repMin": 15,
                "repMax": 20,
                "defaultWeight": 60.0,
                "stepKg": 2.5,
                "prefix": "",
                "note": "肩後束與外旋穩定",
            },
            {
                "id": "barbell_biceps_curl",
                "name": "二頭彎舉（短槓）",
                "category": "CURL",
                "exerciseName": "BARBELL_BICEPS_CURL",
                "sets": 4,
                "repMin": 12,
                "repMax": 15,
                "defaultWeight": 17.5,
                "stepKg": 2.5,
                "prefix": "",
                "note": "雙進階模式",
            },
        ],
    },
    "lower1": {
        "workoutId": 1794450993,
        "workoutName": "下半身1",
        "exercises": [
            {
                "id": "barbell_back_squat",
                "name": "槓鈴深蹲",
                "category": "SQUAT",
                "exerciseName": "BARBELL_BACK_SQUAT",
                "sets": 4,
                "repMin": 8,
                "repMax": 10,
                "defaultWeight": 120.0,
                "stepKg": 5.0,
                "prefix": "",
                "note": "無護腰・專注核心腹壓",
            },
            {
                "id": "leg_ext_l1",
                "name": "雙腿伸展",
                "category": "CRUNCH",
                "exerciseName": "WEIGHTED_LEG_EXTENSIONS",
                "sets": 4,
                "repMin": 12,
                "repMax": 15,
                "defaultWeight": 75.0,
                "stepKg": 2.5,
                "prefix": "",
                "note": "雙進階模式",
            },
            {
                "id": "leg_curl_l1",
                "name": "俯臥腿彎舉",
                "category": "LEG_CURL",
                "exerciseName": "WEIGHTED_LEG_CURL",
                "sets": 4,
                "repMin": 12,
                "repMax": 15,
                "defaultWeight": 32.5,
                "stepKg": 2.5,
                "prefix": "",
                "note": "雙進階模式",
            },
            {
                "id": "hanging_leg_raise",
                "name": "懸垂舉腿（慢速）",
                "category": "LEG_RAISE",
                "exerciseName": "WEIGHTED_HANGING_LEG_RAISE",
                "sets": 4,
                "repMin": 15,
                "repMax": 20,
                "defaultWeight": 2.5,
                "stepKg": 2.5,
                "prefix": "",
                "note": "無拉力帶・慢速離心",
            },
        ],
    },
    "lower2": {
        "workoutId": 1794450994,
        "workoutName": "下半身2",
        "exercises": [
            {
                "id": "smith_rdl",
                "name": "史密斯羅馬尼亞硬舉",
                "category": "DEADLIFT",
                "exerciseName": "ROMANIAN_DEADLIFT",
                "sets": 4,
                "repMin": 10,
                "repMax": 12,
                "defaultWeight": 130.0,
                "stepKg": 5.0,
                "prefix": "",
                "note": "雙進階模式",
            },
            {
                "id": "leg_ext_l2",
                "name": "雙腿伸展",
                "category": "CRUNCH",
                "exerciseName": "WEIGHTED_LEG_EXTENSIONS",
                "sets": 4,
                "repMin": 12,
                "repMax": 15,
                "defaultWeight": 77.5,
                "stepKg": 2.5,
                "prefix": "",
                "note": "雙進階模式",
            },
            {
                "id": "leg_curl_l2",
                "name": "俯臥腿彎舉",
                "category": "LEG_CURL",
                "exerciseName": "WEIGHTED_LEG_CURL",
                "sets": 4,
                "repMin": 12,
                "repMax": 15,
                "defaultWeight": 32.5,
                "stepKg": 2.5,
                "prefix": "",
                "note": "雙進階模式",
            },
            {
                "id": "kneeling_cable_crunch",
                "name": "跪姿線纜捲腹",
                "category": "CRUNCH",
                "exerciseName": "KNEELING_CABLE_CRUNCH",
                "sets": 4,
                "repMin": 12,
                "repMax": 15,
                "defaultWeight": 65.0,
                "stepKg": 2.5,
                "prefix": "",
                "note": "核心控制",
            },
        ],
    },
}


def _fmt_kg(val: float) -> str:
    v = round(float(val), 2)
    return str(int(v)) if v == int(v) else f"{v:g}"


def _norm_name(text: str | None) -> str:
    return "".join((text or "").split()).lower()


def _matches_exercise(spec: dict[str, Any], cat: str | None, ex_name: str | None) -> bool:
    s_cat = (spec.get("category") or "").upper()
    s_name = (spec.get("exerciseName") or "").upper()
    a_cat = (cat or "").upper()
    a_name = (ex_name or "").upper()
    if not a_cat or a_cat != s_cat:
        return False
    if not s_name or s_name == s_cat:
        return a_name in ("", s_cat)
    return a_name == s_name


def _find_workout_key(
    workout_id: int | None,
    activity_name: str | None,
    id_to_key: dict[int, str],
) -> str | None:
    if workout_id and int(workout_id) in id_to_key:
        return id_to_key[int(workout_id)]
    norm = _norm_name(activity_name)
    for k, cfg in STRENGTH_PROGRAM.items():
        if norm == _norm_name(cfg["workoutName"]):
            return k
    return None


def _extract_active_sets(sets_resp: dict[str, Any] | None) -> list[dict[str, Any]]:
    raw_sets = (sets_resp or {}).get("exerciseSets") or []
    out: list[dict[str, Any]] = []
    for s in raw_sets:
        if s.get("setType") != "ACTIVE":
            continue
        reps = s.get("repetitionCount")
        if not reps or reps <= 0:
            continue
        ex_list = s.get("exercises") or []
        cat = ex_list[0].get("category") if ex_list and isinstance(ex_list[0], dict) else None
        ex_name = ex_list[0].get("name") if ex_list and isinstance(ex_list[0], dict) else None
        if (cat or "").upper() == "UNKNOWN":
            continue
        w_raw = s.get("weight")
        w_kg = round(float(w_raw) / 1000.0, 2) if (w_raw is not None and float(w_raw) > 0) else 0.0
        out.append({
            "category": (cat or "").upper(),
            "exerciseName": (ex_name or "").upper(),
            "weight": w_kg,
            "reps": int(reps),
        })
    return out


def _group_sets_by_exercise(
    exercises: list[dict[str, Any]],
    active_sets: list[dict[str, Any]],
) -> dict[str, list[dict[str, Any]]]:
    grouped: dict[str, list[dict[str, Any]]] = {ex["id"]: [] for ex in exercises}
    for s in active_sets:
        for ex in exercises:
            if _matches_exercise(ex, s["category"], s["exerciseName"]):
                grouped[ex["id"]].append(s)
                break
    return grouped


def _format_sets_summary(sets: list[dict[str, Any]], target_w: float) -> str:
    if not sets:
        return ""
    weights = [s["weight"] for s in sets]
    if all(abs(w - target_w) < 0.1 for w in weights):
        return ", ".join(str(s["reps"]) for s in sets)
    chunks: list[str] = []
    cur_w = None
    cur_reps: list[str] = []
    for s in sets:
        if cur_w is None or abs(s["weight"] - cur_w) >= 0.1:
            if cur_w is not None:
                chunks.append(f"{_fmt_kg(cur_w)}×{', '.join(cur_reps)}")
            cur_w = s["weight"]
            cur_reps = [str(s["reps"])]
        else:
            cur_reps.append(str(s["reps"]))
    if cur_w is not None:
        chunks.append(f"{_fmt_kg(cur_w)}×{', '.join(cur_reps)}")
    return " / ".join(chunks)


def _read_template_weights(workout_detail: dict[str, Any], exercises: list[dict[str, Any]]) -> dict[str, float]:
    weights: dict[str, float] = {}
    segs = workout_detail.get("workoutSegments") or []
    if not segs:
        return weights
    steps = segs[0].get("workoutSteps") or []
    for idx, st in enumerate(steps):
        sub_steps = st.get("workoutSteps") or []
        active = next((x for x in sub_steps if (x.get("stepType") or {}).get("stepTypeKey") == "interval"), None)
        if not active:
            continue
        w_val = active.get("weightValue")
        if w_val is None:
            continue
        matched = None
        for ex in exercises:
            if _matches_exercise(ex, active.get("category"), active.get("exerciseName")):
                matched = ex
                break
        if matched is None and idx < len(exercises):
            matched = exercises[idx]
        if matched is not None:
            weights[matched["id"]] = round(float(w_val), 2)
    return weights


def _apply_weights_to_template(
    workout_detail: dict[str, Any],
    exercises: list[dict[str, Any]],
    weight_updates: dict[str, tuple[float, float]],
) -> dict[str, Any]:
    updated = copy.deepcopy(workout_detail)
    segs = updated.get("workoutSegments") or []
    if not segs:
        return updated
    steps = segs[0].get("workoutSteps") or []
    for idx, st in enumerate(steps):
        sub_steps = st.get("workoutSteps") or []
        active = next((x for x in sub_steps if (x.get("stepType") or {}).get("stepTypeKey") == "interval"), None)
        if not active:
            continue
        matched = None
        for ex in exercises:
            if _matches_exercise(ex, active.get("category"), active.get("exerciseName")):
                matched = ex
                break
        if matched is None and idx < len(exercises):
            matched = exercises[idx]
        if matched and matched["id"] in weight_updates:
            new_w, step_kg = weight_updates[matched["id"]]
            active["weightValue"] = float(new_w)
            active["weightUnit"] = {"unitId": 8, "unitKey": "kilogram", "factor": 1000.0}
            active["description"] = (
                f"{matched['name']} {matched['repMin']}-{matched['repMax']}次 · "
                f"自動升重+{_fmt_kg(step_kg)}kg"
            )
    return updated


def _upsert_exercise_history(st: dict[str, Any], ex_id: str, date_str: str, sets_pairs: list[list[float]]) -> None:
    if not date_str or not sets_pairs:
        return
    best_e1rm = 0.0
    best_w = 0.0
    best_r = 0
    for item in sets_pairs:
        if not isinstance(item, (list, tuple)) or len(item) < 2:
            continue
        w = float(item[0] or 0)
        r = int(item[1] or 0)
        if r <= 0:
            continue
        e1rm = round(w * (1.0 + r / 30.0), 1) if w > 0 else 0.0
        if (e1rm, w, r) > (best_e1rm, best_w, best_r):
            best_e1rm, best_w, best_r = e1rm, round(w, 2), r
    if best_r <= 0:
        return
    hist_map = st.setdefault("history", {})
    rows = {str(x[0])[:10]: x for x in (hist_map.get(ex_id) or []) if isinstance(x, list) and len(x) >= 4}
    rows[date_str[:10]] = [date_str[:10], best_w, best_r, best_e1rm]
    hist_map[ex_id] = [rows[k] for k in sorted(rows.keys())][-60:]


def ensure_strength_state(payload: dict[str, Any]) -> dict[str, Any]:
    st = payload.setdefault("strength", {})
    st.setdefault("processedActivityIds", [])
    st.setdefault("progressionLog", [])
    st.setdefault("history", {})
    workouts_state = st.setdefault("workouts", {})

    for w_key, cfg in STRENGTH_PROGRAM.items():
        w_state = workouts_state.setdefault(w_key, {})
        w_state["workoutId"] = w_state.get("workoutId") or cfg["workoutId"]
        w_state["workoutName"] = cfg["workoutName"]
        existing_ex = {e["id"]: e for e in (w_state.get("exercises") or []) if isinstance(e, dict) and e.get("id")}
        merged_exs = []
        for spec in cfg["exercises"]:
            prev = existing_ex.get(spec["id"], {})
            ls = prev.get("lastSession")
            if ls and ls.get("date") and ls.get("sets") and not st["history"].get(spec["id"]):
                _upsert_exercise_history(st, spec["id"], ls["date"], ls["sets"])
            merged_exs.append({
                "id": spec["id"],
                "name": spec["name"],
                "sets": spec["sets"],
                "repMin": spec["repMin"],
                "repMax": spec["repMax"],
                "stepKg": spec["stepKg"],
                "prefix": spec["prefix"],
                "note": spec["note"],
                "weight": round(float(prev.get("weight", spec["defaultWeight"])), 2),
                "lastSession": ls,
                "autoUpgraded": prev.get("autoUpgraded"),
            })
        w_state["exercises"] = merged_exs
    return st


def evaluate_exercise_progression(
    spec: dict[str, Any],
    target_weight: float,
    sets: list[dict[str, Any]],
    session_date: str,
    activity_id: int,
) -> dict[str, Any]:
    req_sets = int(spec["sets"])
    rep_max = int(spec["repMax"])
    step_kg = float(spec["stepKg"])

    evaluated = sets[:req_sets] if len(sets) >= req_sets else sets
    sets_at_ceiling = sum(
        1 for s in evaluated
        if s["reps"] >= rep_max and s["weight"] >= target_weight - 0.1
    )
    hit_full = len(evaluated) >= req_sets and sets_at_ceiling >= req_sets

    new_weight = round(target_weight + step_kg, 2) if hit_full else target_weight
    summary_str = _format_sets_summary(sets, target_weight)
    return {
        "hitFull": hit_full,
        "setsAtCeiling": sets_at_ceiling,
        "requiredSets": req_sets,
        "oldWeight": target_weight,
        "newWeight": new_weight,
        "stepKg": step_kg,
        "lastSession": {
            "date": session_date,
            "activityId": activity_id,
            "sets": [[s["weight"], s["reps"]] for s in sets],
            "summary": summary_str,
            "setsAtCeiling": sets_at_ceiling,
            "requiredSets": req_sets,
            "hitFull": hit_full,
        },
    }


def sync_strength_progression(api: Any, payload: dict[str, Any], latest_acts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """
    Sync live Garmin workout templates, evaluate new strength activities for double progression,
    auto-bump weights on Garmin Connect + push to watch when all sets hit repMax, and update payload['strength'].
    Returns list of newly triggered progression events.
    """
    st = ensure_strength_state(payload)
    processed_ids = {int(x) for x in st.get("processedActivityIds") or []}

    # 1. Discover current Garmin workout IDs by name (in case user recreated one) and read live weights
    live_templates: dict[str, dict[str, Any]] = {}
    id_to_key: dict[int, str] = {}
    try:
        all_workouts = api.get_workouts(0, 50) or []
        by_norm_name = {
            _norm_name(w.get("workoutName")): w.get("workoutId")
            for w in all_workouts
            if (w.get("sportType") or {}).get("sportTypeKey") == "strength_training"
        }
        for w_key, cfg in STRENGTH_PROGRAM.items():
            wid = by_norm_name.get(_norm_name(cfg["workoutName"])) or st["workouts"][w_key].get("workoutId") or cfg["workoutId"]
            if wid:
                wid = int(wid)
                st["workouts"][w_key]["workoutId"] = wid
                id_to_key[wid] = w_key
                try:
                    detail = api.get_workout_by_id(wid)
                    if detail:
                        live_templates[w_key] = detail
                        live_weights = _read_template_weights(detail, cfg["exercises"])
                        for ex_state in st["workouts"][w_key]["exercises"]:
                            if ex_state["id"] in live_weights:
                                ex_state["weight"] = live_weights[ex_state["id"]]
                except Exception as exc:
                    print(f"[warn] Could not read Garmin workout {w_key}: {type(exc).__name__}: {exc}")
    except Exception as exc:
        print(f"[warn] Could not list Garmin workouts: {type(exc).__name__}: {exc}")
        for w_key, cfg in STRENGTH_PROGRAM.items():
            wid = st["workouts"][w_key].get("workoutId") or cfg["workoutId"]
            if wid:
                id_to_key[int(wid)] = w_key

    # 2. Filter new strength activities and process oldest -> newest
    strength_acts = [
        a for a in (latest_acts or [])
        if (a.get("activityType") or {}).get("typeKey") == "strength_training"
        and a.get("activityId") is not None
        and int(a["activityId"]) not in processed_ids
    ]
    strength_acts.sort(key=lambda a: a.get("startTimeLocal") or "")

    new_events: list[dict[str, Any]] = []

    for act in strength_acts:
        aid = int(act["activityId"])
        session_date = (act.get("startTimeLocal") or "")[:10]
        assoc_wid = None
        try:
            act_detail = api.get_activity(aid) or {}
            assoc_wid = (act_detail.get("metadataDTO") or {}).get("associatedWorkoutId")
        except Exception:
            pass

        w_key = _find_workout_key(assoc_wid, act.get("activityName"), id_to_key)
        if not w_key:
            processed_ids.add(aid)
            continue

        try:
            sets_resp = api.get_activity_exercise_sets(aid)
        except Exception as exc:
            print(f"[warn] get_activity_exercise_sets({aid}) failed: {type(exc).__name__}: {exc}")
            continue

        active_sets = _extract_active_sets(sets_resp)
        if not active_sets:
            processed_ids.add(aid)
            continue

        cfg = STRENGTH_PROGRAM[w_key]
        w_state = st["workouts"][w_key]
        grouped = _group_sets_by_exercise(cfg["exercises"], active_sets)
        weight_updates: dict[str, tuple[float, float]] = {}

        for spec, ex_state in zip(cfg["exercises"], w_state["exercises"]):
            ex_sets = grouped.get(spec["id"]) or []
            if not ex_sets:
                continue
            target_w = float(ex_state["weight"])
            ev = evaluate_exercise_progression(spec, target_w, ex_sets, session_date, aid)
            ex_state["lastSession"] = ev["lastSession"]
            _upsert_exercise_history(st, spec["id"], session_date, ev["lastSession"]["sets"])

            if ev["hitFull"]:
                ex_state["weight"] = ev["newWeight"]
                ex_state["autoUpgraded"] = {
                    "date": session_date,
                    "from": ev["oldWeight"],
                    "to": ev["newWeight"],
                    "stepKg": ev["stepKg"],
                    "activityId": aid,
                }
                weight_updates[spec["id"]] = (ev["newWeight"], ev["stepKg"])
                event = {
                    "date": session_date,
                    "workoutKey": w_key,
                    "workoutName": cfg["workoutName"],
                    "exerciseId": spec["id"],
                    "exerciseName": spec["name"],
                    "from": ev["oldWeight"],
                    "to": ev["newWeight"],
                    "stepKg": ev["stepKg"],
                    "activityId": aid,
                }
                new_events.append(event)
                st["progressionLog"].insert(0, event)
                st["progressionLog"] = st["progressionLog"][:30]
            else:
                # Clear stale upgrade badge once user has performed a session at the new weight
                if ex_state.get("autoUpgraded") and ex_state["autoUpgraded"].get("activityId") != aid:
                    ex_state["autoUpgraded"] = None

        w_state["lastDate"] = session_date

        # 3. Push upgraded weights back into Garmin Connect workout template + watch queue
        if weight_updates and w_key in live_templates:
            wid = int(w_state["workoutId"])
            updated_tpl = _apply_weights_to_template(live_templates[w_key], cfg["exercises"], weight_updates)
            try:
                api.update_workout(wid, updated_tpl)
                live_templates[w_key] = updated_tpl
                print(
                    f"[info] Auto-upgraded Garmin workout {w_key} ({len(weight_updates)} exercise(s) increased)"
                )
                try:
                    api.push_workout_to_device(wid)
                    print(f"[info] Queued updated Garmin workout {w_key} to watch")
                except Exception as exc:
                    print(f"[warn] push_workout_to_device({w_key}) skipped: {type(exc).__name__}: {exc}")
            except Exception as exc:
                print(f"[warn] update_workout({w_key}) failed: {type(exc).__name__}: {exc}")

        processed_ids.add(aid)

    st["processedActivityIds"] = sorted(processed_ids)[-100:]
    return new_events
