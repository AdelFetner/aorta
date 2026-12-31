# What aorta does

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
