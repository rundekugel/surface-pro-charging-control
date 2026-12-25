# Battery charge control for the Surface Pro 6 on Linux

Switch the firmware's 50 % battery limit at runtime, without a reboot into UEFI
and without `sudo`, or let a daemon keep the battery in a window.

The firmware only knows two states: **limit on (50 %)** and **limit off
(100 %)**. A custom value such as 80 % cannot be set in the controller; the
automatic mode approximates it by switching between the two.

## Tested on

- Surface Pro 6 (model 1796), UEFI 239.779.768
- Ubuntu-style system with systemd, kernel 6.8.0-155-generic, Secure Boot on

No custom kernel or module is needed: it uses `surface_aggregator_cdev`, which
is part of the mainline kernel. Other Surface models are untested.

## Other models

Checked by reading the UEFI firmware only, **not tested on a device**:

| Model | Status |
|---|---|
| Surface Pro 7 | same request as the Pro 6 according to its firmware, untested |
| Surface Pro 7+ | different format, not supported yet |

The Pro 7+ uses the same command ID (`0x2f`), but sends the mask as one byte
followed by `0x0f` and expects a 1-byte reply instead of 4 bytes.

The controller firmware of both models has not been examined, so thresholds and
behaviour may differ from the Pro 6.

## Install

```bash
sudo ./install.sh
```

This installs the daemon (`/usr/local/sbin/sp6_charge.py`), the two commands
(`/usr/local/bin/`) and the systemd service `sp6-charge`.

Members of your primary group may then control the daemon. To allow another
group instead, run `sudo ./install.sh GROUP`.

## Usage

| Command | Effect |
|---|---|
| `sp6-limit` | show mode, limit and battery level |
| `sp6-limit 50` | limit to 50 %, automatic off |
| `sp6-limit 100` | charge to 100 %, automatic off |
| `sp6-auto on` | automatic on |
| `sp6-auto off` | automatic off, keep the current limit |

The automatic mode turns the limit on at 80 % and off at 75 %. To change this,
edit the two numbers in the `ExecStart` line of `sp6-charge.service` (50 to
100) and run `sudo ./install.sh` again.

The chosen mode is kept across restarts. After installation it is automatic.

Log: `journalctl -u sp6-charge`

## Things to know

- **Above 50 %, an active limit discharges the battery even on AC.**
- **Battery wear:** because of this, the automatic mode cycles the battery
  while the device stays plugged in. With the 5.8 W measured here, a rough
  estimate is three full cycles a day when running around the clock. For a
  device that is mostly on AC, `sp6-limit 50` is gentler.
- **Suspend and power off:** the daemon cannot switch while the machine
  sleeps. With the limit off, it will probably charge to 100 %.
- **UEFI setting:** nothing is stored. After a reboot the UEFI setting
  applies until the daemon starts, and stopping the daemon restores it.

## How it works

On every boot the UEFI driver `MsProtectionPolicyDxe` tells the Surface
Aggregator Module (SAM) whether the battery limit is enabled. The daemon sends
the same request from Linux:

| Field | Value |
|---|---|
| target category | `0x01` (SAM) |
| target / instance ID | `1` / `0` |
| command ID | `0x2f` |
| payload | `u16` policy mask: `1` limit on, `0` limit off |
| response | `u32` status, `0` = ok |

This was found by static analysis of the UEFI image in Microsoft's Surface
Pro 6 driver package (`SurfacePro6_Win10_19044_23.093.28806.0.msi`).

### What the controller does with it

From static analysis of the Pro 6 controller firmware (version bytes
`8b 30 01 f1`, the version the tested device reports). With the limit on:

| Battery level | Behaviour |
|---|---|
| below 47 % | charges, until 51 % is reached |
| 47 to 50 % | does not charge, unless a charge is already running |
| 51 % and above | discharges |

These thresholds are constants in the firmware, so the request cannot change
them.

The controller accepts only two bits in the mask and rejects all others:

| Bit | Effect |
|---|---|
| `0x1` | 50 % battery limit |
| `0x8` | in the code, lowers the charge voltage per cell and scales the capacity to match (probably "CTT") |

Bit `0x8` was accepted on the test device, but the reported full capacity did
not change (34570 mWh with and without it, about one minute each, while
charging at around 50 %). An effect near a full charge has not been tested.

The "user charge mode" commands of newer Surfaces (battery category `0x09` /
`0x0a`, see [linux-surface/kernel#167](https://github.com/linux-surface/kernel/pull/167))
do not answer on the Pro 6.

## Uninstall

```bash
sudo systemctl disable --now sp6-charge
sudo rm /usr/local/sbin/sp6_charge.py /usr/local/bin/sp6-limit \
        /usr/local/bin/sp6-auto /etc/systemd/system/sp6-charge.service
sudo rm -r /var/lib/sp6-charge
sudo systemctl daemon-reload
```

## License

MIT, see `LICENSE`.
