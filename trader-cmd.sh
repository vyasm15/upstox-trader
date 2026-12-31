#!/usr/bin/env bash
# trader setup | details | domain NAME | status | login | logs | trades | live on|off | algo NAME | update | restart
APP=/opt/upstox-trader
setv() { # set KEY=VALUE in .env without printing it
  if grep -q "^$1=" $APP/.env; then
    python3 - "$1" "$2" "$APP/.env" <<'PY'
import sys
k, v, f = sys.argv[1:]
lines = open(f).read().splitlines()
open(f, "w").write("\n".join(f"{k}={v}" if l.startswith(k + "=") else l for l in lines) + "\n")
PY
  else echo "$1=$2" >> $APP/.env; fi; }
case "${1:-status}" in
  setup)   for r in upstox-trader pitchfan fibo-scanner; do git -C /opt/$r pull -q --ff-only; done
           install -m 755 $APP/trader-cmd.sh /usr/local/bin/trader
           cat $APP/state/upstox-app-details.txt; echo
           read -r -p "Upstox API key: " K < /dev/tty
           read -r -s -p "Upstox API secret (hidden): " S < /dev/tty; echo
           read -r -s -p "Telegram bot token (hidden, same as GitHub): " TT < /dev/tty; echo
           read -r -p "Telegram chat id [573773068]: " TC < /dev/tty
           read -r -p "LIVE trading with real orders? type yes or no [no]: " LV < /dev/tty
           echo "lengths entered: API key ${#K} (usually 36), API secret ${#S}, Telegram token ${#TT} (usually about 46)"
           setv UPSTOX_API_KEY "$K"; setv UPSTOX_API_SECRET "$S"; setv TELEGRAM_TOKEN "$TT"
           setv TELEGRAM_CHAT_ID "${TC:-573773068}"
           if [ "${LV:-no}" = "yes" ]; then setv LIVE true; else setv LIVE false; fi
           chmod 600 $APP/.env; systemctl restart upstox-trader
           echo "saved and restarted"; grep -E '^LIVE=' $APP/.env
           sleep 8; tail -n 4 $APP/state/trader.log ;;
  details) cat $APP/state/upstox-app-details.txt ;;
  domain)  D="${2:-}"; [ -z "$D" ] && { echo "use: trader domain trader.example.com"; exit 1; }
           IP=$(curl -4 -fsS https://api.ipify.org || hostname -I | awk '{print $1}')
           printf '%s {\n    handle /upstox/* {\n        reverse_proxy 127.0.0.1:8787\n    }\n    respond "ok" 200\n}\n' "$D" > /etc/caddy/Caddyfile
           systemctl restart caddy
           printf 'Put these in your Upstox developer app (account.upstox.com/developer/apps):\n  Static IP:             %s\n  Redirect URL:          https://%s/upstox/callback\n  Notifier webhook URL:  https://%s/upstox/notify\n' "$IP" "$D" "$D" > $APP/state/upstox-app-details.txt
           echo "Secure address switched to https://$D (certificate is fetched within a minute)."
           sleep 20; curl -s -m 15 "https://$D/upstox/" && echo || echo "not answering yet - wait a minute and try: curl https://$D/upstox/"
           cat $APP/state/upstox-app-details.txt ;;
  status)  systemctl --no-pager status upstox-trader | head -5
           grep -E '^LIVE=' $APP/.env; tail -n 8 $APP/state/trader.log ;;
  login)   cd $APP && $APP/venv/bin/python trader.py login ;;
  logs)    tail -n 60 -f $APP/state/trader.log ;;
  trades)  column -s, -t < $APP/state/trades.csv 2>/dev/null | tail -n 30 || echo "no trades yet" ;;
  live)    case "${2:-}" in
             on)  sed -i 's/^LIVE=.*/LIVE=true/' $APP/.env ;;
             off) sed -i 's/^LIVE=.*/LIVE=false/' $APP/.env ;;
             *)   echo "use: trader live on|off"; exit 1 ;;
           esac
           systemctl restart upstox-trader; grep -E '^LIVE=' $APP/.env ;;
  update)  for r in upstox-trader pitchfan fibo-scanner; do git -C /opt/$r pull -q --ff-only; done
           $APP/venv/bin/pip install -q -r $APP/requirements.txt
           install -m 755 $APP/trader-cmd.sh /usr/local/bin/trader
           systemctl restart upstox-trader; echo "updated and restarted" ;;
  algo)    [ -n "${2:-}" ] || { echo "use: trader algo NAME   (the Algo Name from Upstox My Apps)"; exit 1; }
           setv ALGO_NAME "$2"; systemctl restart upstox-trader; echo "Algo Name saved and restarted" ;;
  restart) systemctl restart upstox-trader; echo restarted ;;
  *)       echo "use: trader setup | details | domain NAME | status | login | logs | trades | live on|off | algo NAME | update | restart" ;;
esac
