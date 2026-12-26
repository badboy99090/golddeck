#!/usr/bin/env bash
# Flash the golddeck pad box onto a Pico.
# Usage: flash.sh [mountpoint]        — flash CircuitPython + code.py + lib/
#        flash.sh bootsel <dev>       — software-BOOTSEL a live MicroPython Pico
#                                       (e.g. /dev/pico-XXXX)
#        flash.sh restore [mountpoint] — put a MicroPython UF2 back (provide your
#                                       own restore-micropython.uf2 next to this script)
# Physical fallback: hold BOOTSEL while plugging in, then run without args.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
MOUNT="${1:-}"
CMD="${1:-flash}"
[ "$CMD" = "restore" ] || [ "$CMD" = "bootsel" ] || { CMD=flash; MOUNT="$1"; }

find_drive() {
  for d in /media/$USER/RPI-RP2 /media/$USER/CIRCUITPY /run/media/$USER/RPI-RP2 /run/media/$USER/CIRCUITPY; do
    [ -d "$d" ] && { echo "$d"; return; }
  done
  lsblk -rpno MOUNTPOINT,LABEL 2>/dev/null | grep -iE 'RPI-RP2|CIRCUITPY' | head -1 | awk '{print $1}'
}

case "$CMD" in
bootsel)
  DEV="${2:-}"
  [ -n "$DEV" ] || { echo "usage: flash.sh bootsel /dev/pico-XXXX"; exit 1; }
  # stop any local service holding the serial port first
  sleep 1
  mpremote connect "$DEV" exec "machine.bootloader()"
  echo "Pico rebooting into BOOTSEL. Wait ~5s for the RPI-RP2 drive, then run: $0"
  exit 0 ;;
restore)
  MOUNT="${2:-}"
  [ -n "$MOUNT" ] || MOUNT="$(find_drive)"
  [ -n "$MOUNT" ] || { echo "No RPI-RP2 drive found. Hold BOOTSEL, plug in, retry."; exit 1; }
  echo "Restoring MicroPython (provide restore-micropython.uf2 if missing)..."
  cp "$HERE/restore-micropython.uf2" "$MOUNT/" && sync
  echo "Now copy your own MicroPython build / restore your firmware as needed."
  exit 0 ;;
esac

# ---- flash (default) ----
[ -n "$MOUNT" ] || MOUNT="$(find_drive)"
[ -n "$MOUNT" ] || { echo "No RPI-RP2/CIRCUITPY drive found. Hold BOOTSEL and plug the Pico in (or run: $0 bootsel /dev/pico-XXXX)."; exit 1; }

if [ "$(basename "$MOUNT")" = "RPI-RP2" ] || lsblk -rno LABEL "$MOUNT" 2>/dev/null | grep -qi RPI-RP2; then
  echo "Step 1: flashing CircuitPython UF2..."
  cp "$HERE/circuitpython.uf2" "$MOUNT/"
  sync
  echo "Board reboots as CIRCUITPY. Wait ~5s, then re-run this script."
  exit 0
fi

echo "Step 2: copying code.py + lib/ to $MOUNT ..."
cp "$HERE/firmware/code.py" "$MOUNT/"
mkdir -p "$MOUNT/lib"
cp -r "$HERE/firmware/lib/." "$MOUNT/lib/"
sync
echo "Done. Unplug, plug into your computer, run: aconnect -l   (look for CircuitPython)"
