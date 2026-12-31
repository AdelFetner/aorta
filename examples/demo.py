#!/usr/bin/env python3
"""A small factory in one command: machines over MQTT, a PLC over Modbus, sensors over CoAP, and two
clouds, one of which goes away for a while every minute. Nothing leaves this computer.

    python3 examples/demo.py [path/to/aorta]      then open http://127.0.0.1:8080
"""
import json, math, random, shutil, socket, struct, subprocess, sys, tempfile, threading, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BIN = sys.argv[1] if len(sys.argv) > 1 else next((str(p) for p in (ROOT / "aorta", ROOT / "build/aorta") if p.is_file()), None) or shutil.which("aorta")
if not BIN:
    sys.exit("There is no aorta here yet. Build it with: blood build aorta.main -o aorta")
MQTT, WEB, COAP, PLC, CLOUD_A, CLOUD_B = 18830, 8080, 15683, 15020, 18831, 18832
SPEED = float(sys.argv[2]) if len(sys.argv) > 2 else 1.0

CONFIG = f"""
[mqtt]
listen = "127.0.0.1:{MQTT}"
[http]
listen = "127.0.0.1:{WEB}"
[coap]
listen = "127.0.0.1:{COAP}"
[[modbus]]
name = "boiler"
address = "127.0.0.1:{PLC}"
topic = "plant/boiler/state"
every_ms = 500
[[modbus.read]]
name = "temperature"
address = 0
type = "f32"
[[modbus.read]]
name = "pressure"
address = 2
scale = 0.01
[[modbus.read]]
name = "burner"
table = "coil"
address = 0
[[uplink]]
name = "analytics"
url = "mqtt://127.0.0.1:{CLOUD_A}"
batch = 200
[[uplink]]
name = "maintenance"
url = "mqtt://127.0.0.1:{CLOUD_B}"
batch = 200
[[route]]
from = "plant/+/state"
to = "analytics"
[[route]]
from = "plant/+/state"
to = "maintenance"
"""


def text(s):
    return struct.pack(">H", len(s.encode())) + s.encode()


def packet(head, body):
    out, n = bytearray([head]), len(body)
    while True:
        n, d = n >> 7, n & 127
        out.append(d | (128 if n else 0))
        if not n:
            return bytes(out) + body


def read_packet(f):
    h = f.read(1)
    n = shift = 0
    while h:
        c = f.read(1)
        if not c:
            break
        n |= (c[0] & 127) << shift
        shift += 7
        if c[0] < 128:
            return h[0], f.read(n)
    raise OSError("closed")


def cloud(port, away):
    """Accepts and confirms everything. With `away`, it disappears for 12 s of every 60."""
    while True:
        l = socket.create_server(("127.0.0.1", port))
        conns = []

        def serve(c):
            try:
                f = c.makefile("rb")
                while True:
                    h, b = read_packet(f)
                    if h >> 4 == 1:
                        c.sendall(b"\x20\x02\x00\x00")
                    elif h >> 4 == 3:
                        n = struct.unpack(">H", b[:2])[0]
                        c.sendall(b"\x40\x02" + b[2 + n:4 + n])
                    elif h >> 4 == 12:
                        c.sendall(b"\xd0\x00")
            except (OSError, ValueError):
                pass

        def accept():
            try:
                while True:
                    c, _ = l.accept()
                    conns.append(c)
                    threading.Thread(target=serve, args=(c,), daemon=True).start()
            except OSError:
                pass

        threading.Thread(target=accept, daemon=True).start()
        time.sleep(48 if away else 1e9)
        l.shutdown(socket.SHUT_RDWR)
        l.close()
        for c in conns:
            try:
                c.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            c.close()
        time.sleep(12)


def plc():
    l = socket.create_server(("127.0.0.1", PLC))
    while True:
        c, _ = l.accept()
        try:
            f = c.makefile("rb")
            while len(q := f.read(12)) == 12:
                tid, _, _, unit, fn, _, n = struct.unpack(">HHHBBHH", q)
                t = time.time()
                heat = 82 + 6 * math.sin(t / 9)
                if fn == 1:
                    data = bytes([math.cos(t / 9) > 0])
                else:
                    data = struct.pack(">fH", round(heat, 1), int(310 + 18 * math.sin(t / 9 - 0.6)))[: n * 2]
                c.sendall(struct.pack(">HHHBBB", tid, 0, len(data) + 3, unit, fn, len(data)) + data)
        except OSError:
            pass


def machine(name, hz, reading):
    s = socket.create_connection(("127.0.0.1", MQTT))
    s.sendall(packet(0x10, text("MQTT") + bytes([4, 2, 0, 0]) + text(name)))
    start = time.time() + random.random()
    while True:
        s.sendall(packet(0x30, text(f"plant/{name}/state") + json.dumps(reading(time.time() - start)).encode()))
        time.sleep(random.uniform(0.7, 1.3) / hz / SPEED)


def sensor():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.connect(("127.0.0.1", COAP))
    for mid in range(1 << 30):
        value = f"{4 + 0.6 * math.sin(mid / 7):.1f}".encode()
        path = b"".join(bytes([(0xB0 if i == 0 else 0) | len(p)]) + p for i, p in enumerate([b"store", b"fridge", b"door"]))
        s.send(b"\x50\x02" + struct.pack(">H", mid & 65535) + path + b"\xff" + value)
        time.sleep(1.1)


def wave(mid, swing, period, digits=1):
    phase = random.random() * 6
    return lambda t: round(mid + swing * math.sin(t / period + phase) + random.gauss(0, swing / 12), digits)


def main():
    machines = {
        "press-1": (6, {"force_kn": wave(410, 60, 3), "strokes": wave(42, 3, 11, 0)}),
        "press-2": (6, {"force_kn": wave(395, 55, 4), "strokes": wave(40, 3, 9, 0)}),
        "oven": (2, {"temperature": wave(224, 5, 12), "humidity": wave(11, 2, 8)}),
        "cooling-pump": (4, {"flow_lpm": wave(128, 14, 5), "vibration": wave(2.1, 0.5, 2, 2)}),
        "conveyor": (8, {"speed": wave(1.8, 0.2, 6, 2), "load": wave(61, 9, 4, 0)}),
        "robot-arm": (12, {"joint_c": wave(47, 4, 10), "cycle_s": wave(8.4, 0.6, 5, 2)}),
        "compressor": (3, {"pressure_bar": wave(7.2, 0.4, 7, 2), "power_kw": wave(18, 3, 5)}),
        "lift-gate": (1, {"open": lambda t: int(t / 7) % 3 == 0, "cycles": lambda t: 1200 + int(t / 7)}),
    }
    for args in ((CLOUD_A, False), (CLOUD_B, True)):
        threading.Thread(target=cloud, args=args, daemon=True).start()
    threading.Thread(target=plc, daemon=True).start()
    with tempfile.TemporaryDirectory(prefix="aorta-demo-") as tmp:
        config = Path(tmp) / "aorta.toml"
        config.write_text(CONFIG + f'[spool]\ndir = "{tmp}/queue"\n')
        p = subprocess.Popen([BIN, str(config)])
        time.sleep(0.5)
        for name, (hz, fields) in machines.items():
            read = lambda t, fields=fields: {k: f(t) for k, f in fields.items()}
            threading.Thread(target=machine, args=(name, hz, read), daemon=True).start()
        threading.Thread(target=sensor, daemon=True).start()
        print(f"\nOpen http://127.0.0.1:{WEB}   (Ctrl-C to stop)\n", flush=True)
        try:
            p.wait()
        except KeyboardInterrupt:
            p.terminate()
            p.wait()


main()
