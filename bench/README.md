# Benchmarks

`loadgen` plays both ends: the devices that publish and the cloud that receives. Every reading carries the time it was sent, so every gateway is measured the same way, whatever it wraps around the readings.

`rivals.sh NAME` runs one gateway on cores 0 and 1 and the load on cores 2 and 3:

```sh
go build -C loadgen -o ~/rivals/loadgen .
RIVALS=~/rivals ./rivals.sh aorta -rates 1000,100000,400000 -dur 4s
```

It expects the other gateways under `$RIVALS`: Node-RED in `nr/`, ThingsBoard Gateway in a virtualenv in `tb/`, eKuiper in `ek/`, `telegraf`, and their configurations, which are in `configs/`. The raw numbers behind the table are in `results/`. They were set up to do as well as they can: rate limits off, logs off, large queues, `TCP_NODELAY` on in mosquitto.

"Keeps up" means that at least 90% of the offered rate comes out during the run, counting the time to drain, and less than 1% is lost.

To measure aorta only as a broker, against mosquitto: `./rivals.sh mosquitto -subscribe 127.0.0.1:1883`.
