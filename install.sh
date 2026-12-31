#!/usr/bin/env bash
# One-time setup on the VPS (Ubuntu/Debian). Run as root:
#   bash <(curl -fsSL https://raw.githubusercontent.com/vyasm15/upstox-trader/main/install.sh)
set -euo pipefail
APP=/opt/upstox-trader
GH=https://github.com/vyasm15

echo "== Installing packages"
apt-get update -qq
apt-get install -y -qq git python3-venv python3-pip curl ca-certificates >/dev/null
if ! command -v caddy >/dev/null; then
  apt-get install -y -qq caddy >/dev/null 2>&1 || {
    apt-get install -y -qq debian-keyring debian-archive-keyring apt-transport-https gnupg >/dev/null
    curl -1sLf https://dl.cloudsmith.io/public/caddy/stable/gpg.key | gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
    curl -1sLf https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt > /etc/apt/sources.list.d/caddy-stable.list
    apt-get update -qq && apt-get install -y -qq caddy >/dev/null; }
fi

echo "== Getting the code"
for r in upstox-trader pitchfan fibo-scanner; do
  d=/opt/$r
  if [ -d "$d/.git" ]; then git -C "$d" pull -q --ff-only; else git clone -q "$GH/$r" "$d"; fi
done
python3 -m venv $APP/venv
$APP/venv/bin/pip install -q -r $APP/requirements.txt

IP=$(curl -4 -fsS https://api.ipify.org || hostname -I | awk '{print $1}')
DOMAIN="${IP//./-}.sslip.io"

echo "== Secure web address for the Upstox login (HTTPS by Caddy)"
cat > /etc/caddy/Caddyfile <<EOF
$DOMAIN {
    handle /upstox/* {
        reverse_proxy 127.0.0.1:8787
    }
    respond "ok" 200
}
EOF
if command -v ufw >/dev/null && ufw status | grep -q active; then ufw allow 80/tcp >/dev/null; ufw allow 443/tcp >/dev/null; fi
systemctl enable -q caddy && systemctl restart caddy

if [ ! -f $APP/.env ]; then
  echo
  echo "=================================================================="
  echo " Now create your Upstox developer app (account.upstox.com/developer/apps) with:"
  echo "   Static IP:             $IP"
  echo "   Redirect URL:          https://$DOMAIN/upstox/callback"
  echo "   Notifier webhook URL:  https://$DOMAIN/upstox/notify"
  echo " Then come back here and paste its API key and secret."
  echo "=================================================================="
  echo
  echo "== Your settings (typed here, saved only on this server in $APP/.env)"
  read -r -p "Upstox API key: " K < /dev/tty
  read -r -s -p "Upstox API secret (hidden): " S < /dev/tty; echo
  read -r -s -p "Telegram bot token (hidden, same as GitHub): " TT < /dev/tty; echo
  read -r -p "Telegram chat id [573773068]: " TC < /dev/tty; TC=${TC:-573773068}
  read -r -p "Start with LIVE trading (real orders)? type yes or no [no]: " LV < /dev/tty
  [ "${LV:-no}" = "yes" ] && LIVE=true || LIVE=false
  cat > $APP/.env <<EOF
UPSTOX_API_KEY=$K
UPSTOX_API_SECRET=$S
TELEGRAM_TOKEN=$TT
TELEGRAM_CHAT_ID=$TC
# true = real orders on your Upstox account; false = paper trades (Telegram only)
LIVE=$LIVE
TRADE_VALUE=100000
TARGET_PCT=0.5
MAX_TRADES=10
NO_NEW_TRADES_AFTER=15:00
TRADE_FIBO=15m,1H
TRADE_PITCHFAN=HIGH,LOW
PITCHFAN_DIR=/opt/pitchfan
FIBO_DIR=/opt/fibo-scanner
EOF
  chmod 600 $APP/.env
fi

cat > /etc/systemd/system/upstox-trader.service <<EOF
[Unit]
Description=Pitchfan + Fibo live trader (Upstox)
After=network-online.target
Wants=network-online.target

[Service]
WorkingDirectory=$APP
ExecStart=$APP/venv/bin/python $APP/trader.py
Restart=always
RestartSec=10
StandardOutput=append:$APP/state/trader.log
StandardError=append:$APP/state/trader.log

[Install]
WantedBy=multi-user.target
EOF
mkdir -p $APP/state
install -m 755 $APP/trader-cmd.sh /usr/local/bin/trader
systemctl daemon-reload
systemctl enable -q upstox-trader
systemctl restart upstox-trader

echo
echo "=================================================================="
echo " Installed. Put these in your Upstox developer app (account.upstox.com/developer/apps):"
echo "   Static IP:             $IP"
echo "   Redirect URL:          https://$DOMAIN/upstox/callback"
echo "   Notifier webhook URL:  https://$DOMAIN/upstox/notify"
echo
echo " Check it works:   curl https://$DOMAIN/upstox/   (should say the trader is running)"
echo " Daily use:        trader status | trader login | trader logs | trader live on|off | trader update"
echo "=================================================================="
