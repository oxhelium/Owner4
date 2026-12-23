#!/usr/bin/env bash
set -u

cd "$(dirname "$0")"

export PYTHONUNBUFFERED=1
export INITIAL_SYMBOLS="${INITIAL_SYMBOLS:-BTC,ETH,HYPE,SOL}"

: > bot.log

python3 -u bot_tick1.py 2>&1 | tee -a bot.log
    code=${PIPESTATUS[0]}
    echo "Bot exited with code ${code}. Restarting in 3 seconds..."
    sleep 3
done
