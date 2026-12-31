#!/usr/bin/env bash
# Run one gateway between loadgen's devices and loadgen's cloud:
#
#   devices --MQTT--> [mosquitto ->] gateway (parse + reshape JSON) --MQTT--> cloud
#
# usage: rivals.sh NAME [loadgen flags...]
# Gateways that have no broker of their own get mosquitto in front, and are
# metered both with it (what you have to deploy) and without it.
set -euo pipefail
R=${RIVALS:-/home/user/rivals}
GW_CPUS=${GW_CPUS:-0,1}
LOAD_CPUS=${LOAD_CPUS:-2,3}
name=$1; shift
pids=()
cleanup() { for p in "${pids[@]}"; do kill "$p" 2>/dev/null || true; done; wait 2>/dev/null || true; }
trap cleanup EXIT
start() { # start in the background on the gateway's cores
  taskset -c "$GW_CPUS" "$@" >"/tmp/bench-$name.log" 2>&1 &
  pids+=($!)
}
port_up() { for _ in $(seq 300); do (exec 3<>"/dev/tcp/127.0.0.1/$1") 2>/dev/null && return; sleep .1; done; echo "port $1 never opened" >&2; exit 1; }

broker() { start mosquitto -c "$R/mq/ingress.conf"; port_up 1883; }
case $name in
  mosquitto)        broker ;;
  mosquitto-bridge) start mosquitto -c "$R/mq/bridge.conf"; port_up 1883 ;;
  thingsboard)      broker; export TB_GW_CONFIG_DIR=$R/tbconf/; start "$R/tb/bin/thingsboard-gateway" ;;
  node-red)         broker; start node "$R/nr/node_modules/node-red/red.js" -u "$R/nrdata" ;;
  telegraf)         broker; start "$R/telegraf" --config "$R/telegraf.conf" ;;
  ekuiper)
    broker
    rm -rf "$R"/ek/data/*
    (cd "$R/ek" && exec taskset -c "$GW_CPUS" ./bin/kuiperd >"/tmp/bench-$name.log" 2>&1) &
    pids+=($!); port_up 9081
    curl -fsS localhost:9081/streams -d '{"sql":"CREATE STREAM d () WITH (DATASOURCE=\"devices/+/telemetry\", FORMAT=\"JSON\", TYPE=\"mqtt\")"}' >/dev/null
    curl -fsS localhost:9081/rules -d '{"id":"r","sql":"SELECT device, temperature, humidity, seq, sent_ns FROM d","actions":[{"mqtt":{"server":"tcp://127.0.0.1:2883","topic":"telemetry","qos":0,"sendSingle":true}}],"options":{"bufferLength":102400}}' >/dev/null
    pids[1]=$(pgrep -n kuiperd) ;;
  aorta)            start "${AORTA:-$R/../aorta/build/aorta}" "${AORTA_CONF:-$(dirname "$0")/aorta.toml}"; port_up 1883 ;;
  *) echo "unknown gateway: $name" >&2; exit 2 ;;
esac
echo "# $name" >&2
taskset -c "$LOAD_CPUS" "$R/loadgen" -pids "$(IFS=,; echo "${pids[*]}")" "$@"
