#!/usr/bin/env python3
"""End-to-end tests: the real binary, real sockets, a cloud that fails and a process that dies.

Needs only Python 3 and a built aorta: python3 tests/e2e.py [build/aorta] [name...]
"""
import json, os, signal, socket, struct, subprocess, sys, tempfile, threading, time
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

BIN = sys.argv[1] if len(sys.argv) > 1 else str(Path(__file__).parent.parent / "build/aorta")


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def until(what, timeout=10):
    end = time.time() + timeout
    while time.time() < end:
        if what():
            return True
        time.sleep(0.01)
    return False


def text(s):
    b = s.encode()
    return struct.pack(">H", len(b)) + b


def packet(head, body):
    out, n = bytearray([head]), len(body)
    while True:
        n, d = n >> 7, n & 127
        out.append(d | (128 if n else 0))
        if not n:
            return bytes(out) + body


def read_packet(f):
    h = f.read(1)
    if not h:
        return None
    n = shift = 0
    while True:
        c = f.read(1)
        if not c:
            return None
        n |= (c[0] & 127) << shift
        shift += 7
        if c[0] < 128:
            break
    body = f.read(n)
    return (h[0], body) if len(body) == n else None


class Client:
    """A small MQTT 3.1.1 client that keeps every message it hears."""

    def __init__(self, port, cid, clean=True):
        self.s = socket.create_connection(("127.0.0.1", port), timeout=5)
        self.s.settimeout(None)
        self.f = self.s.makefile("rb")
        self.heard, self.acked, self.pid = [], set(), 0
        self.s.sendall(packet(0x10, text("MQTT") + bytes([4, 2 if clean else 0, 0, 60]) + text(cid)))
        assert read_packet(self.f)[1][1] == 0
        threading.Thread(target=self.run, daemon=True).start()

    def run(self):
        try:
            while (p := read_packet(self.f)) is not None:
                h, b = p
                if h >> 4 == 3:
                    n = struct.unpack(">H", b[:2])[0]
                    rest = b[2 + n:]
                    if h & 6:
                        self.s.sendall(bytes([0x40, 2]) + rest[:2])
                        rest = rest[2:]
                    self.heard.append((b[2:2 + n].decode(), rest))
                elif h >> 4 in (4, 9):
                    self.acked.add(struct.unpack(">H", b[:2])[0])
        except (OSError, ValueError):
            pass

    def next(self):
        self.pid = self.pid % 65535 + 1
        return struct.pack(">H", self.pid)

    def publish(self, topic, payload, qos=0):
        body = payload if isinstance(payload, bytes) else payload.encode()
        self.s.sendall(packet(0x30 | qos << 1, text(topic) + (self.next() if qos else b"") + body))
        return self.pid

    def subscribe(self, topic, qos=1):
        self.s.sendall(packet(0x82, self.next() + text(topic) + bytes([qos])))
        assert until(lambda: self.pid in self.acked)

    def close(self):
        self.s.close()


class MqttCloud:
    """An MQTT server that keeps what it is sent and can vanish mid-sentence."""

    def __init__(self, port, ack=True):
        self.port, self.ack, self.got, self.conns = port, ack, [], []
        self.up()

    def up(self):
        self.l = socket.create_server(("127.0.0.1", self.port))
        threading.Thread(target=self.accept, args=(self.l,), daemon=True).start()

    def accept(self, l):
        try:
            while True:
                c, _ = l.accept()
                self.conns.append(c)
                threading.Thread(target=self.serve, args=(c,), daemon=True).start()
        except OSError:
            pass

    def serve(self, c):
        f = c.makefile("rb")
        try:
            while (p := read_packet(f)) is not None:
                h, b = p
                if h >> 4 == 1:
                    c.sendall(b"\x20\x02\x00\x00")
                elif h >> 4 == 3:
                    n = struct.unpack(">H", b[:2])[0]
                    rest = b[2 + n:]
                    if h & 6:
                        pid, rest = rest[:2], rest[2:]
                        self.got.append((b[2:2 + n].decode(), rest))
                        if self.ack:
                            c.sendall(b"\x40\x02" + pid)
                    else:
                        self.got.append((b[2:2 + n].decode(), rest))
                elif h >> 4 == 8:
                    c.sendall(b"\x90\x03" + b[:2] + b"\x01")
                elif h >> 4 == 12:
                    c.sendall(b"\xd0\x00")
        except (OSError, ValueError):
            pass

    def down(self):
        self.l.shutdown(socket.SHUT_RDWR)
        self.l.close()
        for c in self.conns:
            try:
                c.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            c.close()
        self.conns = []

    def seqs(self):
        out = []
        for _, b in list(self.got):
            j = json.loads(b)
            for r in j if isinstance(j, list) else [j]:
                out.append(r["values"]["seq"])
        return out


class Aorta:
    def __init__(self, tmp, config):
        self.port = free_port()
        self.file = Path(tmp) / "aorta.toml"
        self.file.write_text(f'[mqtt]\nlisten = "127.0.0.1:{self.port}"\n' + config)
        self.log = open(Path(tmp) / "log", "ab")
        self.start()

    def start(self):
        self.p = subprocess.Popen([BIN, str(self.file)], stderr=self.log)
        assert until(lambda: self.ready() or self.p.poll() is not None) and self.p.poll() is None, "aorta did not start"

    def ready(self):
        try:
            socket.create_connection(("127.0.0.1", self.port), timeout=1).close()
            return True
        except OSError:
            return False

    def stop(self, sig=signal.SIGTERM):
        if self.p.poll() is None:
            self.p.send_signal(sig)
        return self.p.wait(timeout=10)


def uplink(url, extra=""):
    return f'[[uplink]]\nname = "cloud"\nurl = "{url}"\n{extra}\n[[route]]\nfrom = "devices/+/telemetry"\nto = "cloud"\n'


def test_reshapes_and_forwards(tmp):
    cloud = MqttCloud(free_port())
    a = Aorta(tmp, uplink(f"mqtt://localhost:{cloud.port}") + 'topic = "up/{2}"\nfields = ["t as temperature"]\n')
    c = Client(a.port, "dev")
    c.publish("devices/pump/telemetry", '{"t": 21.50, "x": 1}', 1)
    assert until(lambda: cloud.got)
    topic, body = cloud.got[0]
    j = json.loads(body)
    assert topic == "up/pump" and j["device"] == "pump" and j["values"] == {"temperature": 21.5}
    assert abs(j["ts"] / 1000 - time.time()) < 5
    assert b"21.50" in body
    assert a.stop() == 0


def test_outage_then_everything_in_order(tmp):
    cloud = MqttCloud(free_port())
    a = Aorta(tmp, uplink(f"mqtt://127.0.0.1:{cloud.port}", "batch = 50"))
    c = Client(a.port, "dev")
    n = 0
    for phase in range(3):
        for _ in range(1000):
            c.publish("devices/d/telemetry", json.dumps({"seq": n}), 1)
            n += 1
            if phase == 1 and n == 1500:
                cloud.down()
        if phase == 1:
            time.sleep(0.5)
            cloud.up()
    assert until(lambda: set(cloud.seqs()) == set(range(n)), 20), len(set(cloud.seqs()))
    seen = list(dict.fromkeys(cloud.seqs()))
    assert seen == sorted(seen)
    a.stop()


def test_kill_9_loses_nothing_acknowledged(tmp):
    cloud = MqttCloud(free_port(), ack=False)
    cloud.down()
    a = Aorta(tmp, uplink(f"mqtt://127.0.0.1:{cloud.port}", "batch = 100") + f'[spool]\ndir = "{tmp}/q"\n')
    sent = {}
    for round_ in range(4):
        c = Client(a.port, "dev")

        def flood():
            try:
                for i in range(20000):
                    sent[(round_, c.publish("devices/d/telemetry", json.dumps({"seq": round_ * 100000 + i}), 1))] = round_ * 100000 + i
            except OSError:
                pass

        t = threading.Thread(target=flood)
        t.start()
        assert until(lambda: len(c.acked) > 500)
        a.stop(signal.SIGKILL)
        t.join()
        time.sleep(0.1)
        owed = {sent[(round_, p)] for p in list(c.acked) if (round_, p) in sent}
        sent[round_] = owed
        a.start()
    owed = set().union(*(sent[r] for r in range(4)))
    cloud.ack = True
    cloud.up()
    assert until(lambda: owed <= set(cloud.seqs()), 40), f"{len(owed - set(cloud.seqs()))} of {len(owed)} lost"
    a.stop()


def test_http_cloud(tmp):
    got, fail = [], [2]

    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            fail[0] -= 1
            if fail[0] >= 0:
                self.send_response(503)
            else:
                got.append((self.path, self.headers["Authorization"], body))
                self.send_response(204)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *_):
            pass

    s = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    a = Aorta(tmp, uplink(f"http://127.0.0.1:{s.server_port}/write?db=x", 'format = "influx"\nheaders = ["Authorization: Token abc"]'))
    c = Client(a.port, "dev")
    for i in range(200):
        c.publish("devices/d/telemetry", json.dumps({"seq": i}), 0)
    lines = lambda: [l for _, _, b in list(got) for l in b.decode().split("\n")]
    assert until(lambda: len(lines()) == 200), len(lines())
    assert got[0][:2] == ("/write?db=x", "Token abc")
    assert [l.split()[1] for l in lines()] == [f"seq={i}" for i in range(200)]
    a.stop()


def test_commands_come_down(tmp):
    cloud = MqttCloud(free_port())
    a = Aorta(tmp, uplink(f"mqtt://127.0.0.1:{cloud.port}", 'commands = ["cmd/+ -> devices/{2}/set"]'))
    c = Client(a.port, "dev")
    c.subscribe("devices/7/set")
    assert until(lambda: cloud.conns)
    time.sleep(0.2)
    cloud.conns[-1].sendall(packet(0x32, text("cmd/7") + b"\x00\x09on"))
    assert until(lambda: c.heard == [("devices/7/set", b"on")]), c.heard
    a.stop()


def test_stopping_delivers_what_is_queued(tmp):
    cloud = MqttCloud(free_port())
    a = Aorta(tmp, uplink(f"mqtt://127.0.0.1:{cloud.port}"))
    c = Client(a.port, "dev")
    for i in range(5000):
        pid = c.publish("devices/d/telemetry", json.dumps({"seq": i}), 1)
    assert until(lambda: pid in c.acked)
    assert a.stop() == 0
    assert cloud.seqs() == list(range(5000)), len(cloud.seqs())


def test_unresolvable_host_does_not_stall_devices(tmp):
    a = Aorta(tmp, uplink("mqtt://no-such-host.invalid"))
    c = Client(a.port, "dev")
    worst = 0
    end = time.time() + 2
    while time.time() < end:
        t = time.time()
        pid = c.publish("devices/d/telemetry", '{"seq":1}', 1)
        assert until(lambda: pid in c.acked)
        worst = max(worst, time.time() - t)
    assert worst < 0.5, worst
    a.stop()


if __name__ == "__main__":
    want = sys.argv[2:]
    tests = {k[5:]: v for k, v in list(globals().items()) if k.startswith("test_") and (not want or any(w in k for w in want))}

    def one(item):
        name, f = item
        with tempfile.TemporaryDirectory(prefix="aorta-") as tmp:
            t = time.time()
            try:
                f(tmp)
                return name, None, time.time() - t
            except Exception as e:
                import traceback
                return name, traceback.format_exc() + "--- aorta said:\n" + (Path(tmp) / "log").read_text()[-2000:], time.time() - t
            finally:
                subprocess.run(["pkill", "-9", "-f", f"^{BIN} {tmp}/"], check=False)

    bad = 0
    with ThreadPoolExecutor(4) as pool:
        for name, err, took in pool.map(one, tests.items()):
            print(("ok  " if err is None else "FAIL"), name, f"{took:.1f}s")
            if err:
                bad += 1
                print(err)
    print(f"{len(tests) - bad} of {len(tests)} passed")
    sys.exit(bad > 0)
