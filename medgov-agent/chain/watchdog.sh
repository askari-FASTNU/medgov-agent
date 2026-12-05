#!/usr/bin/env bash
# Restarts any MultiChain daemon that has stopped (checks every 5 s). Run in the background during a demo:
#   nohup ./chain/watchdog.sh > /tmp/medgov_watchdog.log 2>&1 &
cd "$(dirname "$0")/.."
export PATH="$HOME/.rd/bin:$PATH"
CTR="${CTR:-nerdctl}"
while true; do
  for n in gov hospital auditor; do
    if [ "$("$CTR" exec "medgov-$n" sh -c 'pgrep multichaind | wc -l' 2>/dev/null | tr -d ' ')" = "0" ]; then
      echo "$(date '+%H:%M:%S') multichaind stopped on $n; restarting"
      ./chain/chain.sh start >/dev/null 2>&1
      echo "$(date '+%H:%M:%S') restarted"
      break
    fi
  done
  sleep 5
done
