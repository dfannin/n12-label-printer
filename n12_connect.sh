#!/usr/bin/env bash
# Bind Nada N12 Bluetooth SPP printer to /dev/rfcomm0
# Usage: ./n12_connect.sh <MAC_ADDRESS> [CHANNEL]
#    or: N12_MAC="AA:BB:CC:DD:EE:FF" ./n12_connect.sh

set -euo pipefail

MAC="${1:-${N12_MAC:-}}"
CHANNEL="${2:-${N12_CHANNEL:-1}}"
DEV="/dev/rfcomm0"

if [ -z "$MAC" ]; then
    echo "Usage: $0 <PRINTER_MAC_ADDRESS> [CHANNEL]"
    echo "   or: N12_MAC=\"AA:BB:CC:DD:EE:FF\" $0"
    echo ""
    echo "Tip: find your paired printer's MAC with: bluetoothctl devices"
    exit 1
fi

if [ -e "$DEV" ]; then
    echo "$DEV is already bound."
    exit 0
fi

echo "Binding $MAC (channel $CHANNEL) to $DEV..."
sudo rfcomm bind 0 "$MAC" "$CHANNEL"
sudo chgrp dialout "$DEV" 2>/dev/null || true
sudo chmod 660 "$DEV" 2>/dev/null || true
ls -l "$DEV"
