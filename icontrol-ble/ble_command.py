"""Send encrypted requests to your own MH-CB43 with BlueZ: read the configuration and set a numeric value."""
import argparse
from collections import deque
import contextlib
from datetime import datetime, timezone
import json
import math
import os
import re
import stat
import subprocess
import sys
import time

from aes128 import decrypt_cbc, encrypt_cbc
from ble_status import BASE, FRAGMENT_HEADER, MAC, MAX_CONFIG_BYTES, Session, config_fields, crc16_modbus


MAX_FRAGMENT = 400
REPLY_SECONDS = 15
STEP_SECONDS = 8
PAUSE_SECONDS = 1.5
KEY_ENV = ("ICONTROL_BLE_KEY", "ICONTROL_BLE_IV")
SEGMENT = re.compile(r"[A-Za-z0-9_]+")
# Never write the level field of a dehumidifier: the level changes only through mLevel.
FORBIDDEN_PREFIX = ["device", "dehumidifier", "level"]
RESERVED_PARAMS = ("pid", "keyPath")
NOTIFICATION = re.compile(r"Notification handle = 0x([0-9a-f]+) value:\s*([0-9a-f ]+)$", re.I)


class CommandError(Exception):
    """Error after a write command was sent. The result so far belongs on stdout."""

    def __init__(self, message, result):
        super().__init__(message)
        self.result = result


def printable_ascii(text, length=16):
    return len(text) == length and all(0x20 <= ord(c) < 0x7f for c in text)


def read_key_file(path):
    fd = os.open(path, os.O_RDONLY)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise ValueError("The key file is not a regular file")
        if info.st_mode & 0o077:
            raise ValueError("The key file must not be readable by group or others (chmod 600)")
        raw = os.read(fd, 257)
    finally:
        os.close(fd)
    if len(raw) > 256:
        raise ValueError("The key file is too large")
    try:
        text = raw.decode("ascii")
    except UnicodeDecodeError:
        raise ValueError("The key file may contain only ASCII characters") from None
    lines = text[:-1].split("\n") if text.endswith("\n") else text.split("\n")
    if len(lines) != 2:
        raise ValueError("The key file needs exactly two lines: key, initialization vector")
    return lines


def load_key(path):
    """Load key and initialization vector as bytes. The values never appear in any message."""
    if path:
        values = read_key_file(path)
        source = "key file"
    else:
        values = [os.environ.get(name) for name in KEY_ENV]
        source = "environment variables"
        if None in values:
            raise ValueError("Key missing: provide --key-file or " + " and ".join(KEY_ENV))
    for label, value in zip(("Key", "Initialization vector"), values):
        if not printable_ascii(value):
            raise ValueError(f"{label} from {source}: exactly 16 printable ASCII characters expected")
    return values[0].encode("ascii"), values[1].encode("ascii")


def request_bytes(method, params):
    return json.dumps({"method": method, "params": params}, separators=(",", ":")).encode()


def build_frames(plain, key, iv):
    """Encrypt the request and split it into variant 2 frames of at most 400 bytes of ciphertext."""
    cipher = encrypt_cbc(key, iv, plain)
    checksum = crc16_modbus(cipher)
    frames = []
    for offset in range(0, len(cipher), MAX_FRAGMENT):
        part = cipher[offset:offset + MAX_FRAGMENT]
        frame = FRAGMENT_HEADER.pack(0xaaaa, 3, 14 + len(part), 2, checksum, len(cipher), offset, len(part)) + part
        frames.append(frame + crc16_modbus(frame).to_bytes(2, "big"))
    return frames


class Fragments:
    """Collect fragment sequences of variants 1 and 2 and return them with their variant."""

    def __init__(self, byte_limit=MAX_CONFIG_BYTES + 32, seconds=15, max_pending=3):
        self.byte_limit = byte_limit
        self.seconds = seconds
        self.max_pending = max_pending
        self.pending = {}

    def feed(self, frame, now):
        if not 22 < len(frame) <= 514:
            return None
        magic, kind, size, variant, payload_crc, total, offset, count = FRAGMENT_HEADER.unpack_from(frame)
        if (magic, kind) != (0xaaaa, 3) or variant not in (1, 2):
            return None
        if size != len(frame) - 8 or count != len(frame) - FRAGMENT_HEADER.size - 2:
            return None
        if total > self.byte_limit or offset + count > total:
            return None
        if crc16_modbus(frame[:-2]) != int.from_bytes(frame[-2:], "big"):
            return None
        key = (variant, payload_crc, total)
        if offset == 0:
            self.pending.pop(key, None)
            if len(self.pending) >= self.max_pending:
                del self.pending[next(iter(self.pending))]
            self.pending[key] = (now, bytearray())
        if key not in self.pending:
            return None
        started, body = self.pending[key]
        if now - started > self.seconds:
            del self.pending[key]
            return None
        if offset != len(body):
            return None
        body.extend(frame[FRAGMENT_HEADER.size:-2])
        if len(body) < total:
            return None
        del self.pending[key]
        if crc16_modbus(body) != payload_crc:
            return None
        return variant, bytes(body)


def parse_path(text):
    segments = text.split(".")
    if not all(SEGMENT.fullmatch(segment) for segment in segments):
        raise ValueError("The path consists of segments of [A-Za-z0-9_] separated by dots")
    if segments[:3] == FORBIDDEN_PREFIX:
        raise ValueError("device.dehumidifier.level is never written, the level changes only through mLevel")
    if segments[-1] in RESERVED_PARAMS:
        raise ValueError(f"The last path key must not be named {segments[-1]}")
    return segments


def parse_value(text):
    try:
        value = json.loads(text)
    except ValueError:
        raise ValueError("VALUE must be a JSON number") from None
    if type(value) not in (int, float) or not math.isfinite(value) or abs(value) > 1e12:
        raise ValueError("VALUE must be a finite number up to 1e12 (no text, objects or booleans)")
    return value


def lookup(config, segments):
    """Read the number at the path in configFile. The path must exist and must not cross a list."""
    node = config
    for number, segment in enumerate(segments):
        if isinstance(node, list):
            raise ValueError("Paths through lists (for example timePeriod) are not supported in this version")
        if not isinstance(node, dict) or segment not in node:
            raise ValueError("The path " + ".".join(segments[:number + 1]) + " does not exist in the configuration")
        node = node[segment]
    if type(node) not in (int, float) or not math.isfinite(node):
        raise ValueError("There is no number at the path. This version writes numeric values only")
    return node


def fit_value(old, new):
    """Integer fields stay integers. A fractional number for an integer field is an error."""
    if type(old) is int and type(new) is float:
        if not new.is_integer():
            raise ValueError("The field is an integer, the value has decimal places")
        return int(new)
    return new


def timestamp(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat(timespec="milliseconds")


class Link:
    """A gatttool session with resolved handles. Notifications are kept while waiting for acknowledgements."""

    def __init__(self, session, key, iv):
        self.session = session
        self.key = key
        self.iv = iv
        self.inbox = deque()
        self.fragments = Fragments()
        self.notify_handle = self.write_handle = self.mtu = None
        # Optional: messages that arrive while waiting for a reply and do not belong to it.
        self.on_frame = None

    def send_line(self, command):
        self.session.process.stdin.write((command + "\n").encode())
        self.session.process.stdin.flush()

    def collect(self, line):
        hit = NOTIFICATION.search(line)
        if not hit:
            return False
        if self.notify_handle is not None and int(hit[1], 16) == self.notify_handle:
            try:
                self.inbox.append(bytes.fromhex(hit[2]))
            except ValueError:
                pass
        return True

    def command(self, command, pattern):
        self.send_line(command)
        deadline = time.monotonic() + STEP_SECONDS
        while True:
            line = self.session.line(deadline)
            match = re.search(pattern, line, flags=re.I)
            if match:
                return match
            if self.collect(line):
                continue
            if re.search(r"Error:|connect error:|Disconnected|Invalid handle", line, re.I):
                raise ConnectionError(f"BlueZ reported an error during {command.split()[0]}")

    def characteristics(self, start, end):
        self.send_line(f"characteristics {start} {end}")
        pattern = re.compile(r"handle: 0x[0-9a-f]+, char properties: (0x[0-9a-f]+), char value handle: "
                             r"(0x[0-9a-f]+), uuid: 0000ff0([12])" + BASE, re.I)
        found = {}
        deadline = time.monotonic() + STEP_SECONDS
        while len(found) < 2:
            try:
                line = self.session.line(deadline)
            except TimeoutError:
                raise TimeoutError("FF01 or FF02 not found in service 00ff in time") from None
            match = pattern.search(line)
            if match:
                found[match[3]] = (int(match[1], 16), int(match[2], 16))
            elif re.search(r"Error:|connect error:|Disconnected|Invalid handle", line, re.I):
                raise ConnectionError("BlueZ reported an error during characteristics")
        return found["1"], found["2"]

    def next_frame(self, deadline):
        """Return the next complete JSON message from ff01, decrypted for variant 2."""
        while True:
            while not self.inbox:
                line = self.session.line(deadline)
                if "Disconnected" in line:
                    raise ConnectionError("Bluetooth connection lost")
                self.collect(line)
            payload = self.inbox.popleft()
            if len(payload) > self.mtu - 3:
                continue
            body = payload
            if payload.startswith(b"\xaa\xaa"):
                done = self.fragments.feed(payload, time.monotonic())
                if done is None:
                    continue
                variant, body = done
                if variant == 2:
                    try:
                        body = decrypt_cbc(self.key, self.iv, body)
                    except ValueError:
                        continue
            elif not payload.startswith(b"{"):
                continue
            try:
                frame = json.loads(body)
            except (ValueError, RecursionError):
                continue
            if isinstance(frame, dict):
                return frame

    def order(self, method, params, device_id):
        """Send a request and wait for the reply of the same method for the own device ID."""
        for frame in build_frames(request_bytes(method, params), self.key, self.iv):
            if len(frame) + 3 > self.mtu:
                raise ValueError("The negotiated MTU is too small for the frames")
            self.command(f"char-write-req 0x{self.write_handle:04x} {frame.hex()}",
                         "Characteristic value was written successfully")
        deadline = time.monotonic() + REPLY_SECONDS
        try:
            while True:
                frame = self.next_frame(deadline)
                if frame.get("method") == method and frame.get("pid") == device_id:
                    return frame, time.time()
                if self.on_frame is not None:
                    self.on_frame(frame)
        except TimeoutError:
            raise TimeoutError(f"No reply to {method} within {REPLY_SECONDS} s or the time budget") from None

    def configuration(self, device_id):
        frame, received = self.order("getConfigFile", {"pid": device_id}, device_id)
        data = frame.get("data")
        if frame.get("code") != 200 or not isinstance(data, dict) or not isinstance(data.get("configFile"), dict) \
                or type(frame.get("UTC")) is not int:
            raise ValueError(f"getConfigFile unsuccessful (code={frame.get('code')})")
        return frame, received


@contextlib.contextmanager
def connection(args, limit, key, iv, session_factory=Session):
    command = ["stdbuf", "-oL", "gatttool", "-i", args.adapter, "-b", args.address, "-t", "public", "-I"]
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          env=dict(os.environ, LC_ALL="C")) as process:
        try:
            link = Link(session_factory(process, limit), key, iv)
            link.command("connect", r"Connection successful")
            svc = link.command("primary", r"attr handle: (0x[0-9a-f]+), end grp handle: (0x[0-9a-f]+) "
                               r"uuid: 000000ff" + BASE)
            (read_props, read_handle), (write_props, write_handle) = link.characteristics(svc[1], svc[2])
            if not read_props & 0x10:
                raise ValueError("FF01 does not support notifications")
            if not write_props & 0x08:
                raise ValueError("FF02 does not support Write Request")
            descriptor = f"0x{read_handle + 1:04x}"
            if read_handle + 1 > int(svc[2], 16):
                raise ValueError("No room for the CCCD in the detected service")
            link.command(f"char-desc {descriptor} {descriptor}", r"handle: " + descriptor + r", uuid: 00002902" + BASE)
            link.mtu = int(link.command("mtu 517", r"MTU was exchanged successfully: (\d+)")[1])
            if link.mtu <= 23:
                raise ValueError("The default MTU yields incomplete JSON on the tested model")
            link.notify_handle, link.write_handle = read_handle, write_handle
            link.command(f"char-write-req {descriptor} 0100", "Characteristic value was written successfully")
            yield link
        finally:
            process.terminate()
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


def read_configuration(args, limit, key, iv):
    with connection(args, limit, key, iv) as link:
        frame, received = link.configuration(args.device_id)
        return frame, received, link.mtu


def show_configuration(args, limit, key, iv):
    frame, received, mtu = read_configuration(args, limit, key, iv)
    fields = config_fields(frame["data"])
    if fields is None and not args.raw:
        raise ValueError("The configuration contains no evaluable climate targets or device fields")
    row = {"received_utc": timestamp(received), "device_time_unix": frame["UTC"], **(fields or {}), "mtu": mtu}
    if args.raw:
        row["config_raw"] = frame["data"]["configFile"]
    return row


def set_field(args, segments, value, limit, key, iv):
    result = {"path": args.set[0], "desired": value}
    with connection(args, limit, key, iv) as link:
        frame, received = link.configuration(args.device_id)
        old = lookup(frame["data"]["configFile"], segments)
        value = fit_value(old, value)
        result.update(desired=value, before=old, device_time_before_unix=frame["UTC"], received_utc=timestamp(received))
        if old == value:
            return dict(result, after=old, write_sent=False, code=None, confirmed=True,
                        device_time_after_unix=frame["UTC"])
        result.update(after=None, write_sent=True, code=None, confirmed=False)
        params = {"pid": args.device_id, "keyPath": segments, segments[-1]: value}
        try:
            reply, _ = link.order("setConfigField", params, args.device_id)
        except (OSError, ValueError) as error:
            raise CommandError(f"Write command possibly sent, but no acknowledgement ({error}). "
                                "Device state unknown, do not retry blindly", result) from error
    result["code"] = reply.get("code")
    if reply.get("code") != 200:
        raise CommandError(f"setConfigField rejected by the controller (code={reply.get('code')}, "
                            f"msg={reply.get('msg')!r})", result)
    time.sleep(max(0, min(PAUSE_SECONDS, limit - time.monotonic())))
    try:
        frame, received, _ = read_configuration(args, limit, key, iv)
        now = lookup(frame["data"]["configFile"], segments)
    except (OSError, ValueError) as error:
        raise CommandError(f"Write command confirmed (code 200), readback on a new connection failed ({error})",
                            result) from error
    result.update(after=now, device_time_after_unix=frame["UTC"], confirmed=now == value)
    if not result["confirmed"]:
        raise CommandError("Readback on a new connection differs from the value that was set", result)
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--address", required=True, help="Public BLE address of your own controller")
    p.add_argument("--device-id", required=True, help="Exact device ID of your own controller")
    p.add_argument("--adapter", default="hci0")
    p.add_argument("--duration", type=int, default=60, help="Total time including connections, 8-600 s")
    p.add_argument("--key-file", metavar="PATH",
                   help="Two lines: key, initialization vector (16 ASCII characters each), readable by the owner only. "
                        "Alternatively ICONTROL_BLE_KEY and ICONTROL_BLE_IV")
    command_group = p.add_mutually_exclusive_group(required=True)
    command_group.add_argument("--config", action="store_true", help="Send getConfigFile and evaluate it")
    command_group.add_argument("--set", nargs=2, metavar=("PATH", "VALUE"),
                         help="Set the number at the path below configFile, for example target.humi.targetDay 66")
    p.add_argument("--raw", action="store_true", help="With --config, additionally the unmodified configFile")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--dry-run", action="store_true")
    g.add_argument("--execute", action="store_true")
    a = p.parse_args()
    if not MAC.fullmatch(a.address) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", a.device_id):
        p.error("Invalid BLE address or device ID")
    if not re.fullmatch(r"hci[0-9]+", a.adapter) or not 8 <= a.duration <= 600:
        p.error("Invalid adapter or time limit")
    if a.raw and not a.config:
        p.error("--raw belongs to --config")
    segments = value = None
    if a.set:
        try:
            segments, value = parse_path(a.set[0]), parse_value(a.set[1])
        except ValueError as error:
            p.error(str(error))
    if not a.execute:
        preview = {"dry_run": True, "duration_s": a.duration, "cccd": "0x2902", "writes_to": "0xff02"}
        if a.config:
            preview["method"] = "getConfigFile"
        else:
            preview.update(methods=["getConfigFile", "setConfigField", "getConfigFile"], path=a.set[0],
                           value=value, verify_on_new_connection=True)
        print(json.dumps(preview))
        return 0
    limit = time.monotonic() + a.duration
    try:
        key, iv = load_key(a.key_file)
        if a.config:
            result = show_configuration(a, limit, key, iv)
        else:
            result = set_field(a, segments, value, limit, key, iv)
    except CommandError as error:
        print(json.dumps(error.result, ensure_ascii=False), flush=True)
        print(str(error), file=sys.stderr)
        return 2
    except (OSError, RuntimeError, ValueError) as error:
        print(str(error), file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
