# Benchmarks

aorta against four other open source gateways, all doing one job: take JSON from devices over MQTT, pick four fields, wrap them in a new object and send that to a cloud over MQTT.

Telegraf 1.41.0, Node-RED 5.0.12, eKuiper 2.4.5 and ThingsBoard IoT Gateway 3.8.7. They need a broker, so mosquitto runs in front of them and counts in their memory and CPU. Commercial gateways, such as Kepware or AWS Greengrass, were not tested.

One machine: four cores of a 2.1 GHz Xeon in a cloud VM. Each test ran three times. Tables show the middle run, except for losses, which are the worst of the three.

## What gets lost

Ten devices publish 1,000 readings a second at QoS 1 and note what was confirmed to them. The cloud goes away for 30 seconds. In the second test the gateway also gets a `kill -9` halfway, and starts again at once. When everything is quiet, whatever was confirmed and never reached the cloud is lost.

<!-- bench:loss -->
<!-- /bench -->

- The gateway dies, not mosquitto, which goes on holding readings for it. aorta is its own broker, so all of it dies.
- **Telegraf** confirms a reading to the broker only after the cloud took it, so there is nothing to lose. The broker in front does the waiting.
- **ThingsBoard Gateway** queues in SQLite, with its own setting for it.
- **eKuiper** has its disk cache and checkpoints on. Its log says that it drops pages of that cache after the restart; larger and smaller caches gave the same result.
- **Node-RED** has the nodes it comes with, and those drop what they cannot send. There are add-ons that queue.
- A crash is not a power cut. For that, aorta has `fsync = true`, which was off here.

## Memory

The most each one used during those tests, at 1,000 readings a second, with its usual buffers.

<!-- bench:ram -->
<!-- /bench -->

## Speed

Fifty devices, QoS 0, four seconds at each rate, gateway on two cores and load on the other two. Here the buffers of the others are as large as they need. "Keeps up" means that at least 90% comes out during the run and less than 1% is lost.

<!-- bench:speed -->
<!-- /bench -->

aorta stops where the load generator did. Few plants need this: 2,000 machines with ten values a second each are 20,000 readings. What it buys is a smaller computer, and a queue that empties fast after an outage.

## Interoperability

In the Eclipse Paho suite, aorta passes 10 of 10 tests for MQTT 3.1.1 and 26 of 27 for MQTT 5. In the last one it answers "not authorized" where the suite wants "unspecified error"; the standard allows both.

## Repeat it

See [bench/](../bench/).
