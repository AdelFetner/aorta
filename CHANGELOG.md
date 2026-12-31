# Changelog

Versions follow [semver](https://semver.org). While they carry `-alpha`, settings and formats may change from one to the next, and this file says how.

## Unreleased

**New:** a [Switchblade extension](extras/switchblade), to see a gateway and send commands to a machine from your keyboard.

## 0.1.0-alpha.1

The first release.

**In:** an MQTT broker (3.1, 3.1.1 and 5, over TCP, TLS and WebSockets), Modbus (TCP, RTU over TCP and serial lines, with writes), OPC UA (subscriptions, writes, signed and encrypted connections), Sparkplug B, CoAP and HTTP.

**Out:** MQTT 3.1.1 and 5 and HTTP, with or without TLS, as JSON, ThingsBoard, InfluxDB line protocol or the payload untouched. Batches that grow with the backlog.

**In between:** routes that pick, rename and reshape fields, and that can send only what changed. A queue on disk that survives crashes and outages. Users with rules and hashed passwords. Reloading without dropping anyone.

**Around it:** a dashboard, Prometheus metrics, `/health`, an installer with a systemd service, and files for x86-64 and 64-bit ARM Linux.

**Known limits**

- The Raspberry Pi build passes every test on an emulated Cortex-A53, and has not run on a real board yet.
- The AWS and Azure examples were written from the documentation and not tried against real accounts.
- OPC UA structures read as null, and only the policy Basic256Sha256 is supported.
