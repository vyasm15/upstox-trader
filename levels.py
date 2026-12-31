"""Turns the two scanners' 'Watching' lists into live price levels to watch.

Fibo (15 min, hourly): setups that are BOUNCING (L2 confirmed). Trigger = the fibo.py touch level:
    short price - TOUCH_ZONE x (Top - L2). Action: SELL (short).
Pitchfan (hourly, daily, weekly): setups still WAITING. Trigger = L50 for the candle that is forming now,
    with pitchfan.py's touch tolerance. HIGH if no earlier candle touched L75, else LOW if the pullback
    hugged the diagonal (as in pitchfan.py). Action: BUY. Dropped live if price goes below C.
"""
import datetime as dt
import json
import math
import os

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
H1_SLOTS = [(9, 15), (10, 15), (11, 15), (12, 15), (13, 15), (14, 15), (15, 15)]


def _load(path):
    try:
        with open(path) as f:
            return json.load(f)
    except Exception:
        return None


def _weekdays_between(d0, d1):
    """Trading days after d0 up to and including d1 (weekends skipped; holidays not known)."""
    n, d = 0, d0
    while d < d1:
        d += dt.timedelta(days=1)
        if d.weekday() < 5:
            n += 1
    return n


def _slot_index(t):
    hm = (t.hour, t.minute)
    idx = 0
    for k, s in enumerate(H1_SLOTS):
        if hm >= s:
            idx = k
    return idx


def candles_ahead(tf, last_candle, now):
    """How many candles the forming candle is after the last finished one."""
    last = dt.datetime.strptime(last_candle[:16], "%Y-%m-%d %H:%M").replace(tzinfo=IST)
    if tf == "1H":
        days = _weekdays_between(last.date(), now.date())
        return days * len(H1_SLOTS) + _slot_index(now) - _slot_index(last)
    if tf == "D":
        return max(1, _weekdays_between(last.date(), now.date()))
    # weekly: candles start on Monday
    wk = lambda d: d - dt.timedelta(days=d.weekday())
    return max(1, (wk(now.date()) - wk(last.date())).days // 7)


def fibo_levels(repo, touch_zone):
    out = []
    for tf in ("15m", "1H"):
        d = _load(os.path.join(repo, "data", f"tf_{tf}.json"))
        if not d:
            continue
        for w in d.get("watching", []):
            if w.get("status") != "BOUNCING" or w.get("short") is None:
                continue
            top, l2 = w["top"][1], w["l2"][1]
            out.append({
                "pattern": "fibo", "tf": tf, "symbol": w["symbol"], "side": "SELL", "grade": "SHORT",
                "level": w["short"] - touch_zone * (top - l2), "short": w["short"], "cancel_above": top,
                "key": f"fibo|{tf}|{w['symbol']}|{w['top'][0]}|{w['l2'][0]}",
                "note": f"Top {top} · L2 {l2} · short {w['short']}"})
    return out


def pitchfan_levels(repo, touch_tol, hug_need_known=True, now=None):
    now = now or dt.datetime.now(IST)
    out = []
    for tf in ("1H", "D", "W"):
        d = _load(os.path.join(repo, "data", f"tf_{tf}.json"))
        if not d:
            continue
        for w in d.get("watching", []):
            if "l50_logslope" not in w or not w.get("last_candle"):
                continue                       # scanner output from before the live-trading update
            grade = "HIGH" if w.get("high_possible") else ("LOW" if w.get("hug_ok") else None)
            if not grade:
                continue
            k = candles_ahead(tf, w["last_candle"], now)
            l50 = w["l50_now"] * math.exp(w["l50_logslope"] * k)
            out.append({
                "pattern": "pitchfan", "tf": tf, "symbol": w["symbol"], "side": "BUY", "grade": grade,
                "level": l50 * (1 - touch_tol), "l50": l50, "cancel_below": w["c"][1],
                "key": f"pitchfan|{tf}|{w['symbol']}|{w['c'][0]}",
                "note": f"A {w['a'][1]} · B {w['b'][1]} · C {w['c'][1]} · L50 {l50:.2f}"})
    return out
