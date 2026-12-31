# aorta

**Your IoT gateway has clogged arteries.**

aorta takes readings from your devices over MQTT, Modbus, OPC UA, CoAP or HTTP, reshapes them, and gets them to your cloud. It is one 5 MB program, one config file, and a few megabytes of RAM. Written in [Blood](https://github.com/anomalyco/blood).

```
  MQTT devices ──┐                               ┌──▶ any MQTT broker, ThingsBoard
  Modbus, OPC UA ┤    ┌────────┐   ┌─────────┐   │
  CoAP sensors ──┼──▶ │ topics │──▶│ reshape │───┼──▶ any HTTP API
  HTTP scripts ──┘    └────────┘   │ + queue │   │
                       ▲      │    └─────────┘   └──▶ InfluxDB
     cloud commands ───┘      └──▶ local subscribers
```

![The dashboard: messages a second, the state of each cloud, and the latest reading of every topic](docs/dashboard.png)

That page is inside the program. See it with a simulated factory, on your own computer: `python3 examples/demo.py`.

## How fast

One job for everyone: 50 devices publish JSON over MQTT, the gateway parses it, picks four fields, wraps them in a new object and publishes that to a cloud.

| | Keeps up with | p99 latency at 10,000/s | CPU per reading | RAM |
|---|---:|---:|---:|---:|
| **aorta** | **800,000/s or more** | **0.5 ms** | **0.9 µs** | **9 MB** |
| Telegraf 1.41.0 | 50,000/s | 102 ms ¹ | 35 µs | 359 MB |
| Node-RED 5.0.12 | 40,000/s | 24 ms | 32 µs | 179 MB |
| eKuiper 2.4.5 | 40,000/s | 2.5 ms | 45 µs | 66 MB |
| ThingsBoard IoT Gateway 3.8.7 | 4,000/s | could not get there | 228 µs | 74 MB |

CPU and RAM are at the highest rate each one keeps up with. 800,000/s is where the load generator topped out, not aorta.

¹ Telegraf collects readings and flushes them every 100 ms, as configured here.

**What this does and does not say.** Four cores of a 2.1 GHz Xeon in a cloud VM: two for the gateway, two for the load. aorta uses one. Steps lasted 4 seconds at QoS 0. aorta has its own broker; the others need one, so mosquitto ran in front of them and counts in their CPU and RAM. If you have 200 sensors reporting once a minute, every row in that table is fast enough, and what you would notice is the RAM. Run it yourself: [bench/](bench/).

## Try it

You need [Blood 0.0.28](https://github.com/anomalyco/blood#get-started) and Clang 16 or newer.

```sh
git clone https://github.com/AdelFetner/aorta && cd aorta
blood build aorta.main -o aorta
./aorta
```

<details>
<summary>As a service, in Docker, or on a Raspberry Pi</summary>

`packaging/build.sh` makes the same files a release has, for x86-64 and for 64-bit ARM from a Raspberry Pi 3 up. Copy `dist/` to the machine, and:

```sh
sudo AORTA_FROM=dist sh dist/install.sh     # a systemd service, configured in /etc/aorta/aorta.toml
```

It needs glibc 2.34 or newer: Debian 12, Ubuntu 22.04, Raspberry Pi OS Bookworm. The service runs as a user of its own that can write to `/var/lib/aorta` and nowhere else. After changing the configuration, `sudo systemctl reload aorta`.

For Docker, there is an image without so much as a shell in it, which idles at 1.2 MB of RAM:

```sh
docker build -f packaging/Dockerfile -t aorta .
docker run -p 1883:1883 -p 127.0.0.1:8080:8080 -v aorta:/data -v ./aorta.toml:/etc/aorta/aorta.toml aorta
```

</details>

With no config file, that is an MQTT broker on `127.0.0.1:1883`. To make it a gateway, save this as `aorta.toml` and run `./aorta aorta.toml`:

```toml
[mqtt]
listen = "0.0.0.0:1883"

[http]
listen = "127.0.0.1:8080"      # the dashboard; POST readings here too

[spool]
dir = "/var/lib/aorta"         # keep readings here while the cloud is away

[[uplink]]
name = "cloud"
url = "mqtt://broker.example.com"
user = "me"
password = "${CLOUD_PASSWORD}" # from the environment

[[route]]
from = "devices/+/telemetry"   # what to take
to = "cloud"                   # where to send it
topic = "site-1/{device}"      # what to call it there
fields = ["temperature", "gps.lat as latitude"]
```

A device that publishes `{"temperature": 21.5, "gps": {"lat": -32.9}, "debug": 7}` to `devices/pump/telemetry` becomes this on `site-1/pump`:

```json
{"device":"pump","ts":1767225600000,"values":{"temperature":21.5,"latitude":-32.9}}
```

`aorta --check aorta.toml` tells you what is wrong with a config file, by name, without starting anything. More setups are in [examples/](examples/), and every setting is in [docs/config.md](docs/config.md).

## What you can count on

- **Nothing acknowledged gets lost.** With `[spool]`, a reading is on disk before its device hears that it arrived. If the disk fails, aorta goes on from memory and says so. The tests kill the process with `kill -9` four times under load and count.
- **You do not pay for noise.** With `on_change` or `deadband = 0.5`, a route sends a reading only when something moved, and once in a while to show that the device lives.
- **The cloud can go away.** Readings queue up on disk, in order, up to the size you set. When it is back they go out in batches.
- **One bad reading does not block the rest.** If a cloud refuses a batch, aorta halves it until the culprit stands alone, leaves that one out and says so. An answer that is not about the reading, such as a login that expired, never costs one.
- **Memory has a ceiling.** Every queue has a limit. Slow subscribers lose QoS 0 messages before they cost you the gateway, and a client that sends without reading its answers has to wait.
- **TLS is real TLS.** 1.2 and 1.3 through [AWS-LC](https://github.com/aws/aws-lc), with client certificates both ways. Certificates are always checked, and there is no switch to turn that off.
- **A stolen login reaches only its own topics**, if you write rules such as `publish = ["devices/{client}/#"]`. Passwords can be stored as hashes.
- **Changes do not need a restart.** `SIGHUP` applies new routes, uplinks, users and certificates while everyone stays connected. If the new file has a mistake, the old one keeps running.
- **A typo is an error.** An unknown setting stops the start and tells you which ones exist.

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

### Does it follow the standard?

The Eclipse Paho interoperability suite is the usual judge. aorta passes 10 of 10 tests for MQTT 3.1.1 and 26 of 27 for MQTT 5. The last one wants a refused subscription to answer "unspecified error" (`0x80`), and aorta answers "not authorized" (`0x87`), which the standard also allows and which says more.

## Not yet

- Blood is a pre-alpha language, so this is young software on young tools. The tests are thorough, but nobody has run it for a year.

## How it is built

One thread and one event loop. Every protocol is a state machine with no sockets in it: bytes in, bytes out, and time is an argument. That is why the tests can split a packet at every byte or crash the disk queue 1,500 different ways. [docs/design.md](docs/design.md) has the reasons.

```sh
blood test                 # unit and property tests
python3 tests/e2e.py       # the real program, with clouds that fail
```
