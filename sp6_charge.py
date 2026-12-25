#!/usr/bin/python3 -I
"""Surface Pro 6 charge daemon. Runs as root (sp6-charge.service).

  sp6_charge.py [LOW HIGH]      automatic mode: 50 % limit on at HIGH,
                                off again at LOW (default 75 80)

Controlled without sudo through sp6-limit and sp6-auto, via a socket that
only root and the service's group may use. Commands: status, 50, 100,
100low (100 % with a lower charge voltage), auto-on, auto-off. The chosen mode survives restarts. On stop, the UEFI
setting is applied again.

The limit is switched with the request the UEFI (MsProtectionPolicyDxe) sends
on every boot: SAM TC 0x01, CID 0x2f, u16 policy mask (bit 0 = battery limit,
bit 3 = lower charge voltage).
Above 50 % an active limit discharges the battery even on AC.
"""
import ctypes as C
import fcntl
import os
import signal
import socket
import struct
import subprocess
import sys
import time

DEVICE = "/dev/surface/aggregator"
SOCKET = "/run/sp6-charge/control"
MODE_FILE = "/var/lib/sp6-charge/mode"       # "auto" or one of FIXED
CAPACITY = "/sys/class/power_supply/BAT1/capacity"
UEFI_VAR = ("/sys/firmware/efi/efivars/"
            "BatteryLimitEnable-41d9f172-a9e9-4f9f-81a9-133e2d5902d4")
INTERVAL = 30                                # seconds
LOW_VOLTAGE = 0x8                            # policy bit, see README
FIXED = ("50", "100", "100low")


class Request(C.Structure):                  # struct ssam_cdev_request
    _pack_ = 1
    _fields_ = [
        ("tc", C.c_uint8), ("tid", C.c_uint8), ("cid", C.c_uint8), ("iid", C.c_uint8),
        ("flags", C.c_uint16), ("status", C.c_int16),
        ("p_data", C.c_uint64), ("p_len", C.c_uint16), ("p_pad", C.c_uint8 * 6),
        ("r_data", C.c_uint64), ("r_len", C.c_uint16), ("r_pad", C.c_uint8 * 6),
    ]


# _IOWR(0xA5, 1, struct ssam_cdev_request)
IOCTL_REQUEST = (3 << 30) | (C.sizeof(Request) << 16) | (0xA5 << 8) | 1


def set_limit(fd, mask):
    payload = C.create_string_buffer(struct.pack("<H", mask), 2)
    reply = C.create_string_buffer(16)
    rq = Request(tc=0x01, tid=1, cid=0x2F, iid=0, flags=1,     # 1 = has response
                 p_data=C.addressof(payload), p_len=2,
                 r_data=C.addressof(reply), r_len=len(reply))
    fcntl.ioctl(fd, IOCTL_REQUEST, rq)
    if rq.status:
        raise OSError(-rq.status, os.strerror(-rq.status))
    if rq.r_len != 4 or any(reply.raw[:4]):
        raise OSError(f"SAM rejected the request ({reply.raw[:rq.r_len].hex(' ')})")


def read_text(path):
    with open(path) as f:
        return f.read().strip()


def uefi_setting():
    try:
        with open(UEFI_VAR, "rb") as f:
            return f.read()[4] == 1
    except (OSError, IndexError):
        return True                          # unknown: keep the battery protected


class Charger:
    def __init__(self, fd, low, high):
        self.fd, self.low, self.high = fd, low, high
        self.on = False              # auto starts by charging unless >= high
        self.logged = None
        try:
            self.mode = read_text(MODE_FILE)
        except OSError:
            self.mode = "auto"
        if self.mode not in ("auto", *FIXED):
            self.mode = "auto"

    def apply(self):
        """Send the wanted state; repeated calls also cover suspend/resume."""
        capacity = int(read_text(CAPACITY))
        if self.mode != "auto":
            self.on = self.mode == "50"
        elif capacity >= self.high:
            self.on = True
        elif capacity <= self.low:
            self.on = False
        set_limit(self.fd, LOW_VOLTAGE if self.mode == "100low" else self.on)
        state = (self.mode, self.on)
        if state != self.logged:
            print(f"{capacity} %: {self.status(capacity)}", flush=True)
            self.logged = state

    def status(self, capacity=None):
        if capacity is None:
            capacity = int(read_text(CAPACITY))
        auto = f"on ({self.low}-{self.high} %)" if self.mode == "auto" else "off"
        limit = "50 %" if self.on else "100 %"
        if self.mode == "100low":
            limit += " (low voltage)"
        return f"automatic {auto}, limit {limit}, battery {capacity} %"

    def command(self, word):
        if word in (*FIXED, "auto-on", "auto-off"):
            if word == "auto-on":
                self.mode = "auto"
            elif word == "auto-off":         # keep what is active right now
                if self.mode == "auto":
                    self.mode = "50" if self.on else "100"
            else:
                self.mode = word
            with open(MODE_FILE, "w") as f:
                f.write(self.mode + "\n")
            self.apply()
        elif word != "status":
            return "error: unknown command"
        return self.status()


def serve(charger, server):
    due = 0.0
    while True:
        if time.monotonic() >= due:
            try:
                charger.apply()
            except (OSError, ValueError) as e:
                print(f"retrying after error: {e}", file=sys.stderr, flush=True)
            due = time.monotonic() + INTERVAL
        server.settimeout(max(0.1, due - time.monotonic()))
        try:
            conn, _ = server.accept()
        except TimeoutError:
            continue
        with conn:
            conn.settimeout(2)
            try:
                word = conn.recv(32).decode("ascii", "replace").strip()
                try:
                    answer = charger.command(word)
                except (OSError, ValueError) as e:
                    answer = f"error: {e}"
                conn.sendall(answer.encode() + b"\n")
            except OSError:
                pass                         # client went away


def main():
    args = sys.argv[1:]
    if len(args) not in (0, 2) or not all(a.isdigit() for a in args):
        sys.exit(__doc__)
    low, high = map(int, args or (75, 80))
    if not 50 <= low < high <= 100:
        sys.exit("need 50 <= LOW < HIGH <= 100")
    if os.geteuid() != 0:
        sys.exit("this is the daemon; use sp6-limit or sp6-auto")
    if not os.path.exists(DEVICE):
        subprocess.run(["modprobe", "surface_aggregator_cdev"], check=True)
        subprocess.run(["udevadm", "settle"], check=False)
    fd = os.open(DEVICE, os.O_RDWR)
    try:
        os.unlink(SOCKET)                    # left over from a crash
    except FileNotFoundError:
        pass
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(SOCKET)
    os.chmod(SOCKET, 0o660)
    server.listen()
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    try:
        serve(Charger(fd, low, high), server)
    finally:
        set_limit(fd, uefi_setting())


if __name__ == "__main__":
    main()
