# Benchmarks

The results are in [docs/benchmarks.md](../docs/benchmarks.md).

## Speed

`loadgen` plays both ends: the devices that publish and the cloud that receives. Every reading carries the time it was sent, so every gateway is measured the same way, whatever it wraps around the readings.

`rivals.sh NAME` runs one gateway on cores 0 and 1 and the load on cores 2 and 3:

```sh
go build -C loadgen -o ~/rivals/loadgen .
RIVALS=~/rivals ./rivals.sh aorta -rates 1000,100000,400000 -dur 4s
```

It expects the other gateways under `$RIVALS`: Node-RED in `nr/`, ThingsBoard Gateway in a virtualenv in `tb/`, eKuiper in `ek/`, `telegraf`, and their configurations, which are in `configs/`. For speed they run with rate limits off, logs off, large queues, and `TCP_NODELAY` on in mosquitto.

`rounds.sh OUTDIR` runs all of them, three times.

To measure aorta only as a broker, against mosquitto: `./rivals.sh mosquitto -subscribe 127.0.0.1:1883`.

## Losses and memory

`outage.py NAME outage` takes the cloud away for half a minute, and `outage.py NAME kill` also kills the gateway in the middle. Then it counts. `outages.sh OUTFILE` runs all of them, three times each way.

## Report

Put the results in `results/` and run `python3 report.py`. It fills in the tables and draws the charts, so that no number is copied by hand.
