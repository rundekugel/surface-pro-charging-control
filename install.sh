#!/bin/sh
# Run once: sudo ./install.sh [GROUP]
# GROUP may control the daemon; default: your own primary group.
set -e
cd "$(dirname "$0")"
group=${1:-$(id -gn "${SUDO_USER:-$(id -un)}")}
if [ "$group" = root ]; then
    echo "run with sudo from your user account, or name a group: $0 GROUP" >&2
    exit 1
fi
getent group "$group" >/dev/null || { echo "no such group: $group" >&2; exit 1; }
install -m 755 sp6_charge.py /usr/local/sbin/
install -m 755 sp6-limit sp6-auto /usr/local/bin/
sed "s/@GROUP@/$group/" sp6-charge.service >/etc/systemd/system/sp6-charge.service
chmod 644 /etc/systemd/system/sp6-charge.service
systemctl daemon-reload
systemctl enable sp6-charge
systemctl restart sp6-charge
echo "installed; members of group '$group' can use sp6-limit and sp6-auto"
