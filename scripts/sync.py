#!/usr/bin/env python3
"""
Resilient Encrypted Daily Sync for Garmin Connect + Taiwan Market + SpaceX/NVDA.
- Decrypts docs/data.enc.json in memory using DASHBOARD_PASSCODE (AES-256-GCM + PBKDF2-SHA256)
- Incrementally syncs Garmin Connect (4 days + latest 10 activities) using cached OAuth tokenstore
- Syncs TWSE official BFI82U (外資/投信/自營商) + FMTQIK + yfinance (^TWII, ^SOX, ^IXIC, SPCX, NVDA)
- Syncs today's TWSE & SpaceX news via Google News RSS
- Re-encrypts into docs/data.enc.json (never writes plaintext personal data into git)
"""
import argparse
import base64
import datetime as dt
import io
import json
import os
import tarfile
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path
from zoneinfo import ZoneInfo

import requests
import yfinance as yf
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
from garminconnect import Garmin

from market_events import build_upcoming_events
from running_progression import sync_running_progression
from strength_progression import sync_strength_progression

TZ = ZoneInfo("Asia/Taipei")
REPO_ROOT = Path(__file__).resolve().parent.parent
ENC_FILE = REPO_ROOT / "docs" / "data.enc.json"
META_FILE = REPO_ROOT / "docs" / "meta.json"
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    )
}
PBKDF2_ITERS = 100_000


def derive_key(passcode: str, salt: bytes) -> bytes:
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=32,
        salt=salt,
        iterations=PBKDF2_ITERS,
    )
    return kdf.derive(passcode.encode("utf-8"))


def encrypt_payload(payload: dict, passcode: str) -> dict:
    salt = os.urandom(16)
    iv = os.urandom(12)
    key = derive_key(passcode, salt)
    plaintext = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    ct = AESGCM(key).encrypt(iv, plaintext, None)
    return {
        "v": 1,
        "alg": "AES-256-GCM",
        "kdf": "PBKDF2-SHA256",
        "iter": PBKDF2_ITERS,
        "salt": base64.b64encode(salt).decode("ascii"),
        "iv": base64.b64encode(iv).decode("ascii"),
        "ct": base64.b64encode(ct).decode("ascii"),
    }


def decrypt_payload(blob: dict, passcode: str) -> dict:
    salt = base64.b64decode(blob["salt"])
    iv = base64.b64decode(blob["iv"])
    ct = base64.b64decode(blob["ct"])
    key = derive_key(passcode, salt)
    pt = AESGCM(key).decrypt(iv, ct, None)
    return json.loads(pt.decode("utf-8"))


def login_garmin(tmpdir: Path) -> Garmin:
    token_b64 = os.environ.get("GARMIN_TOKENSTORE_B64")
    token_dir = Path(os.environ.get("GARMIN_TOKENSTORE", "/home/antigravity/.garminconnect"))
    if token_b64:
        token_dir = tmpdir / "garmin_tokens"
        token_dir.mkdir(parents=True, exist_ok=True)
        raw = base64.b64decode(token_b64)
        with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as tf:
            tf.extractall(token_dir)

    api = Garmin(
        email=os.environ.get("GARMIN_EMAIL"),
        password=os.environ.get("GARMIN_PASSWORD"),
    )
    if token_dir.exists() and any(token_dir.iterdir()):
        api.login(str(token_dir))
    else:
        api.login()
    try:
        token_dir.mkdir(parents=True, exist_ok=True)
        api.client.dump(str(token_dir))
    except Exception:
        pass
    return api


def upsert_weight(payload: dict, date_str: str, weight_kg: float) -> None:
    w_map = {}
    for item in payload.get("weights") or []:
        if isinstance(item, list) and len(item) >= 2 and item[0] and item[1] is not None:
            try:
                w_map[str(item[0])[:10]] = round(float(item[1]), 2)
            except (TypeError, ValueError):
                continue
    w_map[date_str] = round(float(weight_kg), 2)
    sorted_weights = [[d, w_map[d]] for d in sorted(w_map.keys())]
    payload["weights"] = sorted_weights
    if sorted_weights:
        latest_d, latest_w = sorted_weights[-1]
        payload.setdefault("today", {})["weightKg"] = latest_w
        payload["today"]["weightDate"] = latest_d


def _normalize_garmin_kg(raw_val) -> float | None:
    if raw_val is None:
        return None
    try:
        v = float(raw_val)
    except (TypeError, ValueError):
        return None
    if v > 500:
        v = v / 1000.0
    if 20.0 <= v <= 300.0:
        return round(v, 2)
    return None


def _classify_activity_category(type_key: str) -> str:
    k = (type_key or "").lower()
    if "running" in k:
        return "跑步"
    if "strength" in k or "training" in k:
        return "重訓"
    if "hiking" in k:
        return "健行"
    if "walking" in k:
        return "步行"
    return type_key or "運動"


def build_recent_activities(latest_acts: list[dict], limit: int = 6) -> list[dict]:
    items = []
    for a in (latest_acts or [])[:limit]:
        dist_m = a.get("distance") or 0
        dur_s = a.get("duration") or 0
        type_key = (a.get("activityType") or {}).get("typeKey") or ""
        category = _classify_activity_category(type_key)
        items.append({
            "date": (a.get("startTimeLocal") or "")[:10] or "-",
            "name": a.get("activityName") or category,
            "category": category,
            "durationMin": int(round(dur_s / 60)) if dur_s else None,
            "distanceKm": round(dist_m / 1000, 2) if dist_m else None,
        })
    return items


def parse_garmin_weights(resp) -> list[tuple[str, float]]:
    if not isinstance(resp, dict):
        return []
    found: dict[str, float] = {}

    for s in resp.get("dailyWeightSummaries") or []:
        if not isinstance(s, dict):
            continue
        d = s.get("summaryDate") or s.get("calendarDate")
        w_val = None
        latest = s.get("latestWeight")
        if isinstance(latest, dict):
            w_val = latest.get("weight")
            d = d or latest.get("calendarDate")
        if w_val is None:
            metrics = s.get("allWeightMetrics") or []
            if metrics and isinstance(metrics[-1], dict):
                w_val = metrics[-1].get("weight")
                d = d or metrics[-1].get("calendarDate")
        kg = _normalize_garmin_kg(w_val)
        if d and kg is not None:
            found[str(d)[:10]] = kg

    for item in resp.get("dateWeightList") or []:
        if not isinstance(item, dict):
            continue
        d = item.get("calendarDate")
        kg = _normalize_garmin_kg(item.get("weight"))
        if d and kg is not None:
            found[str(d)[:10]] = kg

    return sorted(found.items())


def sync_garmin(
    payload: dict,
    now_tw: dt.datetime,
    weight_entry: tuple[str, float] | None = None,
    weight_only: bool = False,
) -> tuple[bool, bool | None]:
    today = now_tw.date()
    start = today - dt.timedelta(days=3)
    s_str, e_str = start.isoformat(), today.isoformat()
    garmin_weight_uploaded: bool | None = None

    with tempfile.TemporaryDirectory() as td:
        api = login_garmin(Path(td))

        if weight_entry is not None:
            w_date, w_kg = weight_entry
            ts_iso = (
                now_tw.isoformat(timespec="seconds")
                if w_date == e_str
                else f"{w_date}T08:00:00+08:00"
            )
            try:
                api.add_weigh_in(weight=w_kg, unitKey="kg", timestamp=ts_iso)
                garmin_weight_uploaded = True
                print(f"[info] Uploaded weigh-in to Garmin Connect ({w_date})")
            except Exception as exc:
                garmin_weight_uploaded = False
                print(f"[warn] Garmin add_weigh_in failed: {type(exc).__name__}: {exc}")

        try:
            lookback_days = 180 if not payload.get("weights") else 14
            w_start = (today - dt.timedelta(days=lookback_days)).isoformat()
            weigh_resp = api.get_weigh_ins(w_start, e_str)
            for d_str, kg in parse_garmin_weights(weigh_resp):
                upsert_weight(payload, d_str, kg)
        except Exception as exc:
            print(f"[warn] Garmin get_weigh_ins failed (kept cached weights): {type(exc).__name__}: {exc}")

        if weight_entry is not None:
            upsert_weight(payload, weight_entry[0], weight_entry[1])

        if weight_only:
            return True, garmin_weight_uploaded

        daily_map = {r[0]: r for r in payload.get("daily", [])}

        steps_list = api.get_daily_steps(s_str, e_str) or []
        cal_list = api.get_calories_daily(s_str, e_str) or []
        hr_list = api.get_daily_heart_rate_stats(s_str, e_str) or []
        sleep_list = api.get_sleep_daily(s_str, e_str) or []
        sleep_sc_list = api.get_sleep_scores_daily(s_str, e_str) or []
        bb_list = api.get_daily_body_battery_stats(s_str, e_str) or []
        stress_list = api.get_daily_stress_stats(s_str, e_str) or []
        tr_list = api.get_training_readiness_range(s_str, e_str) or []
        hrv_resp = api.get_hrv_data_range(s_str, e_str) or {}
        hrv_list = hrv_resp.get("hrvSummaries") or []

        def ensure(d: str):
            if d not in daily_map:
                daily_map[d] = [d] + [None] * 16
                daily_map[d][4] = ""
            return daily_map[d]

        for x in steps_list:
            if x.get("calendarDate"):
                ensure(x["calendarDate"])[1] = x.get("totalSteps")
        for x in cal_list:
            if x.get("calendarDate"):
                r = ensure(x["calendarDate"])
                if x.get("total") is not None:
                    r[14] = int(round(x["total"]))
                if x.get("active") is not None:
                    r[15] = int(round(x["active"]))
        for x in hr_list:
            if x.get("calendarDate"):
                ensure(x["calendarDate"])[2] = (x.get("values") or {}).get("restingHR")
        for x in hrv_list:
            if x.get("calendarDate"):
                r = ensure(x["calendarDate"])
                r[3] = x.get("lastNightAvg")
                r[4] = x.get("status") or ""
        for x in sleep_sc_list:
            if x.get("calendarDate"):
                ensure(x["calendarDate"])[5] = x.get("value")
        for x in sleep_list:
            if x.get("calendarDate"):
                r = ensure(x["calendarDate"])
                v = x.get("values") or {}
                deep, light, rem = v.get("deepTime"), v.get("lightTime"), v.get("remTime")
                tot = v.get("totalSleepTime")
                if tot is None and all(z is not None for z in (deep, light, rem)):
                    tot = deep + light + rem
                if tot is not None:
                    r[6] = int(round(tot / 60))
                if deep is not None:
                    r[7] = int(round(deep / 60))
                if light is not None:
                    r[8] = int(round(light / 60))
                if rem is not None:
                    r[9] = int(round(rem / 60))
        for x in bb_list:
            if x.get("calendarDate"):
                r = ensure(x["calendarDate"])
                v = x.get("values") or {}
                r[10] = v.get("lowBodyBattery")
                r[11] = v.get("highBodyBattery")
        for x in stress_list:
            if x.get("calendarDate"):
                ensure(x["calendarDate"])[12] = (x.get("values") or {}).get("overallStressLevel")

        tr_by_d = {}
        for x in tr_list:
            if x.get("calendarDate"):
                tr_by_d.setdefault(x["calendarDate"], []).append(x)
        for d, items in tr_by_d.items():
            items.sort(key=lambda z: z.get("timestampLocal") or "")
            ensure(d)[13] = items[0].get("score")

        payload["daily"] = [daily_map[k] for k in sorted(daily_map.keys())]

        latest_acts = api.get_activities(0, 10) or []
        existing_keys = {(a[0], a[1]): idx for idx, a in enumerate(payload.get("activities", []))}
        new_entries = []
        for a in latest_acts:
            dist_m = a.get("distance") or 0
            dur_s = a.get("duration") or 0
            spd = a.get("averageSpeed") or 0
            pace_s = int(round(1000 / spd)) if spd > 0 else None
            entry = [
                (a.get("startTimeLocal") or "")[:16],
                a.get("activityName") or "",
                (a.get("activityType") or {}).get("typeKey") or "",
                round(dist_m / 1000, 2) if dist_m else 0,
                round(dur_s / 60, 1) if dur_s else 0,
                int(round(a["averageHR"])) if a.get("averageHR") else None,
                int(round(a["maxHR"])) if a.get("maxHR") else None,
                int(round(a["calories"])) if a.get("calories") else None,
                int(round(a["elevationGain"])) if a.get("elevationGain") else 0,
                round(a["activityTrainingLoad"], 1) if a.get("activityTrainingLoad") else None,
                pace_s,
            ]
            k = (entry[0], entry[1])
            if k in existing_keys:
                payload["activities"][existing_keys[k]] = entry
            else:
                new_entries.append(entry)
        if new_entries:
            payload["activities"] = sorted(
                new_entries + payload.get("activities", []),
                key=lambda x: x[0],
                reverse=True,
            )
        if latest_acts:
            payload["recentActivities"] = build_recent_activities(latest_acts, limit=6)

        try:
            strength_events = sync_strength_progression(api, payload, latest_acts)
            if strength_events:
                print(f"[info] Strength auto-progression triggered {len(strength_events)} weight upgrade(s)")
        except Exception as exc:
            print(f"[warn] Strength progression sync failed (kept cached workouts): {type(exc).__name__}: {exc}")

        latest_row = payload["daily"][-1]
        has_today_sleep = (
            latest_row[0] == e_str
            and (latest_row[5] is not None or (latest_row[6] is not None and latest_row[6] > 0))
        )
        # Guard against early-morning pre-wakeup syncs where Garmin has not yet uploaded
        # today's sleep and still reports midnight residual Body Battery (e.g., 15-25).
        pre_wakeup_bb = (
            not has_today_sleep
            and now_tw.hour < 11
            and latest_row[11] is not None
            and latest_row[11] < 45
        )
        t_tr = sorted(tr_by_d.get(e_str, []), key=lambda z: z.get("timestampLocal") or "")
        t_tr_0 = t_tr[0] if t_tr else {}
        ts_raw = api.get_training_status(e_str) or {}
        ts_dev = next(
            iter((ts_raw.get("mostRecentTrainingStatus") or {}).get("latestTrainingStatusData", {}).values()),
            {},
        )
        acwr_dto = ts_dev.get("acuteTrainingLoadDTO") or {}

        payload["today"].update({
            "date": latest_row[0],
            "sleepSynced": bool(has_today_sleep),
            "sleepScore": latest_row[5] or payload["today"].get("sleepScore"),
            "sleepMin": latest_row[6] or payload["today"].get("sleepMin"),
            "deepMin": latest_row[7] or payload["today"].get("deepMin"),
            "remMin": latest_row[9] or payload["today"].get("remMin"),
            "hrv": latest_row[3] or payload["today"].get("hrv"),
            "hrvStatus": latest_row[4] or payload["today"].get("hrvStatus"),
            "rhr": latest_row[2] or payload["today"].get("rhr"),
            "bbLow": (
                payload["today"].get("bbLow")
                if pre_wakeup_bb
                else (latest_row[10] if latest_row[10] is not None else payload["today"].get("bbLow"))
            ),
            "bbHigh": (
                payload["today"].get("bbHigh")
                if pre_wakeup_bb
                else (latest_row[11] if latest_row[11] is not None else payload["today"].get("bbHigh"))
            ),
            "stress": latest_row[12] if latest_row[12] is not None else payload["today"].get("stress"),
            "trScore": t_tr_0.get("score", payload["today"].get("trScore")),
            "trLevel": t_tr_0.get("level", payload["today"].get("trLevel")),
            "recoveryTimeMin": t_tr_0.get("recoveryTime", payload["today"].get("recoveryTimeMin")),
            "acwr": acwr_dto.get("dailyAcuteChronicWorkloadRatio", payload["today"].get("acwr")),
            "acwrStatus": acwr_dto.get("acwrStatus", payload["today"].get("acwrStatus")),
            "acuteLoad": acwr_dto.get("dailyTrainingLoadAcute", payload["today"].get("acuteLoad")),
            "chronicLoad": acwr_dto.get("dailyTrainingLoadChronic", payload["today"].get("chronicLoad")),
        })

        bm = payload.setdefault("benchmarks", {})
        try:
            rp = api.get_race_predictions() or {}
            if isinstance(rp, dict) and (rp.get("time5K") or rp.get("time10K")):
                bm["racePredictions"] = {
                    "date": rp.get("calendarDate") or e_str,
                    "time5K": rp.get("time5K"),
                    "time10K": rp.get("time10K"),
                    "timeHalfMarathon": rp.get("timeHalfMarathon"),
                    "timeMarathon": rp.get("timeMarathon"),
                }
        except Exception as exc:
            print(f"[warn] Garmin get_race_predictions failed: {type(exc).__name__}: {exc}")

        try:
            fa = api.get_fitnessage_data(e_str) or {}
            if isinstance(fa, dict) and fa.get("fitnessAge") is not None:
                comps = fa.get("components") or {}
                fa_rhr = (comps.get("rhr") or {}).get("value")
                bm.setdefault("fitnessAge", {}).update({
                    "current": round(float(fa["fitnessAge"]), 1),
                    "achievable": round(float(fa["achievableFitnessAge"]), 1) if fa.get("achievableFitnessAge") is not None else None,
                    "rhr": fa_rhr if fa_rhr is not None else payload["today"].get("rhr"),
                })
        except Exception as exc:
            print(f"[warn] Garmin get_fitnessage_data failed: {type(exc).__name__}: {exc}")

        try:
            run_events = sync_running_progression(api, payload, e_str)
            if run_events:
                print(f"[info] Running auto-progression updated {len(run_events)} Garmin workout(s)")
        except Exception as exc:
            print(f"[warn] Running progression sync failed (kept cached paces): {type(exc).__name__}: {exc}")

    return True, garmin_weight_uploaded


def fetch_quote(symbol: str, fallback: dict | None = None):
    """Fetch recent daily closes via yfinance (handles crumb/cookies) with graceful fallback."""
    try:
        hist = yf.Ticker(symbol).history(period="15d", interval="1d", auto_adjust=False)
        if hist is not None and not hist.empty and "Close" in hist:
            pts = []
            for idx, row in hist.iterrows():
                c = row["Close"]
                if c == c:  # not NaN
                    d = idx.strftime("%Y-%m-%d")
                    pts.append([d, round(float(c), 2)])
            if pts:
                last_d, last_c = pts[-1]
                prev_c = pts[-2][1] if len(pts) >= 2 else last_c
                chg = round(last_c - prev_c, 2)
                pct = round((chg / prev_c) * 100, 2) if prev_c else 0.0
                streak = 0
                if len(pts) >= 2:
                    direction = 1 if pts[-1][1] >= pts[-2][1] else -1
                    for i in range(len(pts) - 1, 0, -1):
                        diff = pts[i][1] - pts[i - 1][1]
                        if (direction > 0 and diff > 0) or (direction < 0 and diff < 0):
                            streak += direction
                        else:
                            break
                return {
                    "symbol": symbol,
                    "date": last_d,
                    "price": last_c,
                    "prevClose": prev_c,
                    "change": chg,
                    "changePct": pct,
                    "streak": streak,
                    "series": pts[-7:],
                }
    except Exception as exc:
        print(f"[warn] quote {symbol} via yfinance failed: {exc}")
    return fallback


def parse_twse_num(s: str) -> float:
    return float(s.replace(",", "").strip())


def fetch_twse_institutional(today: dt.date, fallback: dict | None = None):
    for delta in range(6):
        d = today - dt.timedelta(days=delta)
        ymd = d.strftime("%Y%m%d")
        try:
            r = requests.get(
                f"https://www.twse.com.tw/rwd/zh/fund/BFI82U?dayDate={ymd}&type=day&response=json",
                headers=HEADERS,
                timeout=12,
            )
            j = r.json()
            if j.get("stat") == "OK" and j.get("data"):
                parsed = {}
                for row in j["data"]:
                    name = row[0]
                    net_yi = round(parse_twse_num(row[3]) / 1e8, 2)
                    if "自營商(自行" in name:
                        parsed["dealerSelf"] = net_yi
                    elif "自營商(避險" in name:
                        parsed["dealerHedge"] = net_yi
                    elif "投信" in name:
                        parsed["trust"] = net_yi
                    elif "外資及陸資" in name:
                        parsed["foreign"] = net_yi
                    elif "合計" in name:
                        parsed["total"] = net_yi
                parsed["dealerTotal"] = round(
                    parsed.get("dealerSelf", 0.0) + parsed.get("dealerHedge", 0.0), 2
                )
                return {
                    "date": d.isoformat(),
                    "isToday": d == today,
                    "title": j.get("title", ""),
                    **parsed,
                }
        except Exception:
            continue
    return fallback


def fetch_twse_volume(today: dt.date):
    try:
        r = requests.get(
            f"https://www.twse.com.tw/rwd/zh/afterTrading/FMTQIK?date={today.strftime('%Y%m%d')}&response=json",
            headers=HEADERS,
            timeout=12,
        )
        j = r.json()
        data = j.get("data") or []
        if data:
            last = data[-1]
            return {
                "dateRoc": last[0],
                "turnoverYi": round(parse_twse_num(last[2]) / 1e8, 1),
                "close": parse_twse_num(last[4]),
                "change": parse_twse_num(last[5]),
            }
    except Exception:
        pass
    return None


def build_twse_outlook(twii: dict | None, sox: dict | None, inst: dict | None):
    score = 0
    reasons = []
    if twii:
        closes = [p[1] for p in twii.get("series", [])]
        if closes:
            ma5 = sum(closes[-5:]) / min(5, len(closes))
            if twii["price"] < ma5:
                score -= 1
                reasons.append(f"指數位於 5 日線（{ma5:,.0f}）下方，短線均線仍偏弱")
            else:
                score += 1
                reasons.append(f"指數站上 5 日線（{ma5:,.0f}），短線架構轉穩")
        if twii["changePct"] <= -1.5:
            score -= 1
            reasons.append(f"今日重挫 {twii['changePct']}%，短線賣壓尚未完全宣洩，留意 36,000 與前低 35,442 支撐")
        elif twii["changePct"] >= 1.2:
            score += 1
            reasons.append(f"今日強漲 +{twii['changePct']}%，多方動能轉強")

    if sox:
        if sox["changePct"] <= -1.5:
            score -= 1
            reasons.append(f"美股費半下跌 {sox['changePct']}%，壓抑半導體與 AI 權值股氣氛")
        elif sox["changePct"] >= 1.5:
            score += 1
            reasons.append(f"美股費半大漲 +{sox['changePct']}%，有利隔日電子權值開高")

    if inst and inst.get("isToday"):
        f = inst.get("foreign", 0)
        d = inst.get("dealerTotal", 0)
        tr = inst.get("trust", 0)
        tot = inst.get("total", 0)
        if tot >= 100 and f >= 50:
            score += 1
            reasons.append(f"三大法人合計買超 {tot:+.1f} 億（外資 {f:+.1f} 億、自營 {d:+.1f} 億），籌碼偏多")
        elif tot <= -150:
            score -= 1
            reasons.append(f"三大法人合計賣超 {tot:+.1f} 億（外資 {f:+.1f} 億、投信 {tr:+.1f} 億、自營 {d:+.1f} 億），籌碼面偏空")
        else:
            reasons.append(f"當日外資 {f:+.1f} 億、自營 {d:+.1f} 億、投信 {tr:+.1f} 億（合計 {tot:+.1f} 億）")
    elif inst:
        reasons.append(f"今日三大法人數據將於 15:00 後更新（前期外資 {inst.get('foreign', 0):+.1f} 億、自營 {inst.get('dealerTotal', 0):+.1f} 億）")

    if score <= -2:
        bias, tone, summary = "偏空震盪（跌深留意反彈）", "bear", "短線空方與賣壓占優，觀察 36,000 及前低 35,442 支撐與美股科技股止跌訊號；急跌不追殺、反彈看量能。"
    elif score == -1:
        bias, tone, summary = "區間偏弱・整理為主", "neutral", "上檔均線反壓仍在，預期以區間震盪整理為主，等待法人籌碼與美股表態。"
    elif score >= 2:
        bias, tone, summary = "偏多看待・延續反彈", "bull", "美股與法人籌碼共振偏多，短線有望挑戰上檔均線反壓。"
    else:
        bias, tone, summary = "中性震盪・方向待定", "neutral", "多空力道拉鋸，留意權值股與外資籌碼是否轉為連續買超。"

    price = twii["price"] if twii else 36102
    support = int(round((price - 650) / 100) * 100)
    resist = int(round((price + 900) / 100) * 100)
    return {
        "bias": bias,
        "tone": tone,
        "summary": summary,
        "support": f"{support:,}",
        "resistance": f"{resist:,}",
        "reasons": reasons,
    }


def fetch_news_rss(url: str, default_tag: str, limit: int = 4):
    items = []
    try:
        r = requests.get(url, headers=HEADERS, timeout=12)
        root = ET.fromstring(r.text)
        for item in root.findall(".//item")[:limit]:
            title = item.findtext("title") or ""
            link = item.findtext("link") or ""
            pub = item.findtext("pubDate") or ""
            src = item.findtext("source") or ""
            if src and title.endswith(f" - {src}"):
                title = title[: -(len(src) + 3)]
            items.append({
                "title": title,
                "summary": "",
                "source": src or "News",
                "time": pub[:16],
                "url": link,
                "tag": default_tag,
            })
    except Exception as exc:
        print(f"[warn] RSS {default_tag} failed: {exc}")
    return items


def sync_market(now_tw: dt.datetime, existing_market: dict | None):
    today = now_tw.date()
    prev_twse = (existing_market or {}).get("twse") or {}
    prev_stocks = (existing_market or {}).get("stocks") or {}

    twii = fetch_quote("^TWII", prev_twse if prev_twse.get("price") else None)
    sox = fetch_quote("^SOX", prev_twse.get("sox"))
    ixic = fetch_quote("^IXIC", prev_twse.get("ixic"))
    spcx = fetch_quote("SPCX", prev_stocks.get("SPCX"))
    nvda = fetch_quote("NVDA", prev_stocks.get("NVDA"))
    inst = fetch_twse_institutional(today, prev_twse.get("institutional"))
    vol = fetch_twse_volume(today)

    turnover_yi = (
        vol["turnoverYi"]
        if (vol and twii and abs(vol["close"] - twii["price"]) < 5)
        else prev_twse.get("turnoverYi")
    )
    outlook = build_twse_outlook(twii, sox, inst)

    same_day_spacex = (
        existing_market
        and existing_market.get("date") == today.isoformat()
        and existing_market.get("spacexNewsCurated")
    )
    spacex_news = (
        existing_market["spacexNews"]
        if same_day_spacex
        else (
            fetch_news_rss(
                "https://news.google.com/rss/search?q=SpaceX+when:1d&hl=en-US&gl=US&ceid=US:en",
                "SpaceX",
                limit=4,
            )
            or (existing_market or {}).get("spacexNews", [])
        )
    )

    same_day_twse = (
        existing_market
        and existing_market.get("date") == today.isoformat()
        and existing_market.get("twseNewsCurated")
    )
    twse_news = (
        existing_market["twseNews"]
        if same_day_twse
        else (
            fetch_news_rss(
                "https://news.google.com/rss/search?q=%E5%8F%B0%E8%82%A1+%E5%A4%A7%E7%9B%A4+when:1d&hl=zh-TW&gl=TW&ceid=TW:zh-Hant",
                "台股大盤",
                limit=4,
            )
            or (existing_market or {}).get("twseNews", [])
        )
    )
    twse_brief = existing_market.get("twseBrief") if same_day_twse else None
    try:
        upcoming_events = build_upcoming_events(today, include_live_earnings=True)
    except Exception as exc:
        print(f"[warn] Upcoming events build failed (kept cached): {type(exc).__name__}: {exc}")
        upcoming_events = (existing_market or {}).get("upcomingEvents", [])

    return {
        "date": today.isoformat(),
        "updatedAt": now_tw.strftime("%Y-%m-%d %H:%M (UTC+8)"),
        "twse": {
            **(twii or {}),
            "turnoverYi": turnover_yi,
            "otc": prev_twse.get("otc"),
            "sox": sox,
            "ixic": ixic,
            "institutional": inst,
            "outlook": outlook,
        },
        "stocks": {
            "SPCX": spcx,
            "NVDA": nvda,
        },
        "upcomingEvents": upcoming_events,
        "twseNewsCurated": bool(same_day_twse),
        "twseBrief": twse_brief,
        "twseNews": twse_news,
        "spacexNewsCurated": bool(same_day_spacex),
        "spacexNews": spacex_news,
    }


def parse_weight_input(
    raw_weight: str | None,
    raw_date: str | None,
    passcode: str,
    now_tw: dt.datetime,
) -> tuple[str, float] | None:
    raw = (raw_weight or "").strip()
    if not raw:
        return None
    date_str = (raw_date or "").strip()
    if raw.startswith("enc:"):
        blob = json.loads(base64.b64decode(raw[4:]).decode("utf-8"))
        dec = decrypt_payload(blob, passcode)
        w_val = float(dec["w"])
        date_str = str(dec.get("d") or date_str or "").strip()
    else:
        w_val = float(raw)

    if not (20.0 <= w_val <= 300.0):
        raise SystemExit("ERROR: weight_kg must be between 20 and 300 kg.")

    if date_str:
        try:
            dt.date.fromisoformat(date_str[:10])
            date_str = date_str[:10]
        except ValueError as exc:
            raise SystemExit(f"ERROR: invalid weight_date format: {date_str}") from exc
    else:
        date_str = now_tw.date().isoformat()

    return date_str, round(w_val, 2)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--seed", help="Optional plaintext seed JSON for initial encrypted build")
    parser.add_argument("--skip-garmin", action="store_true")
    parser.add_argument("--skip-market", action="store_true")
    parser.add_argument("--weight", help="Weight in kg (or enc:... ciphertext)")
    parser.add_argument("--weight-date", help="Weight date YYYY-MM-DD (default today in Asia/Taipei)")
    args = parser.parse_args()

    passcode = os.environ.get("DASHBOARD_PASSCODE")
    if not passcode:
        raise SystemExit("ERROR: DASHBOARD_PASSCODE env var is required.")

    now_tw = dt.datetime.now(TZ)

    if args.seed and Path(args.seed).exists():
        payload = json.loads(Path(args.seed).read_text(encoding="utf-8"))
    elif ENC_FILE.exists():
        payload = decrypt_payload(json.loads(ENC_FILE.read_text(encoding="utf-8")), passcode)
    else:
        raise SystemExit("ERROR: Neither --seed nor docs/data.enc.json exists.")

    raw_weight = args.weight if args.weight is not None else os.environ.get("INPUT_WEIGHT_KG")
    raw_date = args.weight_date if args.weight_date is not None else os.environ.get("INPUT_WEIGHT_DATE")
    weight_entry = parse_weight_input(raw_weight, raw_date, passcode, now_tw)
    if weight_entry is not None:
        upsert_weight(payload, weight_entry[0], weight_entry[1])

    skip_market_env = (os.environ.get("SKIP_MARKET") or "").strip().lower() in ("1", "true", "yes")
    skip_market = args.skip_market or skip_market_env
    today_obj = payload.get("today") or {}
    today_sleep_missing = (
        today_obj.get("date") != now_tw.date().isoformat()
        or today_obj.get("sleepSynced") is False
    )
    weight_only = bool(weight_entry is not None and skip_market and not today_sleep_missing)

    garmin_ok = False
    garmin_weight_ok: bool | None = None
    if not args.skip_garmin:
        try:
            garmin_ok, garmin_weight_ok = sync_garmin(
                payload,
                now_tw,
                weight_entry=weight_entry,
                weight_only=weight_only,
            )
        except Exception as exc:
            if weight_entry is not None:
                garmin_weight_ok = False
            print(f"[warn] Garmin sync failed (kept cached history): {type(exc).__name__}: {exc}")

    market_ok = False
    if not skip_market:
        try:
            payload["market"] = sync_market(now_tw, payload.get("market"))
            market_ok = True
        except Exception as exc:
            print(f"[warn] Market sync failed (kept cached market): {type(exc).__name__}: {exc}")

    payload["generatedAt"] = now_tw.strftime("%Y-%m-%d %H:%M (UTC+8)")

    ENC_FILE.parent.mkdir(parents=True, exist_ok=True)
    enc_blob = encrypt_payload(payload, passcode)
    ENC_FILE.write_text(json.dumps(enc_blob, separators=(",", ":")), encoding="utf-8")

    today_obj = payload.get("today") or {}
    market_obj = payload.get("market") or {}
    tw_obj = market_obj.get("twse") or {}
    inst_obj = tw_obj.get("institutional") or {}

    # Non-sensitive public sync metadata only (never expose weight value)
    meta = {
        "updatedAt": payload["generatedAt"],
        "date": now_tw.date().isoformat(),
        "garminOk": garmin_ok,
        "marketOk": market_ok,
        "dataDates": {
            "garminToday": today_obj.get("date"),
            "sleepSynced": bool(today_obj.get("sleepSynced")),
            "marketUpdatedAt": market_obj.get("updatedAt"),
            "twiiDate": tw_obj.get("date"),
            "institutionalDate": inst_obj.get("date"),
        },
    }
    if weight_entry is not None:
        meta["weightUpdatedDate"] = weight_entry[0]
        meta["garminWeightOk"] = bool(garmin_weight_ok)

    META_FILE.write_text(
        json.dumps(meta, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    tw = (payload.get("market") or {}).get("twse") or {}
    inst = tw.get("institutional") or {}
    sp = ((payload.get("market") or {}).get("stocks") or {}).get("SPCX") or {}
    nv = ((payload.get("market") or {}).get("stocks") or {}).get("NVDA") or {}
    w_tag = (
        f" | Weight=SAVED(Garmin={'OK' if garmin_weight_ok else 'PENDING'})"
        if weight_entry is not None
        else ""
    )
    print(
        f"Encrypted sync complete ({payload['generatedAt']}) | Garmin={'OK' if garmin_ok else 'CACHED'}{w_tag} | "
        f"TWII={tw.get('price')} | Inst({inst.get('date')}): F={inst.get('foreign')} D={inst.get('dealerTotal')} T={inst.get('trust')} | "
        f"SPCX=${sp.get('price')} | NVDA=${nv.get('price')}"
    )


if __name__ == "__main__":
    main()
