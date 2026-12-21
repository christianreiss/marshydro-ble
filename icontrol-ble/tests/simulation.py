"""Simulated counterparts for the MQTT and bridge tests: a small MQTT broker and a gatttool partner."""
import json
import os
from pathlib import Path
import socket
import struct
import sys
import threading
import time


APP = Path(__file__).resolve().parents[1]
# Made-up values that have nothing to do with the real device.
KEY = "TestKeyNumber001"
IV = "TestVector000001"
DEVICE_ID = "EXAMPLE"
ADDRESS = "00:00:00:00:00:01"


def wait_for(condition, timeout=10.0, text="condition"):
    """Wait for an event without a fixed sleep time. Returns the value of the condition."""
    end = time.monotonic() + timeout
    while True:
        value = condition()
        if value:
            return value
        if time.monotonic() > end:
            raise AssertionError(f"Timed out waiting for: {text}")
        time.sleep(0.01)


def remaining_length(number):
    out = bytearray()
    while True:
        number, digit = divmod(number, 128)
        out.append(digit | (128 if number else 0))
        if not number:
            return bytes(out)


def read_exact(conn, size):
    data = b""
    while len(data) < size:
        chunk = conn.recv(size - len(data))
        if not chunk:
            raise EOFError
        data += chunk
    return data


def read_packet(conn):
    first = read_exact(conn, 1)[0]
    value, shift = 0, 0
    while True:
        byte = read_exact(conn, 1)[0]
        value += (byte & 127) << shift
        shift += 7
        if not byte & 128:
            break
    return first, read_exact(conn, value) if value else b""


def read_string(body, offset):
    size = struct.unpack_from(">H", body, offset)[0]
    return body[offset + 2:offset + 2 + size], offset + 2 + size


class Broker:
    """MQTT broker for tests: checks CONNECT, answers SUBSCRIBE and PINGREQ, records PUBLISH, keeps retained values."""

    def __init__(self):
        self.sock = socket.socket()
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(8)
        self.port = self.sock.getsockname()[1]
        self.lock = threading.RLock()
        self.connections = []
        self.messages = []
        self.retained = {}
        self.active = None
        self.ping_reply = True
        self.connack_code = 0
        self.reject = 0
        self.attempts = 0
        self.running = True
        self.pubacks = []
        self.pings = 0
        self.suback_code = 0
        self.threads = []
        thread = threading.Thread(target=self.accept_connections, daemon=True)
        thread.start()
        self.threads.append(thread)

    def close(self):
        self.running = False
        try:
            self.sock.shutdown(socket.SHUT_RDWR)  # wakes up accept(); close() alone does not do that on Linux
        except OSError:
            pass
        try:
            self.sock.close()
        except OSError:
            pass
        with self.lock:
            active = [v["conn"] for v in self.connections if not v["closed"]]
        for conn in active:
            try:
                conn.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        for thread in self.threads:
            thread.join(timeout=2)

    def accept_connections(self):
        while self.running:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            thread = threading.Thread(target=self.serve, args=(conn,), daemon=True)
            thread.start()
            with self.lock:
                self.threads.append(thread)

    def serve(self, conn):
        with self.lock:
            self.attempts += 1
            if self.reject > 0:
                self.reject -= 1
                conn.close()
                return
        info = {"conn": conn, "subscriptions": [], "clean_exit": False, "closed": False, "will": None}
        try:
            first, body = read_packet(conn)
            if first != 0x10:
                raise EOFError
            name, offset = read_string(body, 0)
            level, flags = body[offset], body[offset + 1]
            keepalive = struct.unpack_from(">H", body, offset + 2)[0]
            client_id, offset = read_string(body, offset + 4)
            info.update(protocol=name.decode(), level=level, keepalive=keepalive, client_id=client_id.decode(),
                        clean=bool(flags & 2), username=None, password=None, will_retain=bool(flags & 0x20))
            if flags & 4:
                topic, offset = read_string(body, offset)
                payload, offset = read_string(body, offset)
                info["will"] = {"topic": topic.decode(), "payload": payload.decode()}
            if flags & 0x80:
                user, offset = read_string(body, offset)
                info["username"] = user.decode()
            if flags & 0x40:
                password, offset = read_string(body, offset)
                info["password"] = password.decode()
            if offset != len(body):
                raise EOFError
            with self.lock:
                self.connections.append(info)
                code = self.connack_code
            conn.sendall(b"\x20\x02\x00" + bytes([code]))
            if code:
                return
            with self.lock:
                self.active = info
            while True:
                first, body = read_packet(conn)
                self.packet(info, conn, first, body)
                if info["clean_exit"]:
                    return
        except (OSError, EOFError, struct.error, IndexError):
            pass
        finally:
            with self.lock:
                info["closed"] = True
                if self.active is info:
                    self.active = None
                if info in self.connections and not info["clean_exit"] and info["will"]:
                    self.record(info["will"]["topic"], info["will"]["payload"].encode(), info["will_retain"],
                                     info, will=True)
            try:
                conn.close()
            except OSError:
                pass

    def record(self, topic, payload, retain, info, will=False):
        with self.lock:
            self.messages.append({"topic": topic, "payload": payload.decode("utf-8", errors="replace"),
                                     "retain": retain, "connection": self.connections.index(info) + 1
                                     if info in self.connections else 0, "will": will})
            if retain:
                if payload:
                    self.retained[topic] = payload.decode("utf-8", errors="replace")
                else:
                    self.retained.pop(topic, None)

    def packet(self, info, conn, first, body):
        kind = first >> 4
        if kind == 3:
            qos = (first >> 1) & 3
            topic, offset = read_string(body, 0)
            if qos:
                number = body[offset:offset + 2]
                offset += 2
                conn.sendall(b"\x40\x02" + number)
            self.record(topic.decode(), body[offset:], bool(first & 1), info)
        elif kind == 8:
            number = body[:2]
            offset, filters = 2, []
            while offset < len(body):
                topic, offset = read_string(body, offset)
                offset += 1
                filters.append(topic.decode())
            with self.lock:
                info["subscriptions"].extend(filters)
            conn.sendall(b"\x90" + remaining_length(2 + len(filters)) + number
                         + bytes([self.suback_code]) * len(filters))
            with self.lock:
                retained = dict(self.retained)
            for topic, payload in retained.items():
                if any(matches(f, topic) for f in filters):
                    self.send(topic, payload, retain=True)
        elif kind == 12:
            with self.lock:
                self.pings += 1
            if self.ping_reply:
                conn.sendall(b"\xd0\x00")
        elif kind == 4:
            with self.lock:
                self.pubacks.append(struct.unpack(">H", body[:2])[0])
        elif kind == 14:
            info["clean_exit"] = True

    def send(self, topic, payload, retain=False, qos=0):
        """Send PUBLISH to the active connection. With retain=True like a retained value after SUBSCRIBE."""
        info = wait_for(lambda: self.active, 5, "active connection at the broker")
        raw = payload if isinstance(payload, bytes) else payload.encode()
        text = struct.pack(">H", len(topic.encode())) + topic.encode()
        number = struct.pack(">H", 77) if qos else b""
        body = text + number + raw
        info["conn"].sendall(bytes([0x30 | (qos << 1) | (1 if retain else 0)]) + remaining_length(len(body)) + body)

    def cut(self):
        """Drop the active connection without DISCONNECT."""
        info = wait_for(lambda: self.active, 5, "active connection at the broker")
        try:
            info["conn"].shutdown(socket.SHUT_RDWR)
        except OSError:
            pass

    def topics(self, topic=None):
        with self.lock:
            return [n for n in self.messages if topic is None or n["topic"] == topic]

    def last(self, topic):
        items = self.topics(topic)
        return items[-1]["payload"] if items else None

    def last_json(self, topic):
        text = self.last(topic)
        return json.loads(text) if text else None

    def connection_count(self):
        with self.lock:
            return len(self.connections)


def matches(filter_, topic):
    if filter_.endswith("/#"):
        return topic.startswith(filter_[:-1]) or topic == filter_[:-2]
    return filter_ == topic or filter_ == "#"


# The partner decrypts every request with the test key, checks frames, CRCs and compact JSON, keeps a
# mutable configuration, periodically sends fragmented getDevSta/getSysSta and mirrors switching operations.
PARTNER = r'''#!@PYTHON@
import sys
sys.dont_write_bytecode = True
sys.path.insert(0, "@APP@")
import json, os, select, time
from aes128 import decrypt_cbc, encrypt_cbc
from ble_status import FRAGMENT_HEADER, crc16_modbus

DIR = "@DIR@"
DEVICE_ID = "@DEVICE_ID@"
SUFFIX = "-0000-1000-8000-00805f9b34fb"
KEY, IV = b"TestKeyNumber001", b"TestVector000001"


def read_json(name, default):
    try:
        with open(os.path.join(DIR, name)) as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return default


def write_json(name, obj):
    tmp = os.path.join(DIR, name + ".tmp")
    with open(tmp, "w") as handle:
        json.dump(obj, handle)
    os.replace(tmp, os.path.join(DIR, name))


def log(**event):
    event["time"] = time.time()
    fd = os.open(os.path.join(DIR, "protocol.jsonl"), os.O_WRONLY | os.O_APPEND | os.O_CREAT)
    os.write(fd, (json.dumps(event) + "\n").encode())
    os.close(fd)


def out(text):
    print(text, flush=True)


state = read_json("state.json", None)
state["connections"] += 1
NR = state["connections"]
write_json("state.json", state)
inbuf = b""


def readline():
    global inbuf
    while b"\n" not in inbuf:
        data = os.read(0, 65536)
        if not data:
            sys.exit(0)
        inbuf += data
    line, _, inbuf = inbuf.partition(b"\n")
    return line.decode().strip()


def fail(text):
    log(t="error", text=text)
    out("Error: " + text)
    sys.exit(1)


steps = [
    ("connect", ["Connection successful"]),
    ("primary", ["attr handle: 0x0050, end grp handle: 0x0060 uuid: 000000ff" + SUFFIX]),
    ("characteristics 0x0050 0x0060", [
        "handle: 0x0051, char properties: 0x10, char value handle: 0x0052, uuid: 0000ff01" + SUFFIX,
        "handle: 0x0054, char properties: 0x08, char value handle: 0x0055, uuid: 0000ff02" + SUFFIX]),
    ("char-desc 0x0053 0x0053", ["handle: 0x0053, uuid: 00002902" + SUFFIX]),
    ("mtu 517", ["MTU was exchanged successfully: 500"]),
    ("char-write-req 0x0053 0100", ["Characteristic value was written successfully"]),
]
for command, replies in steps:
    actual = readline()
    if actual != command:
        fail("Unexpected client instruction " + actual)
    if command == "connect" and NR <= read_json("control.json", {}).get("connect_fail_until", 0):
        log(t="connection_failed", n=NR)
        out("connect error: Connection refused (111)")
        sys.exit(1)
    for reply in replies:
        out(reply)
log(t="connection", n=NR)


def notify_bytes(payload):
    out("Notification handle = 0x0052 value: " + payload.hex(" "))


def send_fragments(body, variant):
    for start in range(0, len(body), 200):
        part = body[start:start + 200]
        frame = FRAGMENT_HEADER.pack(0xaaaa, 3, 14 + len(part), variant, crc16_modbus(body), len(body),
                                     start, len(part)) + part
        notify_bytes(frame + crc16_modbus(frame).to_bytes(2, "big"))


def send_obj(obj, fragmented=True):
    body = json.dumps(obj, separators=(",", ":")).encode()
    if not fragmented:
        if len(body) > 497:
            fail("Message too long for a notification")
        notify_bytes(body)
    else:
        send_fragments(body, 1)


def envelope(method, **fields):
    return dict({"method": method, "pid": DEVICE_ID, "code": 200, "msg": "ok", "UTC": int(time.time())}, **fields)


def live(config, control):
    device = config["device"]
    ps4 = {"psmode": 0}
    for port, obj in device["ps4"].items():
        ps4[port] = {"on": 1 if obj.get("mOnOff") == 1 else 0}
        if "modeType" in obj:
            ps4[port]["modeType"] = obj["modeType"]
        # In timer mode the controller decides on the relay: control["relay"] sets the position (0, 1) or omits on (None).
        if port in control.get("relay", {}):
            if control["relay"][port] is None:
                del ps4[port]["on"]
            else:
                ps4[port]["on"] = control["relay"][port]
    light = device["light"]
    sensor = {"temp": 23.3, "humi": 66, "vpd": 0.97, "isDayEnvTarget": 1, "isDaySensor": 1}
    sensor.update(control.get("sensor_extra", {}))
    data = {"ps4": ps4, "alarmLast": {"id": 17, "epoch": 1797765567, "devType": 26}, "sensor": sensor,
            "light": {"on": 1, "level": light.get("mLevel", 0)} if light.get("mOnOff") == 1 else {"level": 0},
            "light2": {"level": 0}, "blower": {"modeType": 8, "level": 0}, "fan": {"on": 1, "level": 1},
            "dehumidifier": {"modeType": 4, "level": 0}}
    if control.get("humidifier"):
        data["humidifier"] = {"modeType": 4, "level": 2}
    for block, code in control.get("alarms", {}).items():
        data.setdefault(block, {})["alarm"] = code
    if "alarm_last" in control:
        data.pop("alarmLast")
        if control["alarm_last"] is not None:
            data["alarmLast"] = control["alarm_last"]
    return data


def emit_devsta(control):
    send_obj(envelope("getDevSta", data=live(state["config"], control)), control.get("fragmented", True))
    if control.get("foreign"):
        send_obj(envelope("getDevSta", pid="FREMD", data={"sensor": {"temp": 99.0, "humi": 11}}))
        send_obj(envelope("getDevSta", code=500, data={"sensor": {"temp": 98.0, "humi": 12}}))
        send_obj(envelope("getDevSta", UTC="123", data={"sensor": {"temp": 97.0, "humi": 13}}))
        send_obj(envelope("getDevSta", data={"sensor": {"humi": 101}, "light": {"level": 500}}))


def control_network():
    return read_json("control.json", {}).get("network", {})


def emit_syssta():
    data = {"sys": {"ver": "3.8", "hwcode": 2, "hwver": "V54",
                    "eth": {"isConnect": 1, "connectTime": 100, "mac": "02:00:00:00:00:01", "ip": "192.0.2.7",
                            "gw": "192.0.2.1", "mask": "255.255.255.0"},
                    "wifi": {"isConnect": 0}, "mqtt": {"isConnect": 0}, "bluetooth": {"isConnect": 1,
                                                                                        "connectTime": 9},
                    "upTime": 123456, "upCount": 7}}
    for name, flag in control_network().items():
        data["sys"][name]["isConnect"] = flag
    send_obj(envelope("getSysSta", data=data))


def apply(params):
    node = state["config"]
    path = params["keyPath"]
    for key in path[:-1]:
        node = node[key]
    if path[-1] not in node:
        fail("Unknown path in request")
    node[path[-1]] = params[path[-1]]
    write_json("state.json", state)


def respond(request, ack, raw_text):
    method, params = request["method"], request["params"]
    control = read_json("control.json", {})
    log(t="request", request=request, raw=raw_text)
    if method == "setConfigField" and control.get("drop_on_request") == NR:
        log(t="drop", n=NR)
        out("Disconnected")
        sys.exit(0)
    out(ack)
    if control.get("noise", True):
        emit_devsta(control)
    if method == "getConfigFile":
        send_obj(envelope(method, data={"configFile": state["config"]}))
    elif method == "setConfigField":
        if control.get("no_reply"):
            return
        code = control.get("code", 200)
        if code == 200:
            apply(params)
        send_obj(envelope(method, code=code, msg="ok" if code == 200 else "err"))
    else:
        fail("Unknown method " + method)


buffer = bytearray()
announced = None
prefix = "char-write-req 0x0055 "


def handle(line):
    global buffer, announced
    if not line.startswith(prefix):
        fail("Unexpected client instruction " + line[:40])
    frame = bytes.fromhex(line[len(prefix):])
    if not 22 < len(frame) <= 422:
        fail("Frame length %d" % len(frame))
    magic, kind, size, variant, crc, total, offset, count = FRAGMENT_HEADER.unpack_from(frame)
    if (magic, kind, variant) != (0xaaaa, 3, 2):
        fail("Frame header")
    if size != len(frame) - 8 or count != len(frame) - 22 or count > 400:
        fail("Length fields")
    if crc16_modbus(frame[:-2]) != int.from_bytes(frame[-2:], "big"):
        fail("Frame CRC")
    if offset != len(buffer) or (announced and announced != (crc, total)):
        fail("Frame order")
    announced = (crc, total)
    buffer += frame[20:-2]
    ack = "Characteristic value was written successfully"
    if len(buffer) < total:
        out(ack)
        return
    if len(buffer) != total or crc16_modbus(bytes(buffer)) != crc or total % 16:
        fail("Request content")
    text = decrypt_cbc(KEY, IV, bytes(buffer))
    buffer, announced = bytearray(), None
    request = json.loads(text)
    if json.dumps(request, separators=(",", ":")).encode() != text:
        fail("Request is not compact")
    if request["params"]["pid"] != DEVICE_ID:
        fail("Wrong device ID in request")
    respond(request, ack, text.decode())


last_dev = time.monotonic() - 0.15
last_sys = time.monotonic() - 0.2
interval = None
while True:
    control = read_json("control.json", {})
    if control.get("die_on") == NR:
        sys.exit(3)
    if control.get("drop") == NR:
        log(t="drop", n=NR)
        out("Disconnected")
        sys.exit(0)
    if control.get("devsta_s", 0.25) != interval:
        interval = control.get("devsta_s", 0.25)
        log(t="tick", devsta_s=interval)
    now = time.monotonic()
    if now - last_dev >= interval:
        last_dev = now
        if control.get("mute") != NR:
            emit_devsta(control)
    if now - last_sys >= control.get("syssta_s", 0.4):
        last_sys = now
        if control.get("mute") != NR:
            emit_syssta()
    if select.select([0], [], [], 0.05)[0]:
        data = os.read(0, 65536)
        if not data:
            sys.exit(0)
        inbuf += data
        while b"\n" in inbuf:
            line, _, inbuf = inbuf.partition(b"\n")
            handle(line.decode().strip())
'''

CONFIG = {
    "target": {"humi": {"targetDay": 65, "targetNight": 40, "deadband": 8},
               "temp": {"targetDay": 26, "targetNight": 22, "deadband": 3},
               "co2": {"targetDay": 800, "targetNight": 800, "deadband": 100},
               "dayTime": {"startTime": 28800, "endTime": 72000}},
    "device": {"light": {"mLevel": 10},
               "fan": {"mOnOff": 1, "mLevel": 1, "maxSpeed": 1},
               "blower": {"modeType": 8, "mOnOff": 1, "mLevel": 25, "maxSpeed": 25,
                          "timePeriod": [{"enabled": 1, "startTime": 28800, "endTime": 72000}]},
               "humidifier": {"modeType": 4, "mLevel": 1},
               "dehumidifier": {"modeType": 4, "mOnOff": 1},
               "ps4": {"O1": {"mOnOff": 1, "tempAdd": 1},
                       "O2": {"mOnOff": 1},
                       "O3": {"modeType": 1, "mOnOff": 1, "timePeriod": [{"enabled": 1, "startTime": 28800}]},
                       "O4": {"mOnOff": 1, "tempAdd": 1, "humiAdd": 2,
                              "cycleTime": {"openDur": 10, "closeDur": 12, "times": 3, "weekmask": 127},
                              "timePeriod": [{"enabled": 0, "startTime": 0, "endTime": 60, "weekmask": 127}]}}},
    "alarm": {"temp": {"min": 16, "max": 32}},
    "system": {"scroff": 60, "alarmTone": 1},
}


class Partner:
    """A simulated gatttool in directory/bin. PATH must contain this bin first."""

    def __init__(self, directory, config=None):
        self.directory = Path(directory)
        self.bin = self.directory / "bin"
        self.bin.mkdir(parents=True)
        script = (PARTNER.replace("@PYTHON@", sys.executable).replace("@APP@", str(APP))
                  .replace("@DIR@", str(self.directory)).replace("@DEVICE_ID@", DEVICE_ID))
        tool = self.bin / "gatttool"
        tool.write_text(script)
        tool.chmod(0o700)
        self.write("state.json", {"config": json.loads(json.dumps(config or CONFIG)), "connections": 0})
        self.write("control.json", {})

    def write(self, name, obj):
        tmp = self.directory / (name + ".tmp")
        tmp.write_text(json.dumps(obj))
        os.replace(tmp, self.directory / name)

    def control(self, **values):
        try:
            current = json.loads((self.directory / "control.json").read_text())
        except (OSError, ValueError):
            current = {}
        current.update(values)
        self.write("control.json", current)

    def state(self):
        return json.loads((self.directory / "state.json").read_text())

    def config_keys(self):
        return self.state()["config"]

    def connections(self):
        return self.state()["connections"]

    def events(self, kind=None):
        try:
            text = (self.directory / "protocol.jsonl").read_text()
        except OSError:
            return []
        lines_list = [json.loads(line_text) for line_text in text.splitlines() if line_text.endswith("}")]
        return [e for e in lines_list if kind is None or e["t"] == kind]

    def requests(self, method=None):
        return [e["request"] for e in self.events("request") if method is None or e["request"]["method"] == method]

    def wait_tick(self, seconds, timeout=10):
        """Wait for the partner to report that it has adopted the reporting interval."""
        wait_for(lambda: any(e["devsta_s"] == seconds for e in self.events("tick")), timeout, "reporting interval")

    def error(self):
        return self.events("error")
