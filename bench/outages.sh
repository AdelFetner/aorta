#!/usr/bin/env bash
# Every gateway through the outage, with and without the kill, three times. usage: outages.sh OUTFILE
set -uo pipefail
cd "$(dirname "$0")"
for round in 1 2 3; do
  for mode in kill outage; do
    # They use different ports and little CPU at this rate.
    for g in aorta telegraf node-red ekuiper thingsboard; do timeout 400 python3 outage.py $g $mode >>"$1" & done
    wait
  done
done
