#!/bin/bash
TOPE="${TOPE:-90}"
STATE=$(cat /sys/class/power_supply/BAT1/status)
CAP=$(cat /sys/class/power_supply/BAT1/capacity)
FLAG="/tmp/.aviso-carga-enviado"

if [ "$STATE" != "Charging" ]; then rm -f "$FLAG"; exit 0; fi
if [ "$CAP" -ge "$TOPE" ] && [ ! -f "$FLAG" ]; then
    notify-send -u critical "🔋 Battery at ${CAP}%" "Unplug to preserve battery health"
    touch "$FLAG"
fi
