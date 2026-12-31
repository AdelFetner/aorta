#!/usr/bin/env python3
"""End-to-end tests: the real binary, real sockets, a cloud that fails and a process that dies.

Needs only Python 3 and a built aorta: python3 tests/e2e.py [build/aorta] [name...]
"""
import asyncio, base64, hashlib, importlib.util, json, os, random, re, signal, socket, ssl, struct, subprocess, sys, tempfile, threading, time
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

BIN = sys.argv[1] if len(sys.argv) > 1 else str(Path(__file__).parent.parent / "build/aorta")


handed_out = set()


def free_port():
    """A port nobody listens on, below the range the system uses for outgoing connections."""
    while True:
        port = random.randrange(20000, 32000)
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", port))
            except OSError:
                continue
        if port not in handed_out:
            handed_out.add(port)
            return port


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

    def __init__(self, port, cid, clean=True, wrap=None):
        self.s = socket.create_connection(("127.0.0.1", port), timeout=5)
        if wrap:
            self.s = wrap(self.s)
        self.s.settimeout(None)
        self.f = self.s.makefile("rb")
        self.heard, self.acked, self.pid, self.gone = [], set(), 0, False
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
        self.gone = True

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

    def __init__(self, port, ack=True, wrap=None):
        self.port, self.ack, self.got, self.conns, self.wrap = port, ack, [], [], wrap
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
        try:
            if self.wrap:
                c = self.wrap(c)
            f = c.makefile("rb")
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
        self.heard_from = Path(self.log.name).stat().st_size
        self.p = subprocess.Popen([BIN, str(self.file)], stderr=self.log)
        assert until(lambda: self.ready() or self.p.poll() is not None) and self.p.poll() is None, "aorta did not start"

    def ready(self):
        """Whether it has said that it listens on everything it was told to."""
        said = Path(self.log.name).read_bytes()[self.heard_from:]
        return said.count(b" on 127.0.0.1:") >= len(re.findall(r"^listen", self.file.read_text(), re.M))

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


def test_only_changes_go_up(tmp):
    cloud = MqttCloud(free_port())
    a = Aorta(tmp, uplink(f"mqtt://127.0.0.1:{cloud.port}") + 'topic = "{device}"\nfields = ["t", "on"]\ndeadband = 0.5\nmax_interval_ms = 1500\n')
    c = Client(a.port, "dev")
    c.subscribe("devices/#")
    t0 = time.time()
    for i in range(40):
        for d in "ab":
            c.publish(f"devices/{d}/telemetry", json.dumps({"t": 20 + (i % 3) / 10 + (i > 20 and d == "b"), "on": True, "n": i}), 1)
        time.sleep(0.02)
    sent = lambda: [(t, json.loads(b)["values"]["t"]) for t, b in cloud.got]
    assert until(lambda: len(sent()) >= 3) and time.time() - t0 < 1.4
    assert sorted(sent()) == [("a", 20.0), ("b", 20.0), ("b", 21.0)], sent()
    # Local subscribers get everything.
    assert until(lambda: len(c.heard) == 80)
    # Silence is broken once in a while.
    time.sleep(max(0, t0 + 1.7 - time.time()))
    c.publish("devices/a/telemetry", '{"t": 20, "on": true}', 1)
    assert until(lambda: len(sent()) == 4)
    a.stop()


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


def crc16(b):
    c = 0xFFFF
    for x in b:
        c ^= x
        for _ in range(8):
            c = c >> 1 ^ 0xA001 if c & 1 else c >> 1
    return struct.pack("<H", c)


class Plc:
    """Modbus devices with 200 holding registers each, and coils that alternate until written."""

    def __init__(self, units=None):
        self.units, self.banks, self.coils, self.asked = units, {}, {}, []

    def regs(self, unit=7):
        return self.banks.setdefault(unit, [0] * 200)

    def answer(self, unit, pdu):
        """The answer to one request, or nothing from a unit that is not there."""
        if self.units and unit not in self.units:
            return None
        fn, at, n = struct.unpack(">BHH", pdu[:5])
        self.asked.append((unit, fn, at, n))
        regs = self.regs(unit)
        if fn == 1:
            bits = [self.coils.get(at + i, (at + i) % 2) for i in range(n)]
            data = bytes(sum(b << j for j, b in enumerate(bits[i:i + 8])) for i in range(0, n, 8))
        elif fn == 5:
            self.coils[at] = n >> 15
            return pdu[:5]
        elif at + (n if fn != 6 else 1) > 200:
            return bytes([fn | 0x80, 2])
        elif fn == 6:
            regs[at] = n
            return pdu[:5]
        elif fn == 16:
            regs[at:at + n] = struct.unpack(f">{n}H", pdu[6:])
            return pdu[:5]
        else:
            data = struct.pack(f">{n}H", *regs[at:at + n])
        return bytes([fn, len(data)]) + data

    def listen(self):
        l = socket.create_server(("127.0.0.1", 0))

        def accept():
            while True:
                c, _ = l.accept()
                c.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                threading.Thread(target=self.serve, args=(c,), daemon=True).start()

        threading.Thread(target=accept, daemon=True).start()
        return l.getsockname()[1]

    def serve(self, c):
        f = c.makefile("rb")
        while len(h := f.read(7)) == 7:
            tid, _, n, unit = struct.unpack(">HHHB", h)
            pdu = self.answer(unit, f.read(n - 1))
            out = struct.pack(">HHHB", tid, 0, len(pdu) + 1, unit) + pdu
            # Real devices answer in dribs and drabs.
            c.sendall(out[:5])
            time.sleep(0.005)
            c.sendall(out[5:])

    def serve_line(self, fd):
        """RTU on a serial line that echoes, as cheap adapters do, with noise before every answer."""
        buf = b""
        while True:
            try:
                buf += os.read(fd, 256)
            except OSError:
                return
            size = 9 + buf[6] if len(buf) > 6 and buf[1] == 16 else 8
            if len(buf) < size:
                continue
            q, buf = buf[:size], buf[size:]
            assert crc16(q[:-2]) == q[-2:], q
            os.write(fd, q + b"\x00\xff\x13")
            if (pdu := self.answer(q[0], q[1:-2])) is not None:
                out = bytes([q[0]]) + pdu
                out += crc16(out)
                os.write(fd, out[:3])
                time.sleep(0.003)
                os.write(fd, out[3:])


def test_modbus(tmp):
    plc, cloud = Plc(), MqttCloud(free_port())
    port = plc.listen()
    plc.regs()[10:12] = struct.unpack(">2H", struct.pack(">f", 21.3))
    plc.regs()[12] = 65535 - 14
    a = Aorta(tmp, f'''
[[modbus]]
name = "boiler"
address = "127.0.0.1:{port}"
unit = 7
every_ms = 100
[[modbus.read]]
name = "temperature"
address = 10
type = "f32"
[[modbus.read]]
name = "pressure"
address = 12
type = "i16"
scale = 0.1
[[modbus.read]]
name = "pump"
table = "coil"
address = 3
[[modbus.read]]
name = "missing"
address = 500
[[uplink]]
name = "cloud"
url = "mqtt://127.0.0.1:{cloud.port}"
[[route]]
from = "modbus/+"
to = "cloud"
''')
    c = Client(a.port, "local")
    c.subscribe("modbus/boiler")
    assert until(lambda: len(c.heard) > 5 and len(cloud.got) > 5)
    assert json.loads(c.heard[-1][1]) == {"temperature": 21.3, "pressure": -1.5, "pump": True}
    assert json.loads(cloud.got[-1][1])["device"] == "boiler"
    assert set(plc.asked) == {(7, 1, 3, 1), (7, 3, 10, 3), (7, 3, 500, 1)}
    n = len(c.heard)
    time.sleep(1)
    # Ten a second, and no bursts. A busy computer may miss a few.
    assert 5 <= len(c.heard) - n <= 11, len(c.heard) - n
    a.stop()


def test_modbus_commands(tmp):
    plc = Plc()
    a = Aorta(tmp, f'''
[[modbus]]
name = "oven"
address = "127.0.0.1:{plc.listen()}"
unit = 7
every_ms = 200
[[modbus.read]]
name = "setpoint"
address = 4
type = "f32"
write = true
[[modbus.read]]
name = "fan"
table = "coil"
address = 2
write = true
[[modbus.read]]
name = "serial_number"
address = 0
''')
    c = Client(a.port, "panel")
    c.subscribe("modbus/oven/#")
    assert until(lambda: c.heard)
    c.publish("modbus/oven/set", '{"setpoint": 180.5, "fan": true}', 1)
    done = lambda: [json.loads(b) for t, b in c.heard if t == "modbus/oven/set/result"]
    assert until(done)
    assert done()[0] == {"ok": True, "written": {"setpoint": True, "fan": True}, "failed": {}}
    assert struct.unpack(">f", struct.pack(">2H", *plc.regs()[4:6]))[0] == 180.5
    assert until(lambda: json.loads(c.heard[-1][1]) == {"fan": True, "setpoint": 180.5, "serial_number": 0}), c.heard[-1]
    c.publish("modbus/oven/set", '{"serial_number": 1}', 1)
    assert until(lambda: len(done()) == 2) and not done()[1]["ok"]
    assert plc.regs()[0] == 0
    a.stop()


def test_modbus_serial_line(tmp):
    import pty
    here, there = pty.openpty()
    plc = Plc(units=[1, 3])
    plc.regs(1)[0], plc.regs(3)[0] = 11, 33
    threading.Thread(target=plc.serve_line, args=(here,), daemon=True).start()
    a = Aorta(tmp, f'''
[[modbus]]
name = "meters"
serial = "{os.ttyname(there)}"
baud = 115200
parity = "even"
every_ms = 300
timeout_ms = 60
topic = "meter/{{unit}}"
''' + "".join(f'[[modbus.read]]\nname = "kwh"\nunit = {u}\naddress = 0\ntype = "u32"\nword_order = "little"\nwrite = true\n' for u in (1, 2, 3)))
    c = Client(a.port, "panel")
    c.subscribe("meter/#")
    # Unit 2 is not there, and the others do not mind.
    assert until(lambda: len(c.heard) >= 6), c.heard
    assert {t: json.loads(b) for t, b in c.heard} == {"meter/1": {"kwh": 11}, "meter/3": {"kwh": 33}}
    c.publish("meter/3/set", '{"kwh": 65537}', 1)
    assert until(lambda: plc.regs(3)[:2] == [1, 1]), plc.regs(3)[:2]
    assert plc.regs(1)[:2] == [11, 0]
    a.stop()


class OpcServer:
    """The reference Python OPC UA server, on a loop of its own."""

    def __init__(self, port, users=None, secure=None):
        """`secure` is a folder for its certificate, and leaves encrypted connections as the only kind."""
        self.port, self.users, self.secure, self.loop = port, users, secure, asyncio.new_event_loop()
        threading.Thread(target=self.loop.run_forever, daemon=True).start()
        self.do(self.up())

    def do(self, work):
        return asyncio.run_coroutine_threadsafe(work, self.loop).result(20)

    async def up(self):
        import asyncua
        from asyncua.server.user_managers import UserManager
        from asyncua.crypto.permission_rules import User, UserRole
        users = self.users

        class Logins(UserManager):
            def get_user(self, iserver, username=None, password=None, certificate=None):
                return User(role=UserRole.User) if not users or users.get(username) == password else None

        s = self.s = asyncua.Server(user_manager=Logins())
        await s.init()
        s.set_endpoint(f"opc.tcp://127.0.0.1:{self.port}/plant")
        s.set_security_policy([asyncua.ua.SecurityPolicyType.NoSecurity])
        if self.secure:
            pem, key = f"{self.secure}/ua.pem", f"{self.secure}/ua.key.pem"
            if not os.path.exists(pem):
                subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:3072", "-nodes", "-keyout", key, "-out", pem, "-days", "9", "-subj", "/CN=plant",
                                "-addext", "subjectAltName=URI:urn:freeopcua:python:server"], check=True, capture_output=True)
            await s.load_certificate(pem)
            await s.load_private_key(key)
            self.fingerprint = subprocess.run(["openssl", "x509", "-in", pem, "-noout", "-fingerprint", "-sha256"], check=True, capture_output=True).stdout.decode().split("=")[1].strip()
            s.set_security_policy([asyncua.ua.SecurityPolicyType.Basic256Sha256_SignAndEncrypt, asyncua.ua.SecurityPolicyType.Basic256Sha256_Sign])
        ns = await s.register_namespace("urn:plant")
        oven = await s.nodes.objects.add_object(ns, "Oven")
        T = asyncua.ua.VariantType
        self.nodes = {}
        for name, value, kind in [("Temp", 21.5, T.Double), ("Count", 7, T.UInt16), ("Label", 'a "b"', T.String), ("Fixed", 1, T.Int32)]:
            self.nodes[name] = n = await oven.add_variable_with_id(asyncua.ua.NodeId(f"Oven.{name}", ns), asyncua.ua.QualifiedName(name, ns), asyncua.ua.Variant(value, kind))
            if name != "Fixed":
                await n.set_writable()
        self.ns = ns
        await s.start()

    def set(self, name, value, kind="Double"):
        import asyncua
        self.do(self.nodes[name].write_value(value, getattr(asyncua.ua.VariantType, kind)))

    def get(self, name):
        return self.do(self.nodes[name].read_value())

    def stop(self):
        self.do(self.s.stop())


    def add(self, name, value):
        """A node that was not there from the start."""
        import asyncua

        async def go():
            await self.s.nodes.objects.add_variable_with_id(asyncua.ua.NodeId(f"Oven.{name}", self.ns), asyncua.ua.QualifiedName(name, self.ns), asyncua.ua.Variant(value, asyncua.ua.VariantType.Int64))
        self.do(go())


def opc_conf(port, extra=""):
    reads = "".join(f'[[opcua.read]]\nname = "{n.lower()}"\nnode = "ns=2;s=Oven.{n}"\nwrite = true\n' for n in ("Temp", "Count", "Label", "Fixed", "Nope"))
    return f'''
[[opcua]]
name = "oven"
url = "opc.tcp://127.0.0.1:{port}/plant"
every_ms = 100
timeout_ms = 3000
{extra}
{reads}'''


def test_opcua(tmp):
    if not importlib.util.find_spec("asyncua"):
        return "skipped, for want of pip install asyncua"
    port = free_port()
    s = OpcServer(port)
    assert s.ns == 2
    a = Aorta(tmp, opc_conf(port))
    c = Client(a.port, "panel")
    c.subscribe("opcua/oven/#")
    s.set("Temp", 99.25)
    now = lambda: [json.loads(b) for t, b in c.heard if t == "opcua/oven"]
    assert until(lambda: now() and now()[-1].get("temp") == 99.25), c.heard
    done = lambda: [json.loads(b) for t, b in c.heard if t.endswith("/result")]
    c.publish("opcua/oven/set", '{"temp": 5, "count": 300, "label": "ok"}', 1)
    assert until(lambda: len(done()) == 3), c.heard
    assert all(d["ok"] for d in done()), done()
    assert (s.get("Temp"), s.get("Count"), s.get("Label")) == (5.0, 300, "ok")
    c.publish("opcua/oven/set", '{"count": 70000}', 1)
    c.publish("opcua/oven/set", '{"fixed": 2}', 1)
    assert until(lambda: len(done()) == 5) and not done()[3]["ok"] and not done()[4]["ok"], done()
    assert s.get("Fixed") == 1
    assert "cannot watch nope: there is no such node" in (Path(tmp) / "log").read_text()
    # The server goes away and comes back.
    s.stop()
    n = len(now())
    s2 = OpcServer(port)
    assert until(lambda: len(now()) > n, 15), c.heard[-3:]
    a.stop()
    s2.stop()


def test_opcua_node_that_comes_later(tmp):
    if not importlib.util.find_spec("asyncua"):
        return "skipped, for want of pip install asyncua"
    port = free_port()
    s = OpcServer(port)
    web = free_port()
    a = Aorta(tmp, f'''[http]
listen = "127.0.0.1:{web}"
{opc_conf(port)}''')
    c = Client(a.port, "local")
    c.subscribe("opcua/oven")
    assert until(lambda: b"cannot watch nope" in http(web, "GET", "/health")[1].encode())
    s.add("Nope", 42)
    assert until(lambda: any(json.loads(m).get("nope") == 42 for _, m in c.heard), 15)
    # The error goes with it, and the other nodes are still watched.
    assert "cannot watch" not in http(web, "GET", "/health")[1]
    s.set("Temp", 99.0)
    assert until(lambda: any(json.loads(m).get("temp") == 99.0 for _, m in c.heard))
    a.stop()
    s.stop()


def test_opcua_login(tmp):
    if not importlib.util.find_spec("asyncua"):
        return "skipped, for want of pip install asyncua"
    port = free_port()
    s = OpcServer(port, {"aorta": "secret"})
    a = Aorta(tmp, opc_conf(port, 'user = "aorta"\npassword = "wrong"'))
    log = lambda: (Path(tmp) / "log").read_text()
    assert until(lambda: "login" in log()) and "is up" not in log()
    a.file.write_text(a.file.read_text().replace("wrong", "secret"))
    a.p.send_signal(signal.SIGHUP)
    assert until(lambda: "is up" in log())
    a.stop()
    s.stop()


def test_opcua_encrypted(tmp):
    if not importlib.util.find_spec("asyncua"):
        return "skipped, for want of pip install asyncua"
    port = free_port()
    s = OpcServer(port, {"aorta": "secret"}, secure=tmp)
    log = lambda: (Path(tmp) / "log").read_text()
    login = f'user = "aorta"\npassword = "secret"\n'
    a = Aorta(tmp, f'[spool]\ndir = "{tmp}/q"\n' + opc_conf(port, login))
    assert until(lambda: "only accepts signed or encrypted" in log()), log()

    def retry(text):
        a.file.write_text(re.sub(r"(?s)password.*?\n\n", login.split("\n")[1] + "\n" + text + "\n\n", a.file.read_text(), count=1))
        a.p.send_signal(signal.SIGHUP)

    # It does not trust a certificate that nobody has looked at, and says which one it is.
    retry('security = "encrypt"')
    assert until(lambda: "is this the right server?" in log()), log()
    said = re.search(r'server_fingerprint = "(\w+)"', log())[1]
    assert said.upper() == s.fingerprint.replace(":", "")
    retry(f'security = "encrypt"\nserver_fingerprint = "{"0" * 64}"')
    assert until(lambda: "another server" in log()), log()
    assert "is up" not in log()
    for mode in ("encrypt", "sign"):
        retry(f'security = "{mode}"\nserver_fingerprint = "{s.fingerprint}"')
        c = Client(a.port, "panel")
        c.subscribe("opcua/oven/#")
        value = 40.5 if mode == "sign" else 99.25
        s.set("Temp", value)
        assert until(lambda: any(json.loads(b).get("temp") == value for t, b in c.heard if t == "opcua/oven")), (mode, c.heard, log())
        c.publish("opcua/oven/set", json.dumps({"label": mode}), 1)
        assert until(lambda: s.get("Label") == mode), c.heard
    assert os.stat(f"{tmp}/q/opcua.pem").st_mode & 0o777 == 0o600 and os.path.exists(f"{tmp}/q/opcua-cert.der")
    a.stop()
    s.stop()


def test_sparkplug(tmp):
    if not importlib.util.find_spec("pysparkplug"):
        return "skipped, for want of pip install pysparkplug"
    import pysparkplug as sp
    cloud = MqttCloud(free_port())
    a = Aorta(tmp, f'[[uplink]]\nname = "cloud"\nurl = "mqtt://127.0.0.1:{cloud.port}"\n[[route]]\nfrom = "spBv1.0/+/DDATA/+/+"\nto = "cloud"\ntopic = "{{device}}"\ndevice = "{{4}}-{{5}}"\n')
    c = Client(a.port, "node")
    T = sp.DataType
    m = lambda name, kind, value, alias=None: sp.Metric(timestamp=1767225600123, name=name, datatype=kind, value=value, alias=alias)

    def send(kind, payload, tail=""):
        c.publish(f"spBv1.0/plant/{kind}/edge{tail}", payload.encode(), 1)

    def readings():
        return [(t, json.loads(b)) for t, b in cloud.got]

    c.subscribe("spBv1.0/plant/NCMD/edge")
    data = lambda *ms: sp.DData(timestamp=1767225600456, seq=1, metrics=ms)
    # Numbers whose names nobody sent yet: aorta asks for them.
    send("DDATA", data(sp.Metric(timestamp=1, name=None, datatype=T.FLOAT, value=1.5, alias=7)), "/pump")
    assert until(lambda: c.heard)
    asked = sp.NCmd.decode(c.heard[0][1])
    assert [(x.name, x.value) for x in asked.metrics] == [("Node Control/Rebirth", True)]
    born = [m("Motor/Speed", T.FLOAT, 1.5, 7), m("Level", T.INT16, -12, 8), m("Total", T.UINT64, 2**63 + 5, 9), m("Label", T.STRING, 'a "b"', 10), m("On", T.BOOLEAN, True, 11)]
    send("DBIRTH", sp.DBirth(timestamp=1767225600123, seq=0, metrics=born), "/pump")
    send("DDATA", data(*[sp.Metric(timestamp=1, name=None, datatype=x.datatype, value=x.value, alias=x.alias) for x in born]), "/pump")
    assert until(lambda: readings())
    topic, got = readings()[0]
    assert topic == "edge-pump" and got["ts"] == 1767225600456, got
    assert got["values"] == {"Motor/Speed": 1.5, "Level": -12, "Total": 2**63 + 5, "Label": 'a "b"', "On": True}, got
    a.stop()


def http(port, method, path, body=None, headers={}):
    import http.client
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    c.request(method, path, body, headers)
    r = c.getresponse()
    return r.status, r.read().decode()


def test_http_and_coap_ingest(tmp):
    web, udp = free_port(), free_port()
    a = Aorta(tmp, f'[http]\nlisten = "127.0.0.1:{web}"\nprefix = "web/"\n[coap]\nlisten = "127.0.0.1:{udp}"\n')
    c = Client(a.port, "local")
    c.subscribe("#")
    assert http(web, "POST", "/plant/1", b"21") == (204, "")
    assert http(web, "PUT", "/a%20b", b"x")[0] == 204
    assert http(web, "POST", "/a/%23", b"x")[0] == 400
    assert http(web, "GET", "/nope")[0] == 404 and http(web, "DELETE", "/x")[0] == 405
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.settimeout(3)
    s.connect(("127.0.0.1", udp))
    for _ in range(2):  # the second is a retransmission
        s.send(b"\x41\x02\x00\x07T\xb1t\xff5")
        assert s.recv(100) == b"\x61\x44\x00\x07T"
    assert until(lambda: len(c.heard) >= 3)
    time.sleep(0.1)
    assert c.heard == [("web/plant/1", b"21"), ("web/a b", b"x"), ("t", b"5")], c.heard
    status, body = http(web, "GET", "/health")
    assert status == 200 and json.loads(body) == {"status": "ok", "uplinks": [], "machines": []}
    status, body = http(web, "GET", "/metrics")
    m = dict(l.rsplit(" ", 1) for l in body.splitlines() if not l.startswith("#"))
    assert m["aorta_messages_received_total"] == "3" and m["aorta_connections"] == "1" and m["aorta_coap_messages_total"] == "2"
    a.stop()


def test_logins(tmp):
    web = free_port()
    a = Aorta(tmp, f'[http]\nlisten = "127.0.0.1:{web}"\n[[user]]\nname = "u"\npassword = "p:w"\n')
    import base64
    basic = lambda x: {"Authorization": "Basic " + base64.b64encode(x.encode()).decode()}
    assert http(web, "POST", "/t", b"1")[0] == 401
    assert http(web, "POST", "/t", b"1", basic("u:nope"))[0] == 401
    assert http(web, "POST", "/t", b"1", basic("u:p:w"))[0] == 204
    try:
        Client(a.port, "x")
        assert False, "let a stranger in"
    except AssertionError as e:
        assert "stranger" not in str(e)
    a.stop()


def certificates(tmp):
    """A CA, and certificates it signed for localhost: one for servers, one for clients."""
    def run(*a):
        subprocess.run(["openssl", *a], cwd=tmp, check=True, capture_output=True)
    ec = ["-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes"]
    run("req", "-x509", *ec, "-keyout", "ca.key", "-out", "ca.crt", "-days", "2", "-subj", "/CN=test-ca", "-addext", "keyUsage=critical,keyCertSign")
    (Path(tmp) / "ext").write_text("subjectAltName=DNS:localhost,IP:127.0.0.1\n")
    for n in ("server", "client"):
        run("req", *ec, "-keyout", f"{n}.key", "-out", f"{n}.csr", "-subj", f"/CN={n}")
        run("x509", "-req", "-in", f"{n}.csr", "-CA", "ca.crt", "-CAkey", "ca.key", "-CAcreateserial", "-days", "2", "-extfile", "ext", "-out", f"{n}.crt")
    return lambda name: str(Path(tmp) / name)


def test_tls_devices(tmp):
    at, tls, web = certificates(tmp), free_port(), free_port()
    a = Aorta(tmp, f'listen_tls = "127.0.0.1:{tls}"\n[http]\nlisten_tls = "127.0.0.1:{web}"\n[tls]\ncert = "{at("server.crt")}"\nkey = "{at("server.key")}"\n')
    for version in (ssl.TLSVersion.TLSv1_2, ssl.TLSVersion.TLSv1_3):
        ctx = ssl.create_default_context(cafile=at("ca.crt"))
        ctx.minimum_version = ctx.maximum_version = version
        c = Client(tls, f"dev-{version}", wrap=lambda s: ctx.wrap_socket(s, server_hostname="localhost"))
        c.subscribe("t")
        big = os.urandom(300_000)
        c.publish("t", big, 1)
        assert until(lambda: c.heard == [("t", big)])
    import http.client
    h = http.client.HTTPSConnection("localhost", web, timeout=5, context=ctx)
    h.request("POST", "/t", b"over https")
    assert h.getresponse().status == 204
    assert until(lambda: c.heard[-1] == ("t", b"over https"))
    # Someone who does not speak TLS gets nowhere, and bothers nobody.
    s = socket.create_connection(("127.0.0.1", tls))
    s.sendall(packet(0x10, text("MQTT") + bytes([4, 2, 0, 60]) + text("x")))
    s.settimeout(5)
    assert b"\x20\x02" not in s.recv(100)
    c.publish("t", b"still here", 1)
    assert until(lambda: c.heard[-1] == ("t", b"still here"))
    a.stop()


def test_client_certificates(tmp):
    at, tls = certificates(tmp), free_port()
    a = Aorta(tmp, f'listen_tls = "127.0.0.1:{tls}"\n[tls]\ncert = "{at("server.crt")}"\nkey = "{at("server.key")}"\nclient_ca = "{at("ca.crt")}"\n')
    ctx = ssl.create_default_context(cafile=at("ca.crt"))
    wrap = lambda s: ctx.wrap_socket(s, server_hostname="localhost")
    try:
        Client(tls, "nobody", wrap=wrap)
        raise RuntimeError("let in without a certificate")
    except (OSError, TypeError):
        pass
    ctx.load_cert_chain(at("client.crt"), at("client.key"))
    c = Client(tls, "known", wrap=wrap)
    pid = c.publish("t", "1", 1)
    assert until(lambda: pid in c.acked)
    a.stop()


def test_https_cloud(tmp):
    certificates(tmp)
    got = []

    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_POST(self):
            got.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(204)
            self.end_headers()

        def log_message(self, *_):
            pass

    s = ThreadingHTTPServer(("127.0.0.1", 0), H)
    s.handle_error = lambda *_: None
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(f"{tmp}/server.crt", f"{tmp}/server.key")
    s.socket = ctx.wrap_socket(s.socket, server_side=True)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    log = lambda: (Path(tmp) / "log").read_text()
    url = f"https://localhost:{s.server_port}/in"
    a = Aorta(tmp, uplink(url))
    c = Client(a.port, "dev")
    c.publish("devices/d/telemetry", '{"seq": 1}', 1)
    # Nobody vouches for this certificate.
    assert until(lambda: "certificate" in log()) and "is up" not in log(), log()
    a.file.write_text(a.file.read_text().replace(f'url = "{url}"', f'url = "{url}"\nca = "{tmp}/ca.crt"'))
    a.p.send_signal(signal.SIGHUP)
    assert until(lambda: got), log()
    assert got[0][0]["values"] == {"seq": 1} and "is up" in log()
    a.stop()


def test_tls_cloud(tmp):
    at = certificates(tmp)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(at("server.crt"), at("server.key"))
    ctx.load_verify_locations(at("ca.crt"))
    ctx.verify_mode = ssl.CERT_REQUIRED
    cloud = MqttCloud(free_port(), wrap=lambda c: ctx.wrap_socket(c, server_side=True))
    files = f'ca = "{at("ca.crt")}"\ncert = "{at("client.crt")}"\nkey = "{at("client.key")}"\nbatch = 100'
    a = Aorta(tmp, uplink(f"mqtts://localhost:{cloud.port}", files))
    c = Client(a.port, "dev")
    for i in range(5000):
        c.publish("devices/d/telemetry", json.dumps({"seq": i}), 1)
    assert until(lambda: len(cloud.seqs()) == 5000), len(cloud.seqs())
    assert cloud.seqs() == list(range(5000))
    a.stop()
    # Without our CA the certificate means nothing, and the operator is told.
    b = Aorta(tmp, uplink(f"mqtts://localhost:{cloud.port}"))
    log = Path(tmp) / "log"
    assert until(lambda: "certificate problem" in log.read_text()), log.read_text()
    b.stop()


class WebSocket:
    """Enough of a socket for Client, spoken in WebSocket frames."""

    def __init__(self, s, port, origin=None):
        self.s, self.buf = s, b""
        s.sendall((f"GET /mqtt HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                   f"Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\nSec-WebSocket-Version: 13\r\nSec-WebSocket-Protocol: mqtt\r\n"
                   + (f"Origin: {origin}\r\n" if origin else "") + "\r\n").encode())
        self.f = s.makefile("rb")
        head = b""
        while not head.endswith(b"\r\n\r\n"):
            line = self.f.readline()
            head += line
            if not line:
                break
        self.head = head.decode()

    def settimeout(self, _):
        self.s.settimeout(None)

    def sendall(self, b):
        key = os.urandom(4)
        # One byte per frame at first, which is legal and unkind.
        parts = [b[:1], b[1:]] if len(b) > 1 else [b]
        for p in parts:
            head = bytes([0x82, 0x80 | len(p)]) if len(p) < 126 else bytes([0x82, 0xFE]) + struct.pack(">H", len(p))
            self.s.sendall(head + key + bytes(c ^ key[i % 4] for i, c in enumerate(p)))

    def makefile(self, _):
        return self

    def read(self, n):
        while len(self.buf) < n:
            h = self.f.read(2)
            if len(h) < 2 or h[0] & 15 == 8:
                return b""
            size = h[1] if h[1] < 126 else struct.unpack(">H", self.f.read(2))[0] if h[1] == 126 else struct.unpack(">Q", self.f.read(8))[0]
            self.buf += self.f.read(size)
        out, self.buf = self.buf[:n], self.buf[n:]
        return out


def test_websocket(tmp):
    web = free_port()
    a = Aorta(tmp, f'[http]\nlisten = "127.0.0.1:{web}"\n')
    c = Client(web, "browser", wrap=lambda s: WebSocket(s, web, f"http://127.0.0.1:{web}"))
    d = Client(a.port, "device")
    c.subscribe("t")
    d.publish("t", b"x" * 70_000, 1)
    d.publish("t", b"small", 1)
    assert until(lambda: [len(b) for _, b in c.heard] == [70_000, 5]), len(c.heard)
    s = WebSocket(socket.create_connection(("127.0.0.1", web)), web, "https://evil.example")
    assert s.head.startswith("HTTP/1.1 403 ")
    assert http(web, "POST", "/t", b"1", {"Origin": "https://evil.example"})[0] == 403
    a.stop()


def test_reload(tmp):
    one, two, three = (MqttCloud(free_port()) for _ in range(3))
    web = free_port()
    conf = lambda ups, extra="": f'[http]\nlisten = "127.0.0.1:{web}"\n[spool]\ndir = "{tmp}/q"\n{extra}' + "".join(
        f'[[uplink]]\nname = "{n}"\nurl = "mqtt://localhost:{c.port}"\nbatch = {b}\n[[route]]\nfrom = "devices/+/telemetry"\nto = "{n}"\n' for n, c, b in ups)
    a = Aorta(tmp, conf([("one", one, 1), ("two", two, 1)]))
    head = a.file.read_text().split("[http]")[0]
    log = lambda: (Path(tmp) / "log").read_text()

    def reload(text, want):
        n = log().count(want)
        a.file.write_text(head + text)
        a.p.send_signal(signal.SIGHUP)
        assert until(lambda: log().count(want) > n), log()

    c = Client(a.port, "dev")
    stop, sent = threading.Event(), [0]

    def talk():
        while not stop.is_set():
            c.publish("devices/d/telemetry", json.dumps({"seq": sent[0]}), 1)
            sent[0] += 1
            time.sleep(0.0005)

    t = threading.Thread(target=talk)
    t.start()
    assert until(lambda: one.got and two.got)
    first = one.conns[0]
    # two changes, three is new, one stays as it was.
    reload(conf([("three", three, 1), ("one", one, 1), ("two", two, 50)]), "reloaded; 1 of 3")
    assert until(lambda: three.got)
    reload("nonsense", "keeping the old configuration")
    reload(conf([("one", one, 1), ("two", two, 50)]), "reloaded; 2 of 2")
    time.sleep(0.3)
    stop.set()
    t.join()
    everything = set(range(sent[0]))
    assert until(lambda: set(one.seqs()) == everything and set(two.seqs()) == everything), (len(set(one.seqs())), len(set(two.seqs())), sent)
    assert one.conns == [first] and one.seqs() == list(range(sent[0])), "one should not have noticed"
    # A login that is gone means a connection that is gone.
    reload(conf([("one", one, 1)], '[[user]]\nname = "u"\npassword = "p"\n'), "reloaded")
    assert until(lambda: http(web, "GET", "/live")[0] == 401)
    assert until(lambda: c.gone), "still connected"
    a.stop()


def machine(name, port, unit=1):
    return f'[[modbus]]\nname = "{name}"\naddress = "127.0.0.1:{port}"\nunit = {unit}\nevery_ms = 200\n[[modbus.read]]\nname = "sp"\naddress = 5\nwrite = true\n'


def coap(port, path, payload):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as u:
        u.settimeout(5)
        options, last = b"", 0
        for level in path.split("/"):
            options += bytes([(11 - last) << 4 | len(level)]) + level.encode()
            last = 11
        u.sendto(bytes([0x40, 2]) + os.urandom(2) + options + b"\xff" + payload, ("127.0.0.1", port))
        return u.recv(100)[1]


def test_a_reload_opens_no_door(tmp):
    certs, tls, udp = certificates(tmp), free_port(), free_port()
    plcs = [Plc(), Plc()]
    ports = [p.listen() for p in plcs]
    at = lambda name: f"{tmp}/{name}"
    a = Aorta(tmp, f'listen_tls = "127.0.0.1:{tls}"\n[tls]\ncert = "{at("server.crt")}"\nkey = "{at("server.key")}"\n[coap]\nlisten = "127.0.0.1:{udp}"\n'
              + machine("a", ports[0]) + machine("b", ports[1]))
    c = Client(a.port, "panel")
    assert until(lambda: all(p.asked for p in plcs)) and coap(udp, "x", b"1") == 0x44

    def reload(rest, paused=lambda: None):
        a.p.send_signal(signal.SIGSTOP)
        paused()
        a.file.write_text(f'[mqtt]\nlisten = "127.0.0.1:{a.port}"\n{rest}')
        said = Path(a.log.name).read_text().count("reloaded")
        a.p.send_signal(signal.SIGHUP)
        a.p.send_signal(signal.SIGCONT)
        assert until(lambda: Path(a.log.name).read_text().count("reloaded") > said)

    # A command that is on its way when the machines trade places still goes to the right one.
    reload(machine("b", ports[1]) + machine("a", ports[0]), lambda: c.publish("modbus/a/set", '{"sp": 77}', 0))
    assert until(lambda: plcs[0].regs(1)[5] == 77) and plcs[1].regs(1)[5] == 0
    # The TLS port does not take plain text because TLS left the file.
    with socket.create_connection(("127.0.0.1", tls), timeout=5) as s:
        s.sendall(packet(0x10, text("MQTT") + bytes([4, 2, 0, 60]) + text("plain")))
        assert s.recv(1) == b"\x15"
    # CoAP has no logins, so it closes when they become necessary. So do machines that are gone.
    reload('[[user]]\nname = "u"\npassword = "p"\n', lambda: c.publish("modbus/a/set", '{"sp": 78}', 0))
    assert coap(udp, "x", b"1") == 0x81 and a.p.poll() is None
    a.stop()


def test_strangers_have_the_same_rules_everywhere(tmp):
    plc, udp = Plc(), free_port()
    a = Aorta(tmp, f'publish = ["public/#"]\n[coap]\nlisten = "127.0.0.1:{udp}"\n' + machine("m", plc.listen()))
    assert until(lambda: plc.asked)
    assert coap(udp, "modbus/m/set", b'{"sp": 666}') == 0x83 and coap(udp, "public/x", b"1") == 0x44
    time.sleep(0.3)
    assert plc.regs(1)[5] == 0
    a.stop()


def test_an_old_password_dies_with_the_reload(tmp):
    """Even when it was being checked at that moment."""
    slow = lambda word: "pbkdf2:4000000:" + ":".join(base64.b64encode(x).decode() for x in (b"salt" * 4, hashlib.pbkdf2_hmac("sha256", word, b"salt" * 4, 4_000_000)))
    user = lambda word: f'[[user]]\nname = "u"\npassword = "{slow(word)}"\n'
    before, after = user(b"old"), user(b"new")
    a = Aorta(tmp, before)

    def knock(word):
        s = socket.create_connection(("127.0.0.1", a.port), timeout=20)
        s.sendall(packet(0x10, text("MQTT") + bytes([4, 0xC2, 0, 60]) + text("c") + text("u") + text(word)))
        return s

    s = knock("old")
    time.sleep(0.05)
    a.file.write_text(f'[mqtt]\nlisten = "127.0.0.1:{a.port}"\n' + after)
    a.p.send_signal(signal.SIGHUP)
    assert s.recv(4)[3] != 0
    assert knock("old").recv(4)[3] != 0 and knock("new").recv(4)[3] == 0
    a.stop()


def test_a_full_disk_loses_nothing_that_was_on_it(tmp):
    small = f"{tmp}/small"
    os.mkdir(small)
    if subprocess.run(["mount", "-t", "tmpfs", "-o", "size=4m", "tmpfs", small], capture_output=True).returncode:
        return "skipped, since mounting a small disk takes root"
    try:
        port, web = free_port(), free_port()
        a = Aorta(tmp, f'[http]\nlisten = "127.0.0.1:{web}"\n[spool]\ndir = "{small}"\n' + uplink(f"mqtt://127.0.0.1:{port}"))
        c = Client(a.port, "dev")
        for i in range(800):
            c.publish("devices/d/telemetry", json.dumps({"seq": i, "pad": "x" * 9000}), 1)
        assert until(lambda: c.pid in c.acked, 20)
        _, body = http(web, "GET", "/health")
        assert "No space" in body and json.loads(body)["status"] == "degraded", body
        cloud = MqttCloud(port)
        assert until(lambda: len(cloud.got) >= 800, 20), len(cloud.got)
        assert [json.loads(b)["values"]["seq"] for _, b in cloud.got] == list(range(800))
        assert until(lambda: "the disk works again" in Path(a.log.name).read_text() or not list(Path(small).glob("*/*.log"))[1:])
        a.stop()
    finally:
        subprocess.run(["umount", "-l", small], check=True)


def test_dashboard(tmp):
    page = Path(__file__).parent.parent / "web/index.html"
    web = free_port()
    a = Aorta(tmp, uplink("mqtt://127.0.0.1:1") + f'[http]\nlisten = "127.0.0.1:{web}"\n')
    assert http(web, "GET", "/")[1] == page.read_text(), "run web/embed.py"
    live = lambda: json.loads(http(web, "GET", "/live")[1])
    live()
    c = Client(a.port, "dev")
    c.publish("devices/d/telemetry", '{"t": "\u00e9\\"<b>"}', 1)
    c.publish("raw", b"\xff\x00", 1)
    assert until(lambda: len(live()["topics"]) == 2)
    j = live()
    t = {x["topic"]: x for x in j["topics"]}
    assert json.loads(t["devices/d/telemetry"]["payload"]) == {"t": '\u00e9"<b>'} and t["raw"]["count"] == 1
    assert j["counters"]["received"] == 2 and j["uplinks"][0]["pending"] == 1 and not j["uplinks"][0]["up"]
    a.stop()
    b = Aorta(tmp, f'[http]\nlisten = "127.0.0.1:{web}"\n[[user]]\nname = "all"\npassword = "p"\n[[user]]\nname = "some"\npassword = "p"\nsubscribe = ["x/#"]\n')
    basic = lambda u: {"Authorization": "Basic " + base64.b64encode(f"{u}:p".encode()).decode()}
    assert [http(web, "GET", "/live", None, h)[0] for h in ({}, basic("some"), basic("all"))] == [401, 403, 200]
    b.stop()


def test_hashed_passwords_and_rules(tmp):
    web = free_port()
    line = subprocess.run([BIN, "passwd"], input=b"hunter2\n", capture_output=True, check=True).stdout.decode().strip()
    assert line.startswith("pbkdf2:")
    a = Aorta(tmp, f'[http]\nlisten = "127.0.0.1:{web}"\n[[user]]\nname = "pump"\npassword = "{line}"\npublish = ["d/{{user}}/#"]\n')
    basic = lambda w: {"Authorization": "Basic " + base64.b64encode(f"pump:{w}".encode()).decode()}
    assert http(web, "POST", "/d/pump/t", b"1", basic("nope"))[0] == 401
    first = time.time()
    assert http(web, "POST", "/d/pump/t", b"1", basic("hunter2"))[0] == 204
    first = time.time() - first
    again = time.time()
    assert http(web, "POST", "/d/pump/t", b"1", basic("hunter2"))[0] == 204
    assert time.time() - again < first, "the second check should not cost anything"
    assert http(web, "POST", "/d/other/t", b"1", basic("hunter2"))[0] == 403
    s = socket.create_connection(("127.0.0.1", a.port))
    f = s.makefile("rb")
    s.sendall(packet(0x10, text("MQTT") + bytes([4, 0xC2, 0, 60]) + text("c") + text("pump") + text("hunter2")))
    assert read_packet(f) == (0x20, b"\x00\x00")
    a.stop()


def test_health_says_what_is_wrong(tmp):
    web = free_port()
    a = Aorta(tmp, uplink("mqtt://127.0.0.1:1") + f'[http]\nlisten = "127.0.0.1:{web}"\n')
    Client(a.port, "d").publish("devices/d/telemetry", "1", 1)
    bad = lambda: json.loads(http(web, "GET", "/health")[1])
    assert until(lambda: bad()["uplinks"][0]["pending"] == 1)
    h = bad()
    assert h["status"] == "degraded" and "refused" in h["uplinks"][0]["error"], h
    assert 'aorta_uplink_pending{uplink="cloud"} 1' in http(web, "GET", "/metrics")[1]
    a.stop()


if __name__ == "__main__":
    want = sys.argv[2:]
    tests = {k[5:]: v for k, v in list(globals().items()) if k.startswith("test_") and (not want or any(w in k for w in want))}

    def one(item):
        name, f = item
        with tempfile.TemporaryDirectory(prefix="aorta-") as tmp:
            t = time.time()
            try:
                name = f"{name} ({said})" if (said := f(tmp)) else name
                return name, None, time.time() - t
            except Exception as e:
                import traceback
                return name, traceback.format_exc() + "--- aorta said:\n" + ((Path(tmp) / "log").read_text()[-2000:] if (Path(tmp) / "log").exists() else ""), time.time() - t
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
