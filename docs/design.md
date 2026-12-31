# Design

## Everything is a topic

Each protocol is a way onto the same set of topics. A Modbus poll, a CoAP POST and an MQTT publish end up as the same thing: a topic and a payload. Routes and local subscribers do not know how a reading arrived, so a new protocol never touches them.

## State machines without sockets

The broker, the uplinks, the Modbus poller, HTTP and CoAP are plain values. They read from an `rx` buffer, write to a `tx` buffer and are told what time it is. Only `src/server.blood` knows about sockets.

This is what makes the hard cases testable: a packet cut at any byte, a session taken over while messages are in flight, a server that goes silent for exactly 15 seconds. None of those tests waits for anything.

## One turn of the loop

1. Read everything that is ready.
2. Let the state machines work. Readings go into the queues.
3. Write the queues to disk, with one write per queue.
4. Write to sockets: acknowledgements to devices, then readings to clouds.

Step 3 before step 4 is the durability promise: a device hears "got it" only once the reading is on disk. And since a turn handles everything that arrived together, a busy gateway makes fewer system calls per message, not more. That is why CPU per message falls from 5 µs at 1,000/s to 0.9 µs at 800,000/s.

## The disk queue

A log of segment files. Positions only grow. `next` is the first reading not sent yet and `acked` the first not confirmed, so losing the connection means going back to `acked`, and restarting means reading it from the `cursor` file.

Every reading has a CRC. A write cut short by a crash is noticed and cut off when the log is opened. If the cursor is lost, readings are sent twice rather than not at all: delivery is at least once.

When the cloud keeps up, most segments are deleted before the kernel writes them to storage, which spares SD cards.

## Batching without a timer

Other gateways ask for a flush interval, and it is always wrong: too long when it is quiet, too short when it is busy. aorta sends as soon as it can. While that message is on its way, whatever arrives piles up and goes out as the next one. Quiet means no delay, and busy means large batches.

## JSON is copied, not converted

A route walks the payload once and copies each value as the text it arrived in. Nothing becomes a floating-point number on the way, so `21.50` stays `21.50` and a 20-digit counter keeps its digits. It is also most of the speed.
