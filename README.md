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

## Other files

These are independent of the daemon.

- `uefi_limit.py`: reads or sets the UEFI variable `BatteryLimitEnable`
  (`./uefi_limit.py status`, `sudo ./uefi_limit.py on|off`). Takes effect
  after a reboot. Writing UEFI variables carries some risk, and writing has
  only been tested against a copy.
- `aviso-carga.sh`: desktop notification to unplug at a given level, by
  luqqas96 ([linux-surface#1580](https://github.com/linux-surface/linux-surface/issues/1580)).
- `surface_go_charge.c`: kernel module for the **Surface Go (1824)** by jgosson
  (same issue, GPL-2.0). It does not apply to the Pro 6; do not load it there.

## License

MIT, see `LICENSE`. This does not cover the two files from other authors:
`surface_go_charge.c` is GPL-2.0 (jgosson), and `aviso-carga.sh` was posted by
luqqas96 without a stated license.
