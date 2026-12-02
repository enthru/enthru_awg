#!/bin/bash
# Загрузить битстрим AWG и запустить веб-интерфейс (на плате, от root).
#   sudo /opt/enthru_awg/start.sh [--port 8080]
set -e
dir=$(cd "$(dirname "$0")" && pwd)
bit=${AWG_BIT:-$dir/awg.bit.bin}

pkill -f "$dir/web.py" 2>/dev/null || true
fpgautil -b "$bit"

# дисплей: spidev.ko (собран под ядро платы) + оверлей PS SPI0 -> /dev/spidevN.0
if [ -f "$dir/spidev.ko" ] && ! grep -q '^spidev ' /proc/modules; then
    insmod "$dir/spidev.ko" bufsiz=65536 || echo "spidev.ko не загрузился" >&2
fi
ov=/sys/kernel/config/device-tree/overlays/spi0-lcd
if [ -f "$dir/spi0-lcd.dtbo" ] && [ ! -d "$ov" ]; then
    mkdir "$ov" && cat "$dir/spi0-lcd.dtbo" > "$ov/dtbo" \
        || echo "оверлей spi0-lcd не применился" >&2
fi
exec python3 "$dir/web.py" "$@"
