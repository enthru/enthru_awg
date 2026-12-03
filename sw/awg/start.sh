#!/bin/bash
# Загрузить битстрим AWG и запустить веб-интерфейс (на плате, от root).
#   sudo /opt/enthru_awg/start.sh [--port 8080]
set -e
dir=$(cd "$(dirname "$0")" && pwd)
# битстрим по кристаллу: PSS_IDCODE (SLCR 0xF8000530), [16:12] — 0x02 7Z010, 0x07 7Z020
dev=$(python3 -c '
import mmap, os, struct
fd = os.open("/dev/mem", os.O_RDONLY | os.O_SYNC)
m = mmap.mmap(fd, 4096, mmap.MAP_SHARED, mmap.PROT_READ, offset=0xF8000000)
print({2: "z010", 7: "z020"}.get(struct.unpack_from("<I", m, 0x530)[0] >> 12 & 0x1F, "?"))
' 2>/dev/null || echo "?")
case $dev in
    z010) def=$dir/awg_z010.bit.bin ;;
    *)    def=$dir/awg.bit.bin ;;
esac
bit=${AWG_BIT:-$def}
echo "кристалл: $dev, битстрим: $bit"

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
