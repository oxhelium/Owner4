#!/usr/bin/env bash
set -u

cd "$(dirname "$0")"

# Reset stale dashboard selections so every fresh worker starts with all eight markets.
rm -f pair-control.json

export PYTHONUNBUFFERED=1
export INITIAL_SYMBOLS="${INITIAL_SYMBOLS:-BTC,ETH,SOL,DOGE,HYPE,ZEC,SUI,GOLD}"

: > bot.log

python3 -u web_keepalive.py &
WEB_PID=$!

trap 'kill "$WEB_PID" 2>/dev/null || true' EXIT

while true; do
    echo "Starting DeepX trading bot..."
    python3 -u bot_tick1.py 2>&1 | tee -a bot.log
    code=${PIPESTATUS[0]}
    echo "Bot exited with code ${code}. Restarting in 3 seconds..."
    sleep 3
done
