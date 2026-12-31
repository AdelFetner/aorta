#!/usr/bin/env python3
"""What does a gateway lose when the cloud goes away, and when it is killed meanwhile?

    RIVALS=~/rivals python3 outage.py NAME [outage|kill] [RATE]

Ten devices publish at QoS 1 and note what was confirmed to them: that is what must arrive. After 5 s
the cloud goes away for 30 s. With `kill`, the gateway gets a kill -9 in the middle of that and starts
again at once. Devices go on for 10 s after the cloud is back, and then everyone gets the time they
need: until nothing new arrived for 30 s.

Every gateway is set up to lose as little as it can with what it comes with. Those that need a broker
have mosquitto in front, which is not killed: it keeps their readings while they are gone.
"""
import json, os, re, shutil, signal, socket, struct, subprocess, sys, tempfile, threading, time, urllib.request
from pathlib import Path

NAME, MODE, RATE = sys.argv[1], (sys.argv[2:] or ["kill"])[0], int((sys.argv[3:] or ["1000"])[0])
R = Path(os.environ.get("RIVALS", "~/rivals")).expanduser()
AORTA = os.environ.get("AORTA", str(Path(__file__).parent.parent / "build/aorta"))
SLOT = ["aorta", "telegraf", "node-red", "ekuiper", "thingsboard"].index(NAME)
IN, OUT = 11830 + SLOT, 12830 + SLOT
UP, DOWN, AFTER, DEVICES = 5, 30, 10, 10


def text(s):
    s = s.encode()
    return struct.pack(">H", len(s)) + s


def packet(head, body):
    n, size = len(body), b""
    while True:
        size += bytes([n % 128 | (128 if n > 127 else 0)])
        n //= 128
        if not n:
            return bytes([head]) + size + body


def read_packet(f):
    head = f.read(1)
    if not head:
        raise EOFError
    n = shift = 0
    while True:
        b = f.read(1)[0]
        n |= (b & 127) << shift
        shift += 7
        if b < 128:
            break
    body = f.read(n)
    if len(body) < n:
        raise EOFError
    return head[0], body


class Cloud:
    """Accepts anyone, confirms everything and counts each reading by its number."""

    def __init__(self):
        self.count, self.conns, self.lock, self.last = {}, set(), threading.Lock(), time.time()
        self.up()

    def up(self):
        self.door = socket.create_server(("127.0.0.1", OUT))
        threading.Thread(target=self.accept, args=(self.door,), daemon=True).start()

    def down(self):
        self.door.shutdown(socket.SHUT_RDWR)
        self.door.close()
        for c in list(self.conns):
            try:
                c.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def accept(self, door):
        while True:
            try:
                c, _ = door.accept()
            except OSError:
                return
            self.conns.add(c)
            threading.Thread(target=self.serve, args=(c,), daemon=True).start()

    def serve(self, c):
        f, v5 = c.makefile("rb"), False
        try:
            while True:
                h, b = read_packet(f)
                kind = h >> 4
                if kind == 1:
                    v5 = b[6] == 5
                    c.sendall(packet(0x20, b"\0\0\0" if v5 else b"\0\0"))
                elif kind == 3:
                    n = struct.unpack(">H", b[:2])[0]
                    now = [int(x) for x in re.findall(rb'"seq"\s*:\s*"?(\d+)', b)]
                    with self.lock:
                        for s in now:
                            if s not in self.count:
                                self.last = time.time()
                            self.count[s] = self.count.get(s, 0) + 1
                    if h & 6:
                        c.sendall(packet(0x40, b[2 + n:4 + n]))
                    topic = b[2:2 + n].decode()
                    if topic.startswith("v1/devices/me/rpc/request/"):
                        # ThingsBoard's gateway sends nothing until its server states its limits.
                        c.sendall(packet(0x30, text(topic.replace("request", "response")) + (b"\0" if v5 else b"") +
                                         b'{"maxPayloadSize":65536,"maxInflightMessages":1000,"rateLimits":{},"gatewayRateLimits":{}}'))
                elif kind == 8:
                    c.sendall(packet(0x90, b[:2] + (b"\0" if v5 else b"") + b"\1"))
                elif kind == 12:
                    c.sendall(b"\xd0\0")
                elif kind == 14:
                    return
        except (OSError, EOFError, IndexError):
            pass
        finally:
            self.conns.discard(c)
            c.close()


class Device(threading.Thread):
    """Publishes until told to stop, and repeats what was not confirmed, as devices do."""

    def __init__(self, k):
        super().__init__(daemon=True)
        self.k, self.confirmed, self.open, self.stop, self.sent = k, set(), {}, False, 0

    def connect(self):
        while True:
            try:
                s = socket.create_connection(("127.0.0.1", IN), timeout=5)
                s.settimeout(None)
                f = s.makefile("rb")
                s.sendall(packet(0x10, text("MQTT") + bytes([4, 2, 0, 60]) + text(f"device-{self.k}")))
                read_packet(f)
                threading.Thread(target=self.listen, args=(f,), daemon=True).start()
                return s
            except (OSError, EOFError):
                time.sleep(0.1)

    def listen(self, f):
        try:
            while True:
                h, b = read_packet(f)
                if h >> 4 == 4 and (s := self.open.pop(struct.unpack(">H", b[:2])[0], None)):
                    self.confirmed.add(s[0])
        except (OSError, EOFError, IndexError, ValueError):
            pass

    def run(self):
        s, due, n = self.connect(), time.time(), 0
        while not self.stop or self.open:
            try:
                if not self.stop:
                    n += 1
                    seq = n * DEVICES + self.k
                    # With its time, or gateways that stamp readings themselves merge those of one millisecond.
                    body = json.dumps({"device": f"d{self.k}", "ts": time.time_ns() // 1_000_000, "temperature": 21.5, "humidity": 40, "seq": seq, "sent_ns": time.time_ns()})
                    pid = n % 65535 + 1
                    m = text(f"devices/d{self.k}/telemetry") + struct.pack(">H", pid) + body.encode()
                    self.open[pid] = (seq, m)
                    self.sent += 1
                    s.sendall(packet(0x32, m))
                else:
                    s.sendall(b"\xc0\0")
                    time.sleep(0.2)
                due += DEVICES / RATE
                time.sleep(max(0, due - time.time()))
            except OSError:
                s = self.connect()
                due = time.time()
                for _, m in list(self.open.values()):
                    try:
                        s.sendall(packet(0x3A, m))
                    except OSError:
                        break


class Scale(threading.Thread):
    """Adds up the memory of the gateway and its broker, five times a second."""

    def __init__(self):
        super().__init__(daemon=True)
        self.steady = self.peak = 0

    def run(self):
        while True:
            mine, total = {p.pid for p in (gw, front) if p}, 0
            for pid in filter(str.isdigit, os.listdir("/proc")):
                try:
                    if os.getsid(int(pid)) in mine:
                        total += int(Path(f"/proc/{pid}/statm").read_text().split()[1]) * os.sysconf("SC_PAGESIZE")
                except (OSError, IndexError):
                    pass
            self.steady, self.peak = total, max(self.peak, total)
            time.sleep(0.2)


def port_up(p):
    for _ in range(600):
        try:
            socket.create_connection(("127.0.0.1", p), 1).close()
            return
        except OSError:
            time.sleep(0.1)
    sys.exit(f"port {p} never opened")


def start(*cmd, cwd=None, env=None):
    return subprocess.Popen([str(c) for c in cmd], cwd=cwd, env={**os.environ, **(env or {})}, stdout=log, stderr=log, start_new_session=True)


def ask(path, body, method="POST"):
    q = urllib.request.Request(f"http://127.0.0.1:9081{path}", json.dumps(body).encode(), {"Content-Type": "application/json"}, method=method)
    try:
        return urllib.request.urlopen(q).read()
    except urllib.error.HTTPError as e:
        sys.exit(f"{path}: {e.read()}")


def broker(tmp):
    """Persistent sessions without a limit: whatever a gateway did not confirm waits here."""
    (tmp / "mq.conf").write_text(f"listener {IN} 127.0.0.1\nallow_anonymous true\nmax_queued_messages 0\nmax_inflight_messages 1000\npersistence false\n")
    p = start("mosquitto", "-c", tmp / "mq.conf")
    port_up(IN)
    return p


def aorta(tmp):
    (tmp / "a.toml").write_text(f'''[mqtt]
listen = "127.0.0.1:{IN}"
[spool]
dir = "{tmp}/queue"
[[uplink]]
name = "cloud"
url = "mqtt://127.0.0.1:{OUT}"
[[route]]
from = "devices/+/telemetry"
to = "cloud"
topic = "telemetry"
fields = ["temperature", "humidity", "seq", "sent_ns"]
''')
    return lambda: start(AORTA, tmp / "a.toml")


def telegraf(tmp):
    (tmp / "t.conf").write_text(f'''[agent]
interval = "1s"
flush_interval = "100ms"
metric_batch_size = 1000
metric_buffer_limit = 10000
omit_hostname = true
[[inputs.mqtt_consumer]]
servers = ["tcp://127.0.0.1:{IN}"]
topics = ["devices/+/telemetry"]
qos = 1
persistent_session = true
client_id = "telegraf-in"
max_undelivered_messages = 1000
data_format = "json"
tag_keys = ["device"]
[[outputs.mqtt]]
servers = ["tcp://127.0.0.1:{OUT}"]
topic = "telemetry"
qos = 1
data_format = "json"
layout = "batch"
''')
    return lambda: start(R / "telegraf", "--config", tmp / "t.conf")


def node_red(tmp):
    """The nodes it comes with. Queues on disk exist as add-ons."""
    b = {"type": "mqtt-broker", "broker": "127.0.0.1", "autoConnect": True, "usetls": False, "protocolVersion": "4", "keepalive": "60", "cleansession": False}
    flow = [
        {"id": "t", "type": "tab", "label": "t"},
        {**b, "id": "bi", "port": str(IN), "clientid": "nr-in"}, {**b, "id": "bo", "port": str(OUT), "clientid": "nr-out"},
        {"id": "i", "type": "mqtt in", "z": "t", "topic": "devices/+/telemetry", "qos": "1", "datatype": "json", "broker": "bi", "rap": True, "rh": 0, "inputs": 0, "wires": [["f"]]},
        {"id": "f", "type": "function", "z": "t", "outputs": 1, "wires": [["o"]],
         "func": "const p=msg.payload;return {topic:'telemetry',payload:{device:p.device,ts:Date.now(),values:{temperature:p.temperature,humidity:p.humidity,seq:p.seq,sent_ns:p.sent_ns}}};"},
        {"id": "o", "type": "mqtt out", "z": "t", "topic": "", "qos": "1", "retain": "false", "broker": "bo", "wires": []}]
    (tmp / "flows.json").write_text(json.dumps(flow))
    (tmp / "settings.js").write_text("module.exports={flowFile:'flows.json',uiPort:18809,uiHost:'127.0.0.1',mqttReconnectTime:1000}")
    return lambda: start("node", R / "nr/node_modules/node-red/red.js", "-u", tmp)


def ekuiper(tmp):
    """At least once with frequent checkpoints, and its cache on disk."""
    shutil.copytree(R / "ek", tmp / "ek")
    shutil.rmtree(tmp / "ek/data")
    (tmp / "ek/data").mkdir()
    go = lambda: start("./bin/kuiperd", cwd=tmp / "ek")
    p = go()
    port_up(9081)
    ask("/metadata/sources/mqtt/confKeys/in", {"server": f"tcp://127.0.0.1:{IN}", "qos": 1, "clientId": "ek-in", "cleanSession": False}, "PUT")
    ask("/streams", {"sql": 'CREATE STREAM d () WITH (DATASOURCE="devices/+/telemetry", FORMAT="JSON", TYPE="mqtt", CONF_KEY="in")'})
    ask("/rules", {"id": "r", "sql": "SELECT device, temperature, humidity, seq, sent_ns FROM d",
                   "actions": [{"mqtt": {"server": f"tcp://127.0.0.1:{OUT}", "topic": "telemetry", "clientId": "ek-out", "qos": 1, "sendSingle": True, "enableCache": True,
                                         "memoryCacheThreshold": 102400, "bufferPageSize": 256, "maxDiskCache": 1024000, "resendInterval": "1ms"}}],
                   "options": {"qos": 1, "checkpointInterval": "1s"}})
    time.sleep(1)
    os.killpg(p.pid, signal.SIGTERM)
    p.wait()
    return go


def thingsboard(tmp):
    c = json.loads((Path(__file__).parent / "configs/thingsboard.json").read_text())
    c["thingsboard"].update(host="127.0.0.1", port=OUT)
    c["storage"] = {"type": "sqlite", "data_file_path": f"{tmp}/data/", "max_read_records_count": 1000, "messages_ttl_in_days": 7}
    m = json.loads((Path(__file__).parent / "configs/thingsboard-mqtt.json").read_text())
    m["broker"].update(port=IN, cleanStart=False, cleanSession=False, sessionExpiryInterval=86400)
    m["mapping"][0]["subscriptionQos"] = 1
    (tmp / "data").mkdir()
    (tmp / "tb_gateway.json").write_text(json.dumps(c))
    (tmp / "mqtt.json").write_text(json.dumps(m))
    shutil.copy(R / "tbconf/logs.json", tmp)
    return lambda: start(R / "tb/bin/thingsboard-gateway", cwd=tmp, env={"TB_GW_CONFIG_DIR": f"{tmp}/", "PYTHONPATH": str(R / "paho2")})


tmp = Path(tempfile.mkdtemp(prefix=f"outage-{NAME}-"))
log = open(tmp / "log", "ab")
cloud, front, gw = Cloud(), None, None
try:
    if NAME != "aorta":
        front = broker(tmp)
    go = globals()[NAME.replace("-", "_")](tmp)
    gw = go()
    port_up(IN)
    # Ready means that a reading goes all the way through. These have numbers that nobody else uses.
    probe = Device(0)
    probe.start()
    t = time.time()
    while not cloud.count:
        if time.time() - t > 60:
            sys.exit(f"{NAME}: nothing arrives; see {tmp}/log")
        time.sleep(0.1)
    probe.stop = True
    probe.join(20)
    time.sleep(2)
    cloud.count.clear()

    devices = [Device(k) for k in range(DEVICES)]
    # The probe was device 0, so its numbers start over.
    for d in devices:
        d.start()
    scale = Scale()
    scale.start()
    time.sleep(UP)
    steady = scale.steady
    cloud.down()
    if MODE == "kill":
        time.sleep(DOWN / 2)
        os.killpg(gw.pid, signal.SIGKILL)
        gw.wait()
        gw = go()
        time.sleep(DOWN / 2)
    else:
        time.sleep(DOWN)
    waiting = sum(len(d.confirmed) for d in devices) - len(cloud.count)
    cloud.up()
    back = time.time()
    time.sleep(AFTER)
    for d in devices:
        d.stop = True
    for d in devices:
        d.join(30)
    while time.time() - max(cloud.last, back) < 30:
        time.sleep(0.5)
    confirmed = set().union(*(d.confirmed for d in devices))
    lost = confirmed - set(cloud.count)
    # Which ones: seconds since the devices began, and how many of each are missing.
    by_second = {}
    for x in lost:
        by_second[x // RATE] = by_second.get(x // RATE, 0) + 1
    by_second = dict(sorted(by_second.items()))
    print(json.dumps({"gateway": NAME, "mode": MODE, "rate": RATE, "confirmed": len(confirmed), "lost": len(lost), "lost_pct": round(100 * len(lost) / len(confirmed), 2),
                      "extra_copies": sum(cloud.count.values()) - len(cloud.count), "waiting_when_back": waiting, "last_new_after_s": round(cloud.last - back, 1), "rss_mb": round(steady / 2**20), "peak_rss_mb": round(scale.peak / 2**20), "lost_by_second": by_second, "gateway_alive": gw.poll() is None}))
finally:
    for p in (gw, front):
        if p and p.poll() is None:
            os.killpg(p.pid, signal.SIGKILL)
    if not os.environ.get("KEEP"):
        shutil.rmtree(tmp, ignore_errors=True)
