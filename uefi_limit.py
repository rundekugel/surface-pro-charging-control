#!/usr/bin/env python3
"""Surface UEFI "Battery Limit" (50 %) from Linux. Takes effect after a reboot.

  ./uefi_limit.py status
  sudo ./uefi_limit.py on|off
"""
import subprocess
import sys

VAR = ("/sys/firmware/efi/efivars/"
       "BatteryLimitEnable-41d9f172-a9e9-4f9f-81a9-133e2d5902d4")


def read():
    with open(VAR, "rb") as f:
        data = f.read()
    # 4 bytes attributes + value; first value byte is 0 or 1, the rest zero
    if len(data) not in (6, 8, 12) or data[:4] != b"\x07\0\0\0" \
            or data[4] > 1 or any(data[5:]):
        sys.exit(f"unexpected content, not touching it: {data.hex(' ')}")
    return data


def main():
    cmd = sys.argv[1:]
    if cmd not in (["status"], ["on"], ["off"]):
        sys.exit(__doc__)
    old = read()
    if cmd != ["status"]:
        new = old[:4] + bytes([cmd == ["on"]]) + old[5:]
        subprocess.run(["chattr", "-i", VAR], check=True)
        try:
            with open(VAR, "wb", buffering=0) as f:   # must be a single write
                f.write(new)
        finally:
            subprocess.run(["chattr", "+i", VAR], check=True)
    print("UEFI battery limit:", "on (50 %)" if read()[4] else "off")
    if cmd != ["status"]:
        print("Reboot for it to take effect.")


if __name__ == "__main__":
    main()
