"""
Live trader for the Pitchfan and Fibo scanners (runs on your VPS with a static IP).

Every market day:
  08:45  asks Upstox for today's login; you approve it in the Upstox app / WhatsApp.
  09:15  watches live prices about once a second for every setup on the scanners' Watching lists.
         When price touches a level:  Telegram alert, and (if LIVE=true) an intraday MARKET order,
         then a LIMIT target order at +/- TARGET_PCT % of the fill price.
  15:00  no new trades after this time (alerts continue until 15:30).
Limits: MAX_TRADES per day, one trade per stock per day, about TRADE_VALUE rupees per trade.
Stop losses are NOT placed (you manage them yourself).

Settings come from the .env file next to this script (see README).
"""
import csv
import datetime as dt
import json
import os
import subprocess
import sys
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, HTTPServer

import requests

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import levels as LV
from upstox_api import Upstox, UpstoxError, load_instruments, request_daily_token

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))


# ---------------------------------------------------------------- settings
def load_env(path):
    env = {}
    if os.path.exists(path):
        for line in open(path):
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip().strip('"').strip("'")
    return env


E = load_env(os.path.join(HERE, ".env"))
cfg = lambda k, d=None: os.environ.get(k, E.get(k, d))
API_KEY, API_SECRET = cfg("UPSTOX_API_KEY", ""), cfg("UPSTOX_API_SECRET", "")
TG_TOKEN, TG_CHAT = cfg("TELEGRAM_TOKEN", ""), cfg("TELEGRAM_CHAT_ID", "")
LIVE = cfg("LIVE", "false").lower() == "true"
TRADE_VALUE = float(cfg("TRADE_VALUE", "100000"))
TARGET_PCT = float(cfg("TARGET_PCT", "0.5"))
MAX_TRADES = int(cfg("MAX_TRADES", "10"))
NO_NEW_AFTER = tuple(int(x) for x in cfg("NO_NEW_TRADES_AFTER", "15:00").split(":"))
TRADE_FIBO_TF = set(cfg("TRADE_FIBO", "15m,1H").split(","))
TRADE_PITCH = set(cfg("TRADE_PITCHFAN", "HIGH,LOW").split(","))
PITCH_REPO = cfg("PITCHFAN_DIR", "/opt/pitchfan")
FIBO_REPO = cfg("FIBO_DIR", "/opt/fibo-scanner")
WEBHOOK_PORT = int(cfg("WEBHOOK_PORT", "8787"))
POLL_SECONDS = float(cfg("POLL_SECONDS", "1.2"))      # Upstox allows 2,000 price calls per 30 minutes
STATE_DIR = os.path.join(HERE, "state")
os.makedirs(STATE_DIR, exist_ok=True)
TOKEN_FILE = os.path.join(STATE_DIR, "token.json")
TRADES_CSV = os.path.join(STATE_DIR, "trades.csv")
DAY_FILE = os.path.join(STATE_DIR, "today.json")


def now():
    return dt.datetime.now(IST)


def log(*a):
    print(f"[{now():%Y-%m-%d %H:%M:%S}]", *a, flush=True)


def tg(text):
    if not (TG_TOKEN and TG_CHAT):
        return
    try:
        r = requests.post(f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage",
                          data={"chat_id": TG_CHAT, "text": text, "parse_mode": "HTML"}, timeout=15)
        j = r.json()
        if not j.get("ok"):
            log("telegram refused the message:", j.get("description"), "- check TELEGRAM_TOKEN / TELEGRAM_CHAT_ID")
    except Exception as e:
        log("telegram failed", e)


# ---------------------------------------------------------------- token (daily login)
def save_token(tok, expires):
    with open(TOKEN_FILE, "w") as f:
        json.dump({"access_token": tok, "expires_at": expires, "saved": now().isoformat()}, f)
    os.chmod(TOKEN_FILE, 0o600)


def read_token():
    try:
        t = json.load(open(TOKEN_FILE))
    except Exception:
        return None
    saved = dt.datetime.fromisoformat(t["saved"])
    # Upstox tokens end at 03:30 IST the next morning
    cutoff = now().replace(hour=3, minute=30, second=0, microsecond=0)
    if now() < cutoff:
        cutoff -= dt.timedelta(days=1)
    return t["access_token"] if saved >= cutoff else None


class Webhook(BaseHTTPRequestHandler):
    def do_POST(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
            j = json.loads(self.rfile.read(n) or b"{}")
            if j.get("message_type") == "access_token" and j.get("client_id") == API_KEY and j.get("access_token"):
                save_token(j["access_token"], j.get("expires_at"))
                log("Upstox access token received")
                tg("Upstox login approved. Live trader is connected for today." + ("" if LIVE else " (PAPER mode)"))
            self.send_response(200); self.end_headers(); self.wfile.write(b"ok")
        except Exception as e:
            log("webhook error", e)
            self.send_response(400); self.end_headers()

    def do_GET(self):
        self.send_response(200); self.end_headers(); self.wfile.write(b"pitchfan/fibo live trader is running")

    def log_message(self, *a):
        pass


def start_webhook():
    srv = HTTPServer(("127.0.0.1", WEBHOOK_PORT), Webhook)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    log(f"webhook listening on 127.0.0.1:{WEBHOOK_PORT}")


def ask_login():
    try:
        d = request_daily_token(API_KEY, API_SECRET)
        log("login requested", d)
        tg("Please approve today's Upstox login in the Upstox app or WhatsApp, so the live trader can run.")
        return True
    except Exception as e:
        log("login request failed", e)
        tg(f"Could not request today's Upstox login: {e}")
        return False


# ---------------------------------------------------------------- day state
def load_day():
    try:
        d = json.load(open(DAY_FILE))
        if d.get("day") == str(now().date()):
            return d
    except Exception:
        pass
    return {"day": str(now().date()), "trades": 0, "symbols": [], "done": [], "broken": [], "login_asked_at": 0}


def save_day(d):
    json.dump(d, open(DAY_FILE, "w"), indent=1)


def record(row):
    new = not os.path.exists(TRADES_CSV)
    with open(TRADES_CSV, "a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(row.keys()))
        if new:
            w.writeheader()
        w.writerow(row)


# ---------------------------------------------------------------- levels from the scanners
def git_pull(repo):
    subprocess.run(["git", "-C", repo, "pull", "-q", "--ff-only"], capture_output=True, timeout=60)


def scanner_settings():
    """Touch tolerances taken from the scanners' own code, so the trader uses the same rules."""
    import importlib.util
    def mod(path, name):
        spec = importlib.util.spec_from_file_location(name, path)
        m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); return m
    f = mod(os.path.join(FIBO_REPO, "fibo.py"), "fibo_rules")
    p = mod(os.path.join(PITCH_REPO, "pitchfan.py"), "pitch_rules")
    return f.TOUCH_ZONE, p.TOUCH_TOL


def build_watch(day, touch_zone, touch_tol):
    w = [x for x in LV.fibo_levels(FIBO_REPO, touch_zone) if x["tf"] in TRADE_FIBO_TF]
    w += LV.pitchfan_levels(PITCH_REPO, touch_tol)
    return [x for x in w if x["key"] not in day["done"] and x["key"] not in day["broken"]]


# ---------------------------------------------------------------- trading
def round_tick(p, tick, up):
    import math
    n = p / tick
    return round((math.ceil(n - 1e-9) if up else math.floor(n + 1e-9)) * tick, 2)


def act(api, s, price, key_tick, day):
    sym, side = s["symbol"], s["side"]
    t = now()
    what = "SHORT" if side == "SELL" else f"BUY ({s['grade']})"
    head = f"⚡ <b>{s['pattern'].upper()} {what}</b> · <b>{sym}</b> · {s['tf']}\nPrice {price:,.2f} touched level {s['level']:,.2f}\n{s['note']}"
    day["done"].append(s["key"])
    reason = None
    if (t.hour, t.minute) >= NO_NEW_AFTER:
        reason = "after 15:00, no new trades"
    elif day["trades"] >= MAX_TRADES:
        reason = f"daily limit of {MAX_TRADES} trades reached"
    elif sym in day["symbols"]:
        reason = "already traded this stock today"
    elif s["pattern"] == "pitchfan" and s["grade"] not in TRADE_PITCH:
        reason = f"{s['grade']} buys are set to alert only"
    elif sym not in key_tick:
        reason = "stock not found in the Upstox instrument list"
    if reason:
        tg(head + f"\nAlert only: {reason}.")
        record({"time": t.isoformat(), "mode": "ALERT", "pattern": s["pattern"], "tf": s["tf"], "symbol": sym,
                "side": side, "grade": s["grade"], "level": round(s["level"], 2), "ltp": price, "qty": 0,
                "entry": "", "target": "", "entry_id": "", "target_id": "", "note": reason})
        return
    ikey, tick = key_tick[sym]
    qty = max(1, int(TRADE_VALUE // price))
    exit_side = "BUY" if side == "SELL" else "SELL"
    day["trades"] += 1
    day["symbols"].append(sym)
    save_day(day)
    if not LIVE:
        tgt = round_tick(price * (1 + TARGET_PCT / 100) if side == "BUY" else price * (1 - TARGET_PCT / 100),
                         tick, up=(side == "BUY"))
        tg(head + f"\nPAPER trade: {side} {qty} at about {price:,.2f}, target {tgt:,.2f}. (LIVE=false, no order sent)")
        record({"time": t.isoformat(), "mode": "PAPER", "pattern": s["pattern"], "tf": s["tf"], "symbol": sym,
                "side": side, "grade": s["grade"], "level": round(s["level"], 2), "ltp": price, "qty": qty,
                "entry": price, "target": tgt, "entry_id": "", "target_id": "", "note": ""})
        return
    try:
        oid = api.place(ikey, side, qty, "MARKET", 0, tag=f"{s['pattern']}-{s['tf']}")
    except Exception as e:
        day["trades"] -= 1                           # no position was opened, so it does not use up a trade
        if sym in day["symbols"]:
            day["symbols"].remove(sym)
        save_day(day)
        tg(head + f"\n❌ Entry order failed: {e}")
        record({"time": t.isoformat(), "mode": "LIVE", "pattern": s["pattern"], "tf": s["tf"], "symbol": sym,
                "side": side, "grade": s["grade"], "level": round(s["level"], 2), "ltp": price, "qty": qty,
                "entry": "", "target": "", "entry_id": "", "target_id": "", "note": f"entry failed: {e}"})
        return
    try:
        st, avg, filled, msg = api.wait_fill(oid, 30)
    except Exception as e:
        st, avg, filled, msg = "unknown", 0.0, 0, f"could not read order status: {e}"
    if st != "complete" or filled <= 0:
        tg(head + f"\n⚠️ Entry order {oid} status: {st or 'unknown'} {msg}. No target placed — please check Upstox.")
        record({"time": t.isoformat(), "mode": "LIVE", "pattern": s["pattern"], "tf": s["tf"], "symbol": sym,
                "side": side, "grade": s["grade"], "level": round(s["level"], 2), "ltp": price, "qty": qty,
                "entry": avg, "target": "", "entry_id": oid, "target_id": "", "note": f"entry {st} {msg}"})
        return
    tgt = round_tick(avg * (1 + TARGET_PCT / 100) if side == "BUY" else avg * (1 - TARGET_PCT / 100),
                     tick, up=(side == "BUY"))
    try:
        tid = api.place(ikey, exit_side, filled, "LIMIT", tgt, tag=f"target-{s['pattern']}")
        tg(head + f"\n✅ {side} {filled} filled at {avg:,.2f} (order {oid}).\n🎯 Target {exit_side} {filled} at {tgt:,.2f} placed (order {tid}).\nStop loss: yours to manage.")
    except Exception as e:
        tid = ""
        tg(head + f"\n✅ {side} {filled} filled at {avg:,.2f} (order {oid}).\n❌ Target order FAILED: {e}. Please place it yourself in Upstox.")
    record({"time": t.isoformat(), "mode": "LIVE", "pattern": s["pattern"], "tf": s["tf"], "symbol": sym,
            "side": side, "grade": s["grade"], "level": round(s["level"], 2), "ltp": price, "qty": filled,
            "entry": avg, "target": tgt, "entry_id": oid, "target_id": tid, "note": ""})


def check(watch, prices, key_tick, api, day):
    for s in watch:
        if s["key"] in day["done"] or s["key"] in day["broken"]:
            continue
        k = key_tick.get(s["symbol"], (None,))[0]
        p = prices.get(k)
        if p is None:
            continue
        if s["pattern"] == "pitchfan" and p < s["cancel_below"]:
            day["broken"].append(s["key"]); save_day(day)   # below C before L50: setup failed
            continue
        if s["pattern"] == "fibo" and p > s["cancel_above"]:
            day["broken"].append(s["key"]); save_day(day)   # above the top: setup dropped
            continue
        if p >= s["level"]:
            act(api, s, p, key_tick, day)
            save_day(day)


# ---------------------------------------------------------------- main loop
def main():
    log(f"live trader starting · LIVE={LIVE} · value {TRADE_VALUE:,.0f} · target {TARGET_PCT}% · "
        f"max {MAX_TRADES}/day · no new trades after {NO_NEW_AFTER[0]:02d}:{NO_NEW_AFTER[1]:02d}")
    start_webhook()
    while not (API_KEY and API_SECRET):
        log("Upstox keys not set yet - run: trader setup"); time.sleep(600)
    key_tick, inst_day = {}, None
    watch, last_refresh, reminded = [], 0, None
    touch_zone, touch_tol = 0.02, 0.001
    while True:
        try:
            t = now()
            day = load_day()
            weekday = t.weekday() < 5
            hm = (t.hour, t.minute)
            if not weekday:
                time.sleep(300); continue
            # daily login request at 08:45 (and a reminder at 09:05)
            if hm >= (8, 45) and hm < (15, 30) and not read_token() and \
                    time.time() - day.get("login_asked_at", 0) > 15 * 60:
                day["login_asked_at"] = time.time(); save_day(day)
                ask_login()
            if hm >= (9, 5) and hm < (9, 6) and not read_token() and reminded != t.date():
                reminded = t.date(); tg("Reminder: today's Upstox login is not approved yet. Trading is paused until you approve it.")
            if inst_day != t.date() and hm >= (8, 30):
                try:
                    key_tick = load_instruments(); inst_day = t.date()
                    log(f"instruments loaded: {len(key_tick)} NSE equities")
                except Exception as e:
                    log("instrument list failed", e); time.sleep(30); continue
            if not ((9, 15) <= hm < (15, 30)):
                time.sleep(20); continue
            tok = read_token()
            if not tok:
                time.sleep(10); continue
            api = Upstox(tok, cfg("ALGO_NAME", ""))
            if time.time() - last_refresh > 60:
                for r in (PITCH_REPO, FIBO_REPO):
                    git_pull(r)
                try:
                    touch_zone, touch_tol = scanner_settings()
                except Exception as e:
                    log("could not read scanner settings, using defaults", e)
                watch = build_watch(day, touch_zone, touch_tol)
                last_refresh = time.time()
                log(f"watching {len(watch)} setups ({sum(1 for w in watch if w['pattern']=='fibo')} fibo, "
                    f"{sum(1 for w in watch if w['pattern']=='pitchfan')} pitchfan)")
            keys = sorted({key_tick[w["symbol"]][0] for w in watch if w["symbol"] in key_tick})
            if keys:
                try:
                    prices = api.ltp(keys)
                except UpstoxError as e:
                    log("price error", e)
                    if "HTTP 401" in str(e):
                        tg("Upstox says today's login is no longer valid. Trading paused; approve a new login "
                           "(it will be requested again in 15 minutes, or run: trader login).")
                        try: os.remove(TOKEN_FILE)
                        except Exception: pass
                        day["login_asked_at"] = time.time(); save_day(day)
                    time.sleep(5); continue
                try:
                    check(watch, prices, key_tick, api, day)
                except Exception:
                    log("check error", traceback.format_exc())
            time.sleep(POLL_SECONDS)
        except KeyboardInterrupt:
            break
        except Exception:
            log("loop error", traceback.format_exc()); time.sleep(10)


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "login":
        ask_login()
    else:
        main()
