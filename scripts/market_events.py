#!/usr/bin/env python3
"""
Upcoming Major Market Catalysts ("未來兩週關鍵風向球時間表") builder.

Combines:
1. Verified official 2026-2027 macro/central-bank/SpaceX calendar events (FOMC, CBC, ECB, BoE, BoJ, PCE, CPI, Starship)
2. Perpetual deterministic calendar rules (Taiwan futures expiry, US Quadruple Witching, US Nonfarm Payrolls, TSMC monthly revenue)
3. Dynamic live earnings lookup via yfinance for core AI/semiconductor/SpaceX bellwethers (MU, NVDA, TSM, SPCX, AVGO, ASML, MSFT, AAPL)

Automatically filters to upcoming events in [today, today + 14d] (expanding up to 28d if fewer than 4 events exist),
so past events drop off automatically and the PWA always displays a crisp, clutter-free upcoming catalyst timeline.
"""
from __future__ import annotations

import calendar
import datetime as dt
from typing import Any

import yfinance as yf

WDAY_ZH = ["一", "二", "三", "四", "五", "六", "日"]

# Verified official macro, central bank & SpaceX milestone schedule (YYYY-MM-DD in Taiwan or ET primary date)
VERIFIED_EVENTS: list[dict[str, Any]] = [
    {
        "date": "2026-12-17",
        "dateLabel": "12/17（四）",
        "subDate": "台灣下午／歐英晚間",
        "tag": "央行利率",
        "impact": "high",
        "title": "台灣央行、歐洲央行（ECB）、英國央行（BoE）利率決議",
        "focus": "觀察聯準會鷹派立場後，各國央行是否同步轉鷹或調整寬鬆步伐，直接牽動台幣匯率與外資對台股信心。",
    },
    {
        "date": "2026-12-17",
        "dateLabel": "12/17（四）盤後",
        "subDate": "台灣 12/18 清晨 05:30",
        "tag": "AI 財報",
        "impact": "high",
        "title": "美光（Micron, MU）Q1 財報（同日埃森哲 ACN）",
        "focus": "AI 記憶體 HBM 需求與資本支出展望是 NVDA 與台股 AI 供應鏈最直接的短線風向球，留意財測指引是否優於預期。",
    },
    {
        "date": "2026-12-18",
        "dateLabel": "12/18（五）",
        "subDate": "台灣午間日銀／美股盤中",
        "tag": "央行＋結算",
        "impact": "high",
        "title": "日本央行（BoJ）利率決議 ＋ 美股四巫日結算",
        "focus": "日銀升息步調與指引牽動日圓套利交易平倉賣壓，疊加美股年度四巫日結算，留意盤中劇烈震盪與結算後利空出盡訊號。",
    },
    {
        "date": "2026-12-20",
        "dateLabel": "12/20（日）",
        "subDate": "台灣 12/21 清晨 05:00（備援 12/21–22）",
        "tag": "SpaceX",
        "impact": "high",
        "title": "SpaceX Starship Flight 16 發射窗口",
        "focus": "首度挑戰超重型推進器＋星艦上級雙級塔台夾臂回收，並部署 24 顆 Starlink V3 衛星，是 SPCX 關鍵催化劑。",
    },
    {
        "date": "2026-12-23",
        "dateLabel": "12/23（三）",
        "subDate": "美東 08:30／台灣 21:30",
        "tag": "通膨數據",
        "impact": "high",
        "title": "美國 11 月核心 PCE 物價指數",
        "focus": "聯準會最重視的通膨指標；若數據低於預期，有助緩和鷹派降息焦慮、支撐科技股與台股年底作帳行情。",
    },
    {
        "date": "2027-01-13",
        "dateLabel": "01/13（三）",
        "subDate": "美東 08:30／台灣 21:30",
        "tag": "通膨數據",
        "impact": "high",
        "title": "美國 12 月 CPI 消費者物價指數",
        "focus": "開年首份重量級通膨數據，直接定調月底 FOMC 會議前美債殖利率與成長股評價空間。",
    },
    {
        "date": "2027-01-27",
        "dateLabel": "01/27（三）",
        "subDate": "美東 14:00／台灣 01/28 清晨 03:00",
        "tag": "聯準會",
        "impact": "high",
        "title": "美國聯準會（FOMC）利率決議與鮑爾記者會",
        "focus": "2027 年首次 FOMC，聚焦政策聲明對通膨黏著度與全年降息次數的態度，左右美元與全球科技股走勢。",
    },
    {
        "date": "2027-01-28",
        "dateLabel": "01/28（四）",
        "subDate": "美東 08:30／台灣 21:30",
        "tag": "通膨數據",
        "impact": "medium",
        "title": "美國 12 月核心 PCE 物價指數",
        "focus": "驗證聯準會利率會議隔日的通膨趨勢，觀察核心服務通膨是否持續降溫。",
    },
    {
        "date": "2027-02-25",
        "dateLabel": "02/25（四）",
        "subDate": "美東 08:30／台灣 21:30",
        "tag": "通膨數據",
        "impact": "medium",
        "title": "美國 1 月核心 PCE 物價指數",
        "focus": "年初企業調價效應是否推升通膨的關鍵檢驗，牽動 Q1 降息預期。",
    },
]

# Key bellwether stocks for automatic yfinance earnings lookup
EARNINGS_WATCHLIST: list[dict[str, str]] = [
    {"symbol": "NVDA", "name": "輝達（NVIDIA, NVDA）財報", "tag": "AI 核心", "focus": "AI 伺服器 GPU 需求、Blackwell/Rubin 產能與毛利率展望，直接牽動你的 NVDA 網格與台股 AI 權值股。"},
    {"symbol": "SPCX", "name": "SpaceX（SPCX）財報", "tag": "SpaceX", "focus": "追蹤 Starlink 訂閱成長、xAI 算力營收與 Starship 資本支出，是 SPCX 波段網格核心催化劑。"},
    {"symbol": "TSM", "name": "台積電（TSM / 2330）法說會", "tag": "台股權值", "focus": "先進製程（2nm/CoWoS）產能、資本支出與全年美元營收財測，決定台股大盤中期方向。"},
    {"symbol": "MU", "name": "美光（Micron, MU）財報", "tag": "AI 財報", "focus": "HBM 高頻寬記憶體供需與報價指引，直接連動 AI 伺服器與台股記憶體族群。"},
    {"symbol": "AVGO", "name": "博通（Broadcom, AVGO）財報", "tag": "AI 財報", "focus": "客製化 AI 晶片（ASIC）與網通需求強弱，牽動費半與台股 AI 供應鏈氣氛。"},
    {"symbol": "ASML", "name": "艾司摩爾（ASML）財報", "tag": "半導體", "focus": "EUV 設備接單金額與晶圓廠資本支出風向，反映全球半導體擴產周期。"},
]


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> dt.date:
    """Return the n-th occurrence (1-indexed) of weekday (0=Mon..6=Sun) in year/month."""
    first_wd, _ = calendar.monthrange(year, month)
    offset = (weekday - first_wd) % 7
    day = 1 + offset + (n - 1) * 7
    return dt.date(year, month, day)


def _fmt_date_label(d: dt.date) -> str:
    return f"{d.month:02d}/{d.day:02d}（{WDAY_ZH[d.weekday()]}）"


def _perpetual_events(today: dt.date, horizon_days: int = 35) -> list[dict[str, Any]]:
    end = today + dt.timedelta(days=horizon_days)
    months = set()
    cur = dt.date(today.year, today.month, 1)
    while cur <= end:
        months.add((cur.year, cur.month))
        cur = dt.date(cur.year + (1 if cur.month == 12 else 0), 1 if cur.month == 12 else cur.month + 1, 1)

    events: list[dict[str, Any]] = []
    for y, m in sorted(months):
        # 1. 台指期月結算 (3rd Wednesday)
        tx_exp = _nth_weekday(y, m, 2, 3)
        if today <= tx_exp <= end:
            events.append({
                "date": tx_exp.isoformat(),
                "dateLabel": _fmt_date_label(tx_exp),
                "subDate": "台灣 13:30 結算",
                "tag": "結算日",
                "impact": "medium",
                "title": f"台指期 {m} 月合約結算",
                "focus": "外資期貨未平倉與現貨拉抬／壓低結算攤牌日，留意尾盤波動及結算後新倉籌碼方向。",
            })

        # 2. 美股四巫日 (3rd Friday of Mar/Jun/Sep/Dec)
        if m in (3, 6, 9, 12):
            qw = _nth_weekday(y, m, 4, 3)
            if today <= qw <= end:
                events.append({
                    "date": qw.isoformat(),
                    "dateLabel": _fmt_date_label(qw),
                    "subDate": "美股收盤結算",
                    "tag": "結算日",
                    "impact": "high",
                    "title": "美股四巫日（期貨與選擇權同步結算）",
                    "focus": "季末衍生品大額換倉易放大短線量能與震盪，觀察結算前後權值股是否出現籌碼洗淨。",
                })

        # 3. 美國非農就業報告 (1st Friday, shifts to 2nd Friday if 1st Friday is Jan 1)
        nfp = _nth_weekday(y, m, 4, 1)
        if m == 1 and nfp.day == 1:
            nfp = _nth_weekday(y, m, 4, 2)
        if today <= nfp <= end:
            prev_m = 12 if m == 1 else m - 1
            events.append({
                "date": nfp.isoformat(),
                "dateLabel": _fmt_date_label(nfp),
                "subDate": "美東 08:30／台灣 21:30",
                "tag": "就業數據",
                "impact": "high",
                "title": f"美國 {prev_m} 月非農就業報告（NFP）",
                "focus": "非農新增人數、失業率與時薪年增率牽動美債殖利率與聯準會利率定價，常引發美股開盤大波動。",
            })

        # 4. 台積電月營收公布 (10th, or next business day if weekend)
        rev_d = dt.date(y, m, 10)
        if rev_d.weekday() == 5:
            rev_d = dt.date(y, m, 9)
        elif rev_d.weekday() == 6:
            rev_d = dt.date(y, m, 11)
        if today <= rev_d <= end:
            prev_m = 12 if m == 1 else m - 1
            events.append({
                "date": rev_d.isoformat(),
                "dateLabel": _fmt_date_label(rev_d),
                "subDate": "台灣盤後 13:30 後",
                "tag": "台股權值",
                "impact": "medium",
                "title": f"台積電（2330）公布 {prev_m} 月營收",
                "focus": "檢視 AI 先進製程出貨動能與單季財測達標進度，牽動隔日台股大盤與半導體族群走勢。",
            })

    return events


def _fetch_upcoming_earnings(today: dt.date, horizon_days: int = 28) -> list[dict[str, Any]]:
    end = today + dt.timedelta(days=horizon_days)
    out: list[dict[str, Any]] = []
    for item in EARNINGS_WATCHLIST:
        sym = item["symbol"]
        try:
            cal = yf.Ticker(sym).calendar
            if not isinstance(cal, dict):
                continue
            ed = cal.get("Earnings Date")
            if isinstance(ed, list) and ed:
                ed = ed[0]
            if isinstance(ed, dt.datetime):
                d = ed.date()
            elif isinstance(ed, dt.date):
                d = ed
            else:
                continue
            if today <= d <= end:
                out.append({
                    "date": d.isoformat(),
                    "dateLabel": f"{_fmt_date_label(d)} 財報",
                    "subDate": "美股財報日（以公司公告為準）",
                    "tag": item["tag"],
                    "impact": "high",
                    "title": item["name"],
                    "focus": item["focus"],
                    "symbol": sym,
                })
        except Exception:
            continue
    return out


def build_upcoming_events(today: dt.date, include_live_earnings: bool = True) -> list[dict[str, Any]]:
    """
    Build a deduplicated, chronologically sorted list of upcoming major market catalysts
    for the next 14 days (expanding up to 28 days if fewer than 4 events fall within 14 days).
    """
    candidates: list[dict[str, Any]] = []

    # 1. Verified curated macro/SpaceX events take highest priority
    for ev in VERIFIED_EVENTS:
        try:
            d = dt.date.fromisoformat(ev["date"])
        except ValueError:
            continue
        if d >= today:
            candidates.append(dict(ev))

    # 2. Perpetual recurring market dates (deduplicate against curated events on same date+topic)
    for ev in _perpetual_events(today, horizon_days=35):
        same_day_titles = [c["title"] for c in candidates if c["date"] == ev["date"]]
        if any("四巫日" in t for t in same_day_titles) and "四巫日" in ev["title"]:
            continue
        if any("非農" in t for t in same_day_titles) and "非農" in ev["title"]:
            continue
        candidates.append(ev)

    # 3. Live earnings from yfinance (deduplicate against curated earnings for same symbol/date)
    if include_live_earnings:
        for ev in _fetch_upcoming_earnings(today, horizon_days=28):
            sym = ev.get("symbol", "")
            already = any(
                (sym and sym in c["title"] and abs((dt.date.fromisoformat(c["date"]) - dt.date.fromisoformat(ev["date"])).days) <= 5)
                for c in candidates
            )
            if not already:
                candidates.append({k: v for k, v in ev.items() if k != "symbol"})

    candidates.sort(key=lambda x: (x["date"], 0 if x.get("impact") == "high" else 1, x["title"]))

    # Prefer next 14 days; if fewer than 4 events, extend smoothly to 28 days
    win14 = [e for e in candidates if (dt.date.fromisoformat(e["date"]) - today).days <= 14]
    if len(win14) >= 4:
        selected = win14[:8]
    else:
        selected = [e for e in candidates if (dt.date.fromisoformat(e["date"]) - today).days <= 28][:6]

    return selected
