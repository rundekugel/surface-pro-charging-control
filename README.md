# Battery charge control for the Surface Pro 6 on Linux

Switch the firmware's 50 % battery limit at runtime, without a reboot into UEFI
and without `sudo`, or let a daemon keep the battery in a window.

The firmware only knows two states: **limit on (50 %)** and **limit off
(100 %)**. A custom value such as 80 % cannot be set in the controller; the
automatic mode approximates it by switching between the two.

## Contents

- [Tested on](#tested-on)
- [Other models](#other-models)
- [Install](#install)
- [Usage](#usage)
- [Things to know](#things-to-know)
- [How it works](#how-it-works)
  - [What the controller does with it](#what-the-controller-does-with-it)
    - [Bit `0x8`: lower charge voltage](#bit-0x8-lower-charge-voltage)
- [Uninstall](#uninstall)
- [Changelog](#changelog)
- [License](#license)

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
| `sp6-limit 100 low` | charge to 100 % with a [lower charge voltage](#bit-0x8-lower-charge-voltage), automatic off |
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
  sleeps. With the limit off, it will probably charge to 100 %. Stopping the
  daemon, also at shutdown, clears the low voltage bit, so `100 low` does not
  apply to charging while powered off.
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

#### Bit `0x8`: lower charge voltage

The amount cannot be chosen. The firmware derives it from the age of the
battery, independently of the bit; the bit only decides whether it is applied.

| Days since the reference date | Reduction per cell |
|---|---|
| up to 90 | 0 mV |
| 91 to 181 | 25 mV |
| 182 to 394 | 50 mV |
| 395 and more | 100 mV (maximum) |

The reference date appears to be the battery's manufacture date plus 90 days.
The value rises at most every 30 days, in steps of 25 or 50 mV. These details
are read from the code and not verified on the device; the value currently
stored cannot be read from outside.

Observed on the test device (2 cells in series, 446 charge cycles):

- Setting the bit at about 50 % charge did not change the reported full
  capacity (34570 mWh).
- Charging with the bit set, the voltage levelled off at about 8.56 V (4.28 V
  per cell). When charging ended, the reported full capacity dropped from
  34570 to 31320 mWh (about 9 % less).
- Clearing the bit on the full battery did not restart charging within 15
  minutes.
- About half an hour after the bit was cleared, the full battery reported
  33450 mWh, later 33410 mWh. What happened in between was not recorded.

A second run without the bit, started at 92 %, gave these voltages while
charging:

| Bit `0x8` | Charge level | Charge rate | Voltage |
|---|---|---|---|
| set | 79 % | 15.8 W | 8.50 V |
| set | 95 % | 3.5 W | 8.56 V |
| clear | 95 % | 16.3 W | 8.71 V |

At a similar charge rate the voltage is about 0.21 V higher without the bit,
close to the 100 mV per cell expected from the code. So the bit does lower the
charge voltage. The second run was stopped before the battery was full, so the
end voltage and the full capacity without the bit were not measured, and how
much of the capacity drop is due to the bit remains open.

Only `sp6-limit 100 low` sets this bit. The automatic mode does not use it.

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

## Changelog

Dates and times are local (CET).

| Date and time | Change |
|---|---|
| 2026-12-25 04:29 | `sp6-limit 100 low`, results of the tests with bit `0x8`, test script `ctt_test.py`, table of contents, changelog |
| 2026-12-25 01:57 | README: thresholds, policy bits and other models |
| 2026-12-25 00:17 | Removed files not needed for the Surface Pro 6 |
| 2026-12-25 00:13 | Battery charge control for the Surface Pro 6 |
| 2026-12-25 00:03 | Initial commit |

## License

MIT, see `LICENSE`.
