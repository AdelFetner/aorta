# Configuration

aorta reads one TOML file. Any string may contain `${NAME}`, which is replaced from the environment, so secrets stay out of the file. A setting aorta does not know is an error.

Check a file without starting anything: `aorta --check aorta.toml`.

Send `SIGHUP` to apply a changed file to a running gateway. Uplinks and devices whose settings did not change keep their connection, and queued readings stay queued. Clients whose login is gone or changed are disconnected. Renewed certificates are picked up. Addresses to listen on, limits and `[spool]` need a restart, and aorta says so. A file with a mistake changes nothing.

## `[mqtt]`: the broker devices connect to

| Setting | Default | |
|---|---|---|
| `listen` | `"127.0.0.1:1883"` | Address and port, or `"off"`. Only this computer can reach the default; `"0.0.0.0:1883"` lets devices in |
| `listen_tls` | off | The same with TLS, usually `"0.0.0.0:8883"`. Needs `[tls]` |
| `anonymous` | `true` without users | Whether clients may connect without a login |
| `max_connections` | `65536` | |
| `max_packet_kb` | `1024` | Larger packets are refused |
| `max_queued`, `max_queued_kb` | `1000`, `16384` | Messages kept per client that is away or slow, in number and in size |
| `max_retained_mb` | `64` | Memory for retained messages. Past it, new ones are delivered but not retained |
| `session_hours` | `24` | How long a session outlives its connection. MQTT 5 clients may ask for less |
| `max_keep_alive` | `0` | Longest keep-alive an MQTT 5 client may use, in seconds. 0 leaves it to them |
| `publish`, `subscribe` | everything | What clients without a login may do. See below |

## `[[user]]`: who may log in

| Setting | |
|---|---|
| `name` | |
| `password` | Plain text, `"${FROM_THE_ENVIRONMENT}"`, or a hash: `printf %s "the password" \| aorta passwd` |
| `publish` | Topic filters this user may publish to. Left out, it may publish anywhere |
| `subscribe` | Topic filters this user may subscribe to, or to parts of |

In rules, `{user}` stands for the name in the login and `{client}` for the client id. Give each device a login of its own, and it reaches only its own topics, even if someone steals that login:

```toml
[[user]]
name = "pump"
password = "pbkdf2:100000:..."
publish = ["devices/{user}/#"]
subscribe = ["devices/{user}/set"]
```

A whole fleet can share one login, with `{client}` in the rules. That keeps devices from getting in each other's way by mistake, but not a thief out: whoever has the login can connect as any client.

A client whose name contains `/`, `+` or `#` gets nothing from such a rule. As soon as there is one user, strangers are kept out, over MQTT and HTTP alike.

## `[http]` and `[coap]`: other ways in

| Setting | Default | |
|---|---|---|
| `listen` | off | Address and port, such as `"0.0.0.0:8080"` or `"0.0.0.0:5683"` |
| `listen_tls` | off | HTTP only: the same with TLS. Needs `[tls]` |
| `prefix` | `""` | Put in front of the path to make the topic |
| `origins` | `[]` | HTTP only: other web sites whose pages may use this gateway, such as `"https://app.example.com"`, or `"*"` |

`POST /plant/1` publishes the body on `plant/1`. HTTP also answers:

- `GET /`: the dashboard. When there are users, it asks for the login of one who may subscribe to everything.
- `GET /health`: `ok` or `degraded`, and which uplink or device is away or in trouble, and why. No login.
- `GET /metrics`: counters for Prometheus. No login.

Browsers can speak MQTT over a WebSocket at `/mqtt`. Pages from other sites are refused unless they are in `origins`, so that a web page cannot use a visitor's browser to reach the gateway on their network.

CoAP has no logins, so it cannot be combined with `anonymous = false`.

## `[tls]`: aorta's own certificate

| Setting | |
|---|---|
| `cert` | PEM file with the certificate, followed by its chain |
| `key` | PEM file with its private key, without a passphrase |
| `client_ca` | Optional. Clients must then present a certificate signed by one of the authorities in this file |

TLS 1.2 and 1.3 are accepted.

## `[[modbus]]`: devices to poll

| Setting | Default | |
|---|---|---|
| `name` | required | Letters, digits, `-` and `_` |
| `address` | | Host and port; the port is 502 if left out |
| `framing` | `"tcp"` | `"rtu"` for serial converters that pass RTU messages through |
| `serial` | | Instead of `address`: a serial line, such as `"/dev/ttyUSB0"` |
| `baud`, `parity`, `stop_bits` | `9600`, `"none"`, `1` | For `serial`. Parity is `none`, `odd` or `even` |
| `unit` | `1` | Unit id of the reads that do not have their own |
| `every_ms` | `1000` | Time between polls |
| `timeout_ms` | `2000` | |
| `topic` | `"modbus/<name>"` | Where the reading is published. With `{unit}` in it, each unit gets a reading of its own |
| `max_gap` | `0` | Unwanted registers to read along to save a request. Some devices refuse to |

Each value is a `[[modbus.read]]`:

| Setting | Default | |
|---|---|---|
| `name` | required | Its name in the JSON |
| `address` | required | From 0. A manual that says 40001 means holding register 0 |
| `table` | `"holding"` | `holding`, `input`, `coil` or `discrete` |
| `type` | `"u16"` | `bool`, `u16`, `i16`, `u32`, `i32`, `u64`, `i64`, `f32`, `f64` |
| `scale`, `offset` | `1`, `0` | The value is `raw * scale + offset` |
| `word_order` | `"big"` | `"little"` when the low word comes first |
| `bit` | `0` | Which bit of the register, for `bool` |
| `unit` | the device's | For several units on one line |
| `write` | `false` | Whether commands may change it |

### Writing

Publish the new values to the device's topic with `/set` at the end:

```sh
mosquitto_pub -t modbus/oven/set -m '{"setpoint": 180.5, "fan": true}'
```

The outcome comes back on `modbus/oven/set/result`, once every value is written:

```json
{"ok":false,"written":{"setpoint":true},"failed":{"fan":"it is busy"}}
```

Only values with `write = true` can be changed, and one that does not fit its register is refused, not rounded. Commands for a device that is away fail at once: carrying them out whenever it comes back could be dangerous. Retained commands are ignored for the same reason.

**Anyone who may publish to that topic can move the machine.** Set up `[[user]]` with `publish` rules before you turn `write` on.

## `[[opcua]]`

One OPC UA server. aorta subscribes, so values arrive when they change instead of being polled, and only what changed is in each reading.

```toml
[[opcua]]
name = "press"
url = "opc.tcp://192.168.1.20:4840"

[[opcua.read]]
name = "force"
node = "ns=2;s=Press.Force"

[[opcua.read]]
name = "speed"
node = "ns=2;i=1002"
write = true
```

| Key | Default | |
| --- | --- | --- |
| `name` | required | |
| `url` | required | `opc.tcp://host:port/path`; the port is 4840 if left out |
| `user`, `password` | | Log in with a user name |
| `security` | `"none"` | `"sign"` or `"encrypt"`, with the policy Basic256Sha256 |
| `server_fingerprint` | | SHA-256 of the server's certificate. Needed to sign or encrypt. Without either, it keeps aorta from sending the password in the clear |
| `cert`, `key` | made by aorta | PEM files with an RSA key, if you would rather bring your own |
| `every_ms` | `1000` | How often the server looks at the values and reports changes |
| `timeout_ms` | `10000` | How long to wait for an answer |
| `topic` | `"opcua/<name>"` | Where readings are published |

Each `[[opcua.read]]` has a `name`, a `node` id (`ns=2;s=...`, `i=...`, `g=...` or `b=...`) and maybe `write = true`. Writing works as it does [for Modbus](#writing), except that every value is answered by itself.

Structures read as `null`.

### A secure connection

Set `security = "encrypt"` and start aorta. Two parties have to recognize each other, once:

1. **aorta, the server.** aorta does not connect to a certificate nobody has looked at. The log shows its fingerprint; compare it with the one on the server, and put it in `server_fingerprint`.
2. **The server, aorta.** aorta makes a certificate on its first start and keeps it in `[spool] dir`. Many servers reject a client they do not know: give them `opcua-cert.der` from that folder, or approve it in their list of rejected certificates.

If the server gets a new certificate later, aorta stops and says so, since that is also what an impostor would look like.

## `[spool]`: the disk queue

| Setting | Default | |
|---|---|---|
| `dir` | none | Without it, readings wait in memory and a restart loses them |
| `max_mb` | `1024`, or `64` in memory | Per uplink. Past it, the oldest readings go first |
| `fsync` | `false` | Force every write to the device. Survives a power cut, not only a crash, and costs speed |

If the disk stops taking readings, because it is full for example, aorta keeps what is on it, holds up to 64 MB more in memory, and says so in the log and in `/health`. Those last ones do not survive a restart.

## `[[uplink]]`: where readings go

| Setting | Default | |
|---|---|---|
| `name` | required | |
| `url` | required | `mqtt://host[:port]` or `http://host[:port]/path`. With TLS: `mqtts://` or `https://` |
| `ca` | the system's | TLS: PEM file with the authorities to trust instead |
| `cert`, `key` | | TLS: PEM files with a client certificate, as AWS IoT wants |
| `format` | `"json"` | `json`, `thingsboard`, `influx` or `raw`. For `influx`, end the url with `precision=ns` |
| `batch` | 1 for JSON over MQTT, else 500 | Most readings per message. Above 1, JSON messages are arrays |
| `user`, `password` | | MQTT login or HTTP basic auth |
| `timeout` | `15` | Seconds without an answer before reconnecting |
| `qos` | `1` | MQTT: 0 or 1 |
| `window` | `64` | MQTT with `qos = 1`: messages sent and not confirmed yet. A cloud 50 ms away confirms at most `window` × 20 messages a second, so raise this or `batch` if you send more |
| `client_id` | `"aorta-<name>"` | MQTT |
| `mqtt_version` | `"3.1.1"` | or `"5"` |
| `keep_alive` | `30` | MQTT, in seconds |
| `commands` | `[]` | MQTT: topics to bring down, as `"cloud/filter -> local/topic"` |
| `headers` | `[]` | HTTP: extra headers, as `"Name: value"` |

There is no batching delay to set. Whatever piled up while the last message was on its way goes out together.

### When the cloud says no

| | |
|---|---|
| HTTP 400, 413, 414 and 422 | The batch is halved until the bad reading stands alone. That one is left out |
| The same for every reading | Then the readings are not the problem, but the route or the cloud. They all wait, and the log repeats what the cloud said |
| Any other HTTP error or a redirect | Nothing is lost. aorta waits, longer each time or as long as `Retry-After` says, and tries again |
| MQTT 5 "bad topic" and "bad payload format" | The message is left out |
| Any other MQTT 5 refusal, such as "over the quota" | aorta connects again after a while and repeats it |
| The connection ends over the same reading three times | aorta tries readings from further ahead. If the cloud takes one, and the first still ends the connection, twice, that one is left out. If not, the cloud is the problem, and nothing is lost. The cloud may see the ones it tried twice |

The log says when a reading is left out, and `/metrics` counts them in `aorta_uplink_rejected_total`.

## `[[route]]`: what goes where

| Setting | Default | |
|---|---|---|
| `from` | required | Topic filter, with `+` and `#` |
| `to` | required | Name of an uplink |
| `topic` | `"{topic}"` | Topic at the cloud. For HTTP, the path; empty means the one in `url` |
| `device` | the first `+` | Device name, such as `"{2}"` |
| `device_field` | | Take the device name from this field instead |
| `time_field` | | Take the time from this field: seconds, ms, µs or ns since 1970 |
| `fields` | all | Fields to keep: `"a"`, `"a.b"` or `"a.b as c"`. A reading that has none of them is not sent; the log says so once per route, and `/metrics` counts them |
| `value_name` | `"value"` | What to call a payload that is a bare value, such as `21.5` |
| `measurement` | `"readings"` | InfluxDB measurement |
| `on_change` | `false` | Send a reading only when one of its fields changed since the last one sent for that device |
| `deadband` | `0` | Numbers count as changed when they moved at least this much. Turns `on_change` on |
| `min_interval_ms` | `0` | Send at most one reading per device in this time, and skip the others |
| `max_interval_ms` | `0` | With `on_change`: send one after this long even if nothing changed, so that the cloud knows the device lives |

A field that always changes, such as a counter or a time, defeats `on_change`: leave it out with `fields`. Skipped readings still reach local subscribers.

Templates know `{1}`, `{2}`... for topic levels, `{topic}` and `{device}`. A payload that is an array makes one reading per element.

### Sparkplug B

Messages on `spBv1.0/...` are Sparkplug B, and routes see them as JSON. There is nothing to turn on:

```toml
[[route]]
from = "spBv1.0/+/DDATA/+/+"   # or spBv1.0/# for the births too
to = "cloud"
device = "{4}-{5}"             # edge node and device
fields = ["Motor/Speed as speed"]
```

Devices may send numbers instead of names once they have introduced themselves. If aorta started after that, it asks them to do so again (`Node Control/Rebirth`). Tables, templates and files read as `null`. Uplinks with `format = "raw"` get the original bytes.
