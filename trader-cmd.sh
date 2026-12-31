#!/usr/bin/env bash
# trader status | login | logs | trades | live on|off | update | restart
APP=/opt/upstox-trader
case "${1:-status}" in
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
  restart) systemctl restart upstox-trader; echo restarted ;;
  *)       echo "use: trader status | login | logs | trades | live on|off | update | restart" ;;
esac
