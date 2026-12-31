# Upstox live trader for Pitchfan and Fibo

Runs on your VPS (static IP). Watches live prices about once a second for every setup on the
**pitchfan** and **fibo-scanner** Watching lists, and acts the moment price touches the level.

| Pattern | Timeframes traded | Trigger (touch) | Order |
|---|---|---|---|
| Fibo | 15 min, hourly | short price (fib 2 0.618, with fibo.py's touch zone) | SELL (short), intraday |
| Pitchfan | hourly, daily, weekly | L50 of the forming candle (pitchfan.py's touch tolerance) | BUY, intraday (HIGH and LOW) |

For each trade:
- **Entry:** about ₹1,00,000 (quantity = 1,00,000 ÷ price) as an intraday MARKET order, with Upstox's
  automatic market protection.
- **Target:** as soon as the entry fills, a LIMIT order at +0.5% (buys) or −0.5% (shorts) of the fill price.
- **Stop loss:** none from the system. You manage it yourself.

Limits: no new trades after 15:00, at most 10 trades a day, one trade per stock per day.
Every alert, fill, target and problem goes to Telegram. All trades are saved in `state/trades.csv`.

**Not investment advice.** This program follows your rules exactly; check positions in Upstox yourself.

## Setup (once, about 15 minutes)
1. In Hostinger, open your VPS → **Browser terminal** (or SSH as root) and run:
   ```
   bash <(curl -fsSL https://raw.githubusercontent.com/vyasm15/upstox-trader/main/install.sh)
   ```
2. The installer shows your **static IP**, **redirect URL** and **notifier webhook URL**. In another tab,
   open **account.upstox.com/developer/apps**, create a new app with those values, and copy its
   **API key** and **API secret**.
3. Back in the terminal, paste the API key, API secret and Telegram bot token when asked
   (they're saved only on your VPS). Type `yes` when asked about LIVE trading if you want real orders.
4. In Hostinger's VPS firewall (if you've turned one on), allow ports **80** and **443**.

## Every market day
- About **08:45 IST**, Upstox asks you to approve the day's login (Upstox app and WhatsApp). Tap
  **approve**. Telegram confirms "Upstox login approved". Without it, nothing trades that day.
- At 09:05 you get a reminder if it isn't approved yet.

## Commands on the VPS
| Command | What it does |
|---|---|
| `trader setup` | enter or change your Upstox API key and secret, Telegram token and LIVE on/off |
| `trader details` | show the static IP and web links for your Upstox app |
| `trader status` | is it running, LIVE on/off, last log lines |
| `trader login` | ask Upstox for a new login approval now |
| `trader logs` | live log (Ctrl+C to stop) |
| `trader trades` | the last trades and alerts |
| `trader live on` / `trader live off` | switch real orders on or off |
| `trader update` | get the latest code for all three repos and restart |

Settings are in `/opt/upstox-trader/.env` (`TRADE_VALUE`, `TARGET_PCT`, `MAX_TRADES`,
`NO_NEW_TRADES_AFTER`, `TRADE_FIBO`, `TRADE_PITCHFAN`). After editing, run `trader restart`.

## How it fits together
- The two GitHub scanners still find the setups at each candle close and publish their Watching lists
  (and still send their candle-close Telegram alerts and phone pages).
- This trader pulls those lists every minute and watches the levels live in between.
- Orders go out only from the VPS, whose IP is registered in your Upstox app (required by SEBI/Upstox).
