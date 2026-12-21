"""Small MQTT 3.1.1 client using only the standard library. One socket, no thread, driven by a select loop."""
from collections import deque, namedtuple
import socket
import ssl
import struct
import time


MAX_PACKET = 1 << 20
MAX_OUTPUT = 4 << 20
CONNACK_TEXT = {1: "Protocol version rejected", 2: "Client ID rejected", 3: "Server unavailable",
                4: "Invalid username or password", 5: "Not authorized"}
Message = namedtuple("Message", "topic payload retain qos")


class MqttError(ConnectionError):
    """The connection to the broker was lost or refused. The client is closed afterwards."""


def encode_length(number):
    """Remaining Length per MQTT 3.1.1: seven bits per byte, the top bit marks a continuation byte."""
    if not 0 <= number <= 268435455:
        raise ValueError("Packet too large for MQTT")
    out = bytearray()
    while True:
        number, digit = divmod(number, 128)
        out.append(digit | (128 if number else 0))
        if not number:
            return bytes(out)


def decode_length(data, start=1):
    """Read the Remaining Length at offset start: (value, byte count), or None if the packet is still incomplete."""
    value = 0
    for count in range(4):
        if start + count >= len(data):
            return None
        byte = data[start + count]
        value += (byte & 127) << (7 * count)
        if not byte & 128:
            return value, count + 1
    raise MqttError("Invalid packet length from broker")


def text(value):
    raw = value.encode("utf-8")
    if len(raw) > 65535:
        raise ValueError("MQTT text longer than 65535 bytes")
    return struct.pack(">H", len(raw)) + raw


def binary(value):
    raw = value if isinstance(value, bytes) else value.encode("utf-8")
    if len(raw) > 65535:
        raise ValueError("MQTT value longer than 65535 bytes")
    return struct.pack(">H", len(raw)) + raw


def packet(first, body=b""):
    return bytes([first]) + encode_length(len(body)) + body


def check_topic(topic, wildcards=False):
    if not topic or "\x00" in topic or len(topic.encode("utf-8")) > 65535:
        raise ValueError("Invalid MQTT topic")
    if not wildcards and ("+" in topic or "#" in topic):
        raise ValueError("Wildcards are not allowed when publishing")


class MqttClient:
    def __init__(self, host, port=1883, client_id="", username=None, password=None, keepalive=60, will=None,
                 tls=False, cafile=None, connect_timeout=5.0):
        """will is (topic, payload, retain) or None. keepalive 0 disables the monitoring."""
        if password and not username:
            raise ValueError("An MQTT password needs a username")
        if not 0 <= keepalive <= 65535:
            raise ValueError("Keepalive must be between 0 and 65535 s")
        if will:
            check_topic(will[0])
        self.host, self.port, self.client_id = host, port, client_id
        self.username, self.password, self.keepalive = username, password, keepalive
        self.will, self.tls, self.cafile, self.connect_timeout = will, tls, cafile, connect_timeout
        self.sock = None
        self.messages = deque()
        self.inbuf = bytearray()
        self.outbuf = bytearray()
        self.last_rx = self.last_tx = self.last_ping = 0.0
        self.packet_id = 0
        self.pending_subscribe = {}

    @property
    def connected(self):
        return self.sock is not None

    def fileno(self):
        return self.sock.fileno() if self.sock else -1

    def wants_write(self):
        return bool(self.outbuf)

    def connect_packet(self):
        flags = 0x02
        body = text("MQTT") + bytes([4])
        payload = text(self.client_id)
        if self.will:
            topic, message, retain = self.will
            flags |= 0x04 | (0x20 if retain else 0)
            payload += text(self.will[0]) + binary(message)
        if self.username is not None:
            flags |= 0x80
            payload += text(self.username)
            if self.password is not None:
                flags |= 0x40
                payload += binary(self.password)
        return packet(0x10, body + bytes([flags]) + struct.pack(">H", self.keepalive) + payload)

    def connect(self):
        """Connect and wait for CONNACK (blocking, at most connect_timeout per step). Non-blocking afterwards."""
        self.close()
        sock = socket.create_connection((self.host, self.port), timeout=self.connect_timeout)
        try:
            if self.tls:
                context = ssl.create_default_context(cafile=self.cafile)
                sock = context.wrap_socket(sock, server_hostname=self.host)
            sock.settimeout(self.connect_timeout)
            sock.sendall(self.connect_packet())
            data = bytearray()
            deadline = time.monotonic() + self.connect_timeout
            while len(data) < 4:
                if time.monotonic() > deadline:
                    raise MqttError("No reply from the broker to CONNECT")
                chunk = sock.recv(4 - len(data))
                if not chunk:
                    raise MqttError("Broker closed the connection after CONNECT")
                data += chunk
            if data[0] != 0x20 or data[1] != 2:
                raise MqttError("The broker did not answer with CONNACK")
            if data[3] != 0:
                raise MqttError("Broker refuses the login: " + CONNACK_TEXT.get(data[3], f"code {data[3]}"))
            sock.settimeout(0)
        except BaseException:
            sock.close()
            raise
        self.sock = sock
        self.inbuf.clear()
        self.outbuf.clear()
        self.messages.clear()
        self.pending_subscribe.clear()
        self.last_rx = self.last_tx = self.last_ping = time.monotonic()

    def next_id(self):
        self.packet_id = self.packet_id % 65535 + 1
        return self.packet_id

    def send(self, data):
        if self.sock is None:
            raise MqttError("No MQTT connection")
        self.outbuf += data
        if len(self.outbuf) > MAX_OUTPUT:
            self.fail("The broker no longer accepts data")
        self.flush()

    def publish(self, topic, payload, retain=False):
        check_topic(topic)
        raw = payload if isinstance(payload, bytes) else payload.encode("utf-8")
        self.send(packet(0x30 | (1 if retain else 0), text(topic) + raw))

    def subscribe(self, topic):
        check_topic(topic, wildcards=True)
        number = self.next_id()
        self.pending_subscribe[number] = topic
        self.send(packet(0x82, struct.pack(">H", number) + text(topic) + b"\x00"))

    def disconnect(self):
        """Send DISCONNECT and finish writing the output (briefly blocking). This does not trigger the will."""
        if self.sock is None:
            return
        try:
            self.sock.settimeout(2)
            self.sock.sendall(bytes(self.outbuf) + b"\xe0\x00")
        except OSError:
            pass
        self.close()

    def close(self):
        if self.sock is not None:
            try:
                self.sock.close()
            except OSError:
                pass
        self.sock = None
        self.outbuf.clear()
        self.inbuf.clear()

    def fail(self, reason):
        self.close()
        raise MqttError(reason)

    def flush(self):
        while self.outbuf and self.sock is not None:
            try:
                sent = self.sock.send(bytes(self.outbuf[:65536]))
            except (BlockingIOError, ssl.SSLWantWriteError, ssl.SSLWantReadError):
                return
            except OSError as error:
                self.fail(f"Sending to the broker failed ({error})")
            if not sent:
                return
            del self.outbuf[:sent]
            self.last_tx = time.monotonic()

    def receive(self):
        for _ in range(32):
            try:
                data = self.sock.recv(65536)
            except (BlockingIOError, ssl.SSLWantReadError, ssl.SSLWantWriteError):
                return
            except OSError as error:
                self.fail(f"Reading from the broker failed ({error})")
            if not data:
                self.fail("The broker closed the connection")
            self.inbuf += data
            self.last_rx = time.monotonic()
            self.parse()
            if self.sock is None:
                return

    def parse(self):
        while True:
            if not self.inbuf:
                return
            try:
                length = decode_length(self.inbuf)
            except MqttError as error:
                self.fail(str(error))
            if length is None:
                return
            size, used = length
            if size > MAX_PACKET:
                self.fail("Packet from the broker is too large")
            total = 1 + used + size
            if len(self.inbuf) < total:
                return
            first = self.inbuf[0]
            body = bytes(self.inbuf[1 + used:total])
            del self.inbuf[:total]
            self.handle(first, body)

    def handle(self, first, body):
        kind = first >> 4
        if kind == 3:
            self.handle_publish(first, body)
        elif kind == 9:
            if len(body) < 3:
                self.fail("Invalid SUBACK")
            topic = self.pending_subscribe.pop(struct.unpack(">H", body[:2])[0], None)
            if any(code == 0x80 for code in body[2:]):
                self.fail(f"The broker rejects the subscription {topic}")
        # PINGRESP (13), PUBACK (4) and everything else need nothing more: last_rx was already updated.

    def handle_publish(self, first, body):
        qos = (first >> 1) & 3
        if qos == 3 or len(body) < 2:
            self.fail("Invalid PUBLISH from broker")
        size = struct.unpack(">H", body[:2])[0]
        end = 2 + size
        if len(body) < end:
            self.fail("Invalid PUBLISH from broker")
        topic = body[2:end].decode("utf-8", errors="replace")
        if qos:
            if qos == 2 or len(body) < end + 2:
                self.fail("QoS 2 is not supported")
            self.send(packet(0x40, body[end:end + 2]))
            end += 2
        self.messages.append(Message(topic, body[end:], bool(first & 1), qos))

    def keepalive_step(self):
        if not self.keepalive:
            return
        now = time.monotonic()
        if now - self.last_rx > self.keepalive * 1.5:
            self.fail("Keepalive timeout: the broker does not answer")
        # Our own QoS 0 publishes trigger no reply from the broker. The PINGREQ therefore follows the last
        # receive, not the last send, otherwise the receive monitoring would expire.
        if now - max(self.last_rx, self.last_ping) >= self.keepalive / 2:
            self.last_ping = now
            self.send(b"\xc0\x00")

    def service(self):
        """Send pending output, read input and keep the keepalive. Raises MqttError on loss."""
        if self.sock is None:
            raise MqttError("No MQTT connection")
        self.flush()
        if self.sock is not None:
            self.receive()
        if self.sock is not None:
            self.keepalive_step()

    def pop_messages(self):
        out = list(self.messages)
        self.messages.clear()
        return out
