"""Small Upstox API client: daily login request, live prices, orders, instrument list."""
import gzip
import io
import json
import time

import socket

import requests
import urllib3.util.connection as _conn

# Upstox allows orders only from the registered IPv4 address (82.112.238.100).
# The server also has IPv6, which Upstox sees as a different address, so all calls go over IPv4.
_conn.allowed_gai_family = lambda: socket.AF_INET

BASE = "https://api.upstox.com"
HFT = "https://api-hft.upstox.com"
INSTRUMENTS_URL = "https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz"


class UpstoxError(Exception):
    pass


def request_daily_token(api_key, api_secret):
    """Asks Upstox to send the account holder a login approval (Upstox app + WhatsApp).
    After approval, Upstox POSTs the access token to the notifier webhook set in the app."""
    r = requests.post(f"{BASE}/v3/login/auth/token/request/{api_key}",
                      headers={"accept": "application/json", "Content-Type": "application/json"},
                      json={"client_secret": api_secret}, timeout=20)
    try:
        j = r.json()
    except Exception:
        raise UpstoxError(f"token request HTTP {r.status_code}: {r.text[:200]}")
    if r.status_code != 200 or j.get("status") != "success":
        raise UpstoxError(f"token request failed: {json.dumps(j)[:300]}")
    return j.get("data", {})


def load_instruments():
    """NSE equity symbol -> (instrument_key, tick in rupees)."""
    r = requests.get(INSTRUMENTS_URL, timeout=60, headers={"User-Agent": "Mozilla/5.0"})
    r.raise_for_status()
    rows = json.load(io.TextIOWrapper(gzip.GzipFile(fileobj=io.BytesIO(r.content)), encoding="utf-8"))
    out = {}
    for x in rows:
        if x.get("segment") == "NSE_EQ" and x.get("instrument_type") == "EQ" and x.get("trading_symbol"):
            tick = float(x.get("tick_size") or 5.0) / 100.0      # file gives paise (5.0 = 0.05 rupee)
            out[x["trading_symbol"]] = (x["instrument_key"], tick)
    return out


class Upstox:
    def __init__(self, token, algo_name=""):
        self.algo_name = (algo_name or "").strip()
        self.h = {"Authorization": f"Bearer {token}", "Accept": "application/json",
                  "Content-Type": "application/json"}

    def _json(self, r):
        try:
            j = r.json()
        except Exception:
            raise UpstoxError(f"HTTP {r.status_code}: {r.text[:200]}")
        if r.status_code >= 400 or j.get("status") == "error":
            raise UpstoxError(f"HTTP {r.status_code}: {json.dumps(j.get('errors', j))[:300]}")
        return j

    def ltp(self, keys):
        """{instrument_key: last_price} for up to 500 keys in one call."""
        out = {}
        for i in range(0, len(keys), 500):
            r = requests.get(f"{BASE}/v3/market-quote/ltp", headers=self.h, timeout=8,
                             params={"instrument_key": ",".join(keys[i:i + 500])})
            for v in self._json(r).get("data", {}).values():
                if v.get("instrument_token") and v.get("last_price") is not None:
                    out[v["instrument_token"]] = float(v["last_price"])
        return out

    def place(self, key, side, qty, order_type="MARKET", price=0.0, tag="auto"):
        body = {"quantity": int(qty), "product": "I", "validity": "DAY", "price": float(price),
                "tag": tag[:20], "instrument_token": key, "order_type": order_type,
                "transaction_type": side, "disclosed_quantity": 0, "trigger_price": 0.0,
                "is_amo": False, "slice": False}
        if order_type == "MARKET":
            body["market_protection"] = -1           # automatic protection (required for API market orders)
        h = dict(self.h)
        if self.algo_name:                           # Algo Name from Upstox My Apps, if one is set there
            h["X-Algo-Name"] = self.algo_name
        r = requests.post(f"{HFT}/v3/order/place", headers=h, json=body, timeout=10)
        ids = self._json(r).get("data", {}).get("order_ids") or []
        if not ids:
            raise UpstoxError(f"no order id returned: {r.text[:200]}")
        return ids[0]

    def order(self, order_id):
        r = requests.get(f"{BASE}/v2/order/details", headers=self.h, timeout=8, params={"order_id": order_id})
        return self._json(r).get("data", {})

    def wait_fill(self, order_id, seconds=30):
        """Returns (status, average_price, filled_qty, message)."""
        end = time.time() + seconds
        d = {}
        while time.time() < end:
            d = self.order(order_id)
            st = (d.get("status") or "").lower()
            if st in ("complete", "rejected", "cancelled"):
                break
            time.sleep(1)
        return ((d.get("status") or "").lower(), float(d.get("average_price") or 0),
                int(d.get("filled_quantity") or 0), d.get("status_message") or "")
