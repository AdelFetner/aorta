# aorta

**An IoT gateway in one small program.** It takes readings from your devices over MQTT, Modbus, OPC UA, Sparkplug B, CoAP or HTTP, reshapes them, and gets them to your cloud, also after the internet was down for a day. One 5 MB file, one configuration file, a few megabytes of RAM.

If your current gateway has clogged arteries, this is the bypass. Written in [Blood](https://github.com/anomalyco/blood), of course.

[![Eighteen seconds inside an artery: a clog, and then 800,000 readings a second going through](docs/film/preview.webp)](docs/film/aorta.mp4)

> **Status: alpha.** Tested hard, but young, and written in a young language. Settings may still change between versions. See the [changelog](CHANGELOG.md).

```
  MQTT devices ──┐                               ┌──▶ any MQTT broker, ThingsBoard
  Modbus, OPC UA ┤    ┌────────┐   ┌─────────┐   │
  CoAP sensors ──┼──▶ │ topics │──▶│ reshape │───┼──▶ any HTTP API
  HTTP scripts ──┘    └────────┘   │ + queue │   │
                       ▲      │    └─────────┘   └──▶ InfluxDB
     cloud commands ───┘      └──▶ local subscribers
```

![The dashboard: messages a second, the state of each cloud, and the latest reading of every topic](docs/dashboard.png)

## Try it

On Linux, x86-64 or 64-bit ARM (a Raspberry Pi 3 or newer):

```sh
curl -fsSL https://github.com/AdelFetner/aorta/releases/latest/download/install.sh | sh
aorta
```

(If there is no release to download yet, build it from source, below.) That is a broker with a dashboard, for this computer only. Open <http://127.0.0.1:8080> and send it something:

```sh
mosquitto_pub -t devices/pump/telemetry -m '{"temperature": 21.5, "gps": {"lat": -32.9}}'
```

To make it a gateway, save this as `aorta.toml` and run `aorta aorta.toml`. It sends to a public test broker, so do not send it secrets:

```toml
[mqtt]
listen = "127.0.0.1:1883"      # "0.0.0.0:1883" to let devices in

[http]
listen = "127.0.0.1:8080"      # the dashboard; POST readings here too

[spool]
dir = "queue"                  # keep readings here while the cloud is away

[[uplink]]
name = "cloud"
url = "mqtt://test.mosquitto.org"

[[route]]
from = "devices/+/telemetry"   # what to take
to = "cloud"                   # where to send it
topic = "aorta-demo/{device}"  # what to call it there
fields = ["temperature", "gps.lat as latitude"]
```

What the pump sent above now arrives in the cloud on `aorta-demo/pump` as:

```json
{"device":"pump","ts":1767225600000,"values":{"temperature":21.5,"latitude":-32.9}}
```

`aorta --check aorta.toml` tells you what is wrong with a file without starting anything. There are setups for AWS, Azure, ThingsBoard, InfluxDB and webhooks in [examples/](examples/), and every setting is in [docs/config.md](docs/config.md).

<details>
<summary>As a service</summary>

The same installer, as root, sets up a systemd service that runs as a user of its own and can write to `/var/lib/aorta` and nowhere else:

```sh
curl -fsSL https://github.com/AdelFetner/aorta/releases/latest/download/install.sh | sudo sh
```

Its configuration is `/etc/aorta/aorta.toml`; apply changes with `sudo systemctl reload aorta`. Secrets for `${NAMES}` go in `/etc/aorta/env` as `NAME=value`, and need a restart. aorta needs glibc 2.34 or newer: Debian 12, Ubuntu 22.04, Raspberry Pi OS Bookworm.

</details>

<details>
<summary>In Docker</summary>

There is no published image yet. From a clone, with the archives of a release in `dist/`:

```sh
gh release download --repo AdelFetner/aorta --dir dist   # or: packaging/build.sh
docker build -f packaging/Dockerfile -t aorta .
docker run -p 1883:1883 -p 127.0.0.1:8080:8080 -v aorta:/data aorta
```

For your own configuration, start from [examples/docker.toml](examples/docker.toml) and add `-v ./aorta.toml:/etc/aorta/aorta.toml`, with `-e NAME=value` for secrets. Inside a container aorta has to listen on `0.0.0.0` and keep its queue in `/data`, and the file has to be readable by everyone, since aorta does not run as root.

</details>

<details>
<summary>From source</summary>

You need [Blood 0.0.28](https://github.com/anomalyco/blood#get-started) and Clang 16 or newer.

```sh
git clone https://github.com/AdelFetner/aorta && cd aorta
blood build aorta.main -o aorta
python3 examples/demo.py       # a simulated factory; open http://127.0.0.1:8080
```

</details>

## What you can count on

- **Nothing acknowledged gets lost.** With `[spool]`, a reading is on disk before its device hears that it arrived. If the disk fails, aorta goes on from memory and says so. The tests kill the process with `kill -9` four times under load and count.
- **The cloud can go away.** Readings queue up on disk, in order, up to the size you set. When it is back they go out in batches.
- **One bad reading does not block the rest.** If a cloud refuses a batch, aorta halves it until the culprit stands alone, leaves that one out and says so. If the cloud refuses everything, the readings wait, and the log says what the cloud said.
- **You do not pay for noise.** With `on_change` or `deadband = 0.5`, a route sends a reading only when something moved, and once in a while to show that the device is still alive.
- **Memory has a ceiling.** Every queue has a limit. Slow subscribers lose QoS 0 messages before they cost you the gateway, and a client that sends without reading its answers has to wait.
- **Encryption is checked, always.** TLS 1.2 and 1.3 through [AWS-LC](https://github.com/aws/aws-lc), with client certificates both ways. There is no switch to accept a bad certificate.
- **A stolen login reaches only its own topics**, if each device has one and you write `publish = ["devices/{user}/#"]`. Passwords can be stored as hashes.
- **Changes do not need a restart.** `SIGHUP` applies new routes, uplinks, users and certificates while everyone stays connected. If the new file has a mistake, the old one keeps running.

## What it speaks

| In | |
|---|---|
| MQTT 3.1, 3.1.1 and 5 | A full broker: QoS 0, 1 and 2, retained messages, wills, persistent sessions, shared subscriptions. Over TCP, TLS or WebSockets |
| Modbus | TCP, RTU over TCP, and RTU on serial lines with many units. 16 to 64-bit integers and floats, either word order. Writes registers and coils on command |
| OPC UA | Subscribes to nodes, so changes arrive as they happen. Every scalar type and arrays. Writes nodes on command. Signed and encrypted connections |
| Sparkplug B | Over MQTT. Turned into JSON on the way to the cloud, with every value under its name |
| CoAP | POST or PUT to a path |
| HTTP and HTTPS | POST or PUT to a path |

| Out | |
|---|---|
| MQTT 3.1.1 and 5, with or without TLS | QoS 0 or 1, batching, commands back down to devices |
| HTTP and HTTPS | Batched POST, retries, `Retry-After` |
| Formats | JSON, ThingsBoard, InfluxDB line protocol, or the payload untouched |

In the Eclipse Paho interoperability suite, aorta passes 10 of 10 tests for MQTT 3.1.1 and 26 of 27 for MQTT 5. In the last one it answers "not authorized" where the suite wants "unspecified error"; the standard allows both.

## How fast

One job for everyone: 50 devices publish JSON over MQTT, the gateway parses it, picks four fields, wraps them in a new object and publishes that to a cloud.

| | Keeps up with | p99 latency at 10,000/s | CPU per reading | RAM |
|---|---:|---:|---:|---:|
| **aorta** | **800,000/s** ¹ | **0.5 ms** | **0.9 µs** | **9 MB** |
| Telegraf 1.41.0 | 50,000/s | 102 ms ² | 35 µs | 359 MB |
| Node-RED 5.0.12 | 40,000/s | 24 ms | 32 µs | 179 MB |
| eKuiper 2.4.5 | 40,000/s | 2.5 ms | 45 µs | 66 MB |
| ThingsBoard IoT Gateway 3.8.7 | 4,000/s | could not get there | 228 µs | 74 MB |

¹ Where the load generator stopped, not aorta. ² Telegraf flushes every 100 ms, as configured here.

"Keeps up" means that at least 90% of the offered rate comes out during the run, and less than 1% is lost. CPU and RAM are at the highest rate each one keeps up with. Four cores of a 2.1 GHz Xeon in a cloud VM, two for the gateway and two for the load; aorta uses one. QoS 0, four seconds per step. The others need a broker, so mosquitto ran in front of them and counts in their numbers. How to repeat it: [bench/](bench/).

With 200 sensors that report once a minute, every row in that table is fast enough, and what you would notice is the RAM.

## From your keyboard

There is a [Switchblade extension](extras/switchblade): press a key, type `aorta`, and see your clouds, machines and topics, or send a machine a command.

## When not to use it

- You need drag-and-drop flows or your own scripts in the middle: that is what Node-RED is for.
- You need BACnet, SNMP, CAN or Bluetooth. aorta does not speak those.
- You need something that has run in a thousand factories. This has not yet.

## How it is built

One thread and one event loop. Every protocol is a state machine with no sockets in it: bytes in, bytes out, and time is an argument. That is why the tests can split a packet at every byte or crash the disk queue 1,500 different ways. [docs/design.md](docs/design.md) has the reasons.

```sh
blood test                 # unit and property tests
python3 tests/e2e.py       # the real program, with clouds that fail
```
