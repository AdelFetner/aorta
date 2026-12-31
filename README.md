<div align="center">

<img src="docs/brand/aorta.svg" alt="aorta" width="320">

**The main artery between your machines and your cloud. An IoT gateway in 6 MB of memory.**

[Install](#install) · [Benchmarks](docs/benchmarks.md) · [Configuration](docs/config.md) · [Examples](examples/)

<a href="docs/film/aorta.mp4"><img src="docs/film/preview.webp" alt="A glass heart: your IoT gateway is bleeding. Five test tubes compare data lost, memory and CPU of five gateways, and aorta has the least blood in it each time: 0, 6 MB, 1%. The word aorta fills with blood and does not leak." width="720"></a>

</div>

> [!WARNING]
> **aorta is alpha.** Settings may change between versions, and no factory has run it yet.

aorta reads your machines and sensors, reshapes the data and sends it to your cloud. Written in [Blood](https://github.com/anomalyco/blood), of course.

- **Speaks machine.** MQTT, Modbus, OPC UA, Sparkplug B, CoAP and HTTP in. Any MQTT broker, HTTP API, ThingsBoard or InfluxDB out.
- **Loses nothing it confirmed.** Readings go to disk before the device hears "got it", and to the cloud when it is back.
- **Small.** 6 MB of memory and 1% of a core at 1,000 readings a second.
- **Everything included.** MQTT broker, disk queue, dashboard and metrics. No runtime, no plugins, no database.
- **Two-way.** The cloud can write a setpoint or switch a pump.
- **Secure.** TLS that always checks, client certificates, logins with their own topics.

## Compared

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/brand/compare-dark.svg">
  <img alt="Readings lost in an outage with a crash, and memory used, for aorta and four other gateways. The same numbers are in the table below." src="docs/brand/compare-light.svg" width="880">
</picture>

<!-- bench:main -->

| | Lost: outage | Lost: outage + crash | Memory | CPU |
|---|---:|---:|---:|---:|
| **aorta** | **0** | **0** | **6 MB** | **1% of a core** |
| Telegraf | 0 | 0 | 201 MB | 6% of a core |
| Node-RED | 67% | 68% | 175 MB | 12% of a core |
| eKuiper | 0 | 37% | 69 MB | 7% of a core |
| ThingsBoard Gateway | 0 | 0.47% | 114 MB | 29% of a core |

<!-- /bench -->

All at 1,000 readings a second. Losses and memory with the cloud away for 30 seconds, worst of three runs; CPU with the cloud there and no disk queue. The others need a broker, which counts in their memory and CPU. Node-RED with the nodes it comes with. [How it was measured, and how to repeat it](docs/benchmarks.md).

And speed? Few sites need more than this: Rockwell sells its edge gateway for [100 to 10,000 tags](https://rockwellautomation.com/en-gb/docs/factorytalk-edge-gateway/distributed-1-00/ft-edge-gateway-help-ditamap/data-sources/overview/gateway-status.html). aorta has room to spare, up to 800,000 a second on two cores without the disk queue.

## Install

```sh
curl -fsSL https://github.com/AdelFetner/aorta/releases/latest/download/install.sh | sh
aorta
```

That is a broker with a dashboard on <http://127.0.0.1:8080>. As a [service, in Docker or from source](docs/install.md).

## Use

```toml
# aorta.toml
[mqtt]
listen = "0.0.0.0:1883"

[spool]
dir = "queue"                    # survive outages and restarts

[[modbus]]
name = "boiler"
address = "192.168.1.10:502"
[[modbus.read]]
name = "temperature"
address = 0
scale = 0.1

[[uplink]]
name = "cloud"
url = "mqtts://broker.example.com"

[[route]]
from = "modbus/+"                # what to take
to = "cloud"                     # where to send it
```

```sh
aorta --check aorta.toml && aorta aorta.toml
```

```json
{"device":"boiler","ts":1767225600000,"values":{"temperature":82.7}}
```

![The dashboard: messages a second, the state of each cloud, and the latest reading of every topic](docs/dashboard.png)

## Not for you if

- you want drag-and-drop flows: use [Node-RED](https://nodered.org).
- you need BACnet, SNMP, CAN or Bluetooth.

## Docs

- [Everything it does](docs/features.md)
- [Configuration](docs/config.md)
- [Design](docs/design.md)
- [Switchblade extension](extras/switchblade)
- [Changelog](CHANGELOG.md)

## License

[MIT](LICENSE). What it is built with: [notices](THIRD-PARTY-NOTICES.txt).
