"""Read the own controller's configuration response when the app opens a new connection, on the Pi."""
import argparse
import json
import os
import re
import select
import struct
import subprocess
import sys
import time

from ble_status import MAC, MAX_CONFIG_BYTES, SystemFragments, config_sample


SNOOP_HEADER = struct.Struct(">8sII")
SNOOP_RECORD = struct.Struct(">IIIIQ")


class ConfigReceiver:
    """Track only ACL reception from the freshly matched public BLE address."""

    def __init__(self, address, notify_handle, serial):
        self.address = bytes.fromhex(address.replace(":", ""))[::-1]
        self.attribute = struct.pack("<BH", 0x1b, notify_handle)
        self.serial = serial
        self.reset(None)

    def reset(self, handle):
        self.handle = handle
        self.att = bytearray()
        self.size = 0
        self.fragments = SystemFragments(MAX_CONFIG_BYTES, 15)

    def event(self, packet):
        if len(packet) < 3 or len(packet) != 2 + packet[1]:
            return
        if packet[0] == 0x05 and len(packet) == 6 and packet[2] == 0:
            if int.from_bytes(packet[3:5], "little") == self.handle:
                self.reset(None)
        elif packet[0] == 0x3e and packet[2] in (0x01, 0x0a, 0x29) and len(packet) >= 14 and packet[3] == 0:
            handle = int.from_bytes(packet[4:6], "little")
            if packet[7] in (0, 2) and packet[8:14] == self.address:
                self.reset(handle)
            elif handle == self.handle:
                self.reset(None)

    def receive(self, packet, now, monotonic):
        if self.handle is None or len(packet) < 4:
            return None
        flags, length = struct.unpack_from("<HH", packet)
        if flags & 0xfff != self.handle or length != len(packet) - 4:
            return None
        boundary = (flags >> 12) & 3
        if boundary in (0, 2):
            self.size = 0
            self.att.clear()
            if len(packet) < 8:
                return None
            size, channel = struct.unpack_from("<HH", packet, 4)
            if channel != 4 or not 3 < size <= 517:
                return None
            self.size = size
            self.att.extend(packet[8:])
        elif boundary == 1 and self.size:
            self.att.extend(packet[4:])
        else:
            return None
        if len(self.att) < self.size:
            return None
        complete = len(self.att) == self.size and self.att.startswith(self.attribute)
        self.size = 0
        if not complete:
            return None
        payload = bytes(self.att[3:])
        if payload.startswith(b"\xaa\xaa"):
            payload = self.fragments.feed(payload, monotonic)
        if payload:
            return config_sample(payload, self.serial, now, None, 15)
        return None


def read_exact(fd, size, deadline):
    data = bytearray()
    while len(data) < size:
        remaining = deadline - time.monotonic()
        if remaining <= 0 or not select.select([fd], [], [], remaining)[0]:
            raise TimeoutError("No matching new app configuration within the time window")
        part = os.read(fd, size - len(data))
        if not part:
            raise ConnectionError("BlueZ monitor exited. Check the adapter and monitor permission.")
        data.extend(part)
    return data


def read_config(fd, adapter, receiver, deadline, *, signal_ready=False):
    if SNOOP_HEADER.unpack(read_exact(fd, SNOOP_HEADER.size, deadline)) != (b"btsnoop\0", 1, 2001):
        raise ValueError("Unexpected BlueZ monitor format")
    if signal_ready:
        print('{"ready":true}', flush=True)
    while True:
        original, size, flags, _, _ = SNOOP_RECORD.unpack(read_exact(fd, SNOOP_RECORD.size, deadline))
        if size > 131072 or original < size:
            raise ValueError("Invalid monitor record size")
        packet = read_exact(fd, size, deadline)
        if flags >> 16 != adapter or original != size:
            continue
        opcode = flags & 0xffff
        if opcode == 3:
            receiver.event(packet)
        elif opcode == 5:
            row = receiver.receive(packet, time.time(), time.monotonic())
            if row:
                return row


def monitor(args):
    index = int(args.adapter[3:])
    receiver = ConfigReceiver(args.address, args.notify_handle, args.device_id)
    reader, writer = os.pipe()
    with os.fdopen(reader, "rb", buffering=0) as stream:
        try:
            process = subprocess.Popen(["btmon", "-i", str(index), "-w", f"/proc/self/fd/{writer}"],
                                       pass_fds=(writer,), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        finally:
            os.close(writer)
        try:
            return read_config(stream.fileno(), index, receiver, time.monotonic() + args.duration,
                               signal_ready=args.ready_signal)
        finally:
            process.terminate()
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--address", required=True)
    parser.add_argument("--device-id", required=True)
    parser.add_argument("--adapter", default="hci0")
    parser.add_argument("--notify-handle", type=lambda value: int(value, 0), default=0x002a,
                        help="Value handle of FF01 from the GATT exploration (firmware 3.8: 0x002a)")
    parser.add_argument("--duration", type=int, default=90, help="Time window, 8-600 seconds")
    parser.add_argument("--ready-signal", action="store_true",
                        help="After opening the monitor, print an extra JSON line with ready=true")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--execute", action="store_true")
    args = parser.parse_args()
    if not MAC.fullmatch(args.address) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", args.device_id):
        parser.error("Provide the public BLE address and the exact device ID")
    if not re.fullmatch(r"hci[0-9]{1,5}", args.adapter) or not 1 <= args.notify_handle <= 0xffff or not 8 <= args.duration <= 600:
        parser.error("Invalid adapter, notify handle or duration")
    if not args.execute:
        print(json.dumps({"dry_run": True, "method": "getConfigFile", "duration_s": args.duration}))
        return 0
    try:
        print(json.dumps(monitor(args), ensure_ascii=False))
    except (OSError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
