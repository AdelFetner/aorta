#!/usr/bin/env bash
# Every gateway in turn, three times over, one JSON line per rate. usage: rounds.sh OUTDIR
set -uo pipefail
cd "$(dirname "$0")"; out=$1; mkdir -p "$out"
for round in 1 2 3; do
  for g in aorta telegraf node-red ekuiper thingsboard; do
    case $g in
      aorta) rates=1000,10000,400000,800000 ;;
      thingsboard) rates=1000,3000,4000,5000 ;;
      *) rates=1000,10000,40000,50000,60000 ;;
    esac
    ./rivals.sh $g -rates $rates -dur 4s >>"$out/$g.jsonl" 2>>"$out/log" || echo "$g failed in round $round" >>"$out/log"
    sleep 3
  done
done
echo done >>"$out/log"
