#!/usr/bin/env python3
"""Try SAM protection policy bit 0x8 (lower charge voltage, "CTT"). Needs root.

  sudo ./ctt_test.py          compare values with mask 0, 8 and 0 again (3 min)
  sudo ./ctt_test.py full     charge to full with mask 8, then clear the bit and
                              watch whether charging goes on (1-2 h, on AC)
  sudo ./ctt_test.py normal   charge to full with mask 0, for comparison

The sp6-charge daemon is stopped meanwhile, as it would clear the bit.
The mask is only held in the controller's RAM.
"""
import ctypes as C
import fcntl
import importlib.util
import os
import signal
import struct
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SERVICE = "sp6-charge"
SYSFS = "/sys/class/power_supply/BAT1/"
WAIT = 60                                    # seconds per step

sys.dont_write_bytecode = True               # no root-owned __pycache__
spec = importlib.util.spec_from_file_location("sp6", HERE + "/sp6_charge.py")
sp6 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sp6)


def query(fd, cid):
    """Read-only battery request: TC 0x02, instance 1."""
    reply = C.create_string_buffer(256)
    rq = sp6.Request(tc=0x02, tid=1, cid=cid, iid=1, flags=1,
                     r_data=C.addressof(reply), r_len=len(reply))
    fcntl.ioctl(fd, sp6.IOCTL_REQUEST, rq)
    if rq.status:
        raise OSError(-rq.status, os.strerror(-rq.status))
    return reply.raw[:rq.r_len]


def values(fd):
    out = {}
    try:
        bix = query(fd, 0x02)                # static information
        out["full capacity (SAM)"] = struct.unpack_from("<I", bix, 9)[0]
        bst = query(fd, 0x03)                # state
        _, rate, remaining, voltage = struct.unpack_from("<IIII", bst)
        out["remaining (SAM)"], out["voltage mV (SAM)"] = remaining, voltage
        out["rate (SAM)"] = rate
    except (OSError, struct.error) as e:
        print(f"  SAM battery query failed: {e}")
    for name in ("energy_full", "voltage_now", "capacity", "status"):
        with open(SYSFS + name) as f:
            out[name] = f.read().strip()
    return out


def step(fd, mask):
    sp6.set_limit(fd, mask)                  # sends the u16 mask as is
    print(f"\nmask {mask:#x} accepted, waiting {WAIT} s ...", flush=True)
    time.sleep(WAIT)
    result = values(fd)
    for key, value in result.items():
        print(f"  {key:22} {value}")
    return result


def compare(fd):
    before, with_bit, after = step(fd, 0), step(fd, 8), step(fd, 0)
    print(f"\n{'':22} {'mask 0':>12} {'mask 8':>12} {'mask 0':>12}")
    for key in before:
        print(f"{key:22} {before[key]!s:>12} "
              f"{with_bit.get(key, '-')!s:>12} {after.get(key, '-')!s:>12}")


def row(fd):
    v = values(fd)
    line = (f"{time.strftime('%H:%M:%S')}  {v['capacity']:>3} %  {v['status']:<13}"
            f" {int(v['voltage_now']) / 1e6:.3f} V  full {v['energy_full']}"
            f"  remaining(SAM) {v.get('remaining (SAM)', '-')}"
            f"  rate(SAM) {v.get('rate (SAM)', '-')}")
    print(line, flush=True)
    return v


def full_test(fd, mask):
    sp6.set_limit(fd, mask)
    print(f"phase 1: mask {mask:#x}, charging until full (keep AC plugged in)")
    idle = 0
    while idle < 5:                          # five idle minutes in a row
        v = row(fd)
        full = v["status"] == "Full" or (
            v["status"] != "Discharging" and int(v["capacity"]) >= 95
            and v.get("rate (SAM)") == 0)
        idle = idle + 1 if full else 0
        time.sleep(WAIT)
    if not mask:
        return
    top = row(fd)
    sp6.set_limit(fd, 0)
    print("\nphase 2: bit cleared (mask 0), watching for 15 minutes")
    for _ in range(15):
        time.sleep(WAIT)
        last = row(fd)
    rise = (int(last["voltage_now"]) - int(top["voltage_now"])) / 1000
    print(f"\nvoltage change after clearing the bit: {rise:+.0f} mV")


def main():
    if sys.argv[1:] not in ([], ["full"], ["normal"]):
        sys.exit(__doc__)
    if os.geteuid() != 0:
        sys.exit("run with sudo")
    daemon = subprocess.run(["systemctl", "is-active", "--quiet", SERVICE]).returncode == 0
    for sig in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, lambda *_: sys.exit(1))
    fd = None
    try:
        if daemon:
            subprocess.run(["systemctl", "stop", SERVICE], check=True)
        if not os.path.exists(sp6.DEVICE):
            subprocess.run(["modprobe", "surface_aggregator_cdev"], check=True)
            subprocess.run(["udevadm", "settle"], check=False)
        fd = os.open(sp6.DEVICE, os.O_RDWR)
        if sys.argv[1:]:
            full_test(fd, 8 if sys.argv[1] == "full" else 0)
        else:
            compare(fd)
    finally:
        try:
            if fd is not None:
                sp6.set_limit(fd, 0 if daemon else sp6.uefi_setting())
                os.close(fd)
        finally:
            if daemon:
                subprocess.run(["systemctl", "start", SERVICE], check=False)
                print("\ndaemon restarted")


if __name__ == "__main__":
    main()
