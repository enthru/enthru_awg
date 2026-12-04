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
# 7Z010: с генератором 122.88 МГц — awg_z010.bit.bin, без него (стоковая плата) —
# awg_z010_intclk.bit.bin; лежит один из них (релиз под плату)
case $dev in
    z010) def=$dir/awg_z010.bit.bin
          [ -f "$def" ] || def=$dir/awg_z010_intclk.bit.bin ;;
    *)    def=$dir/awg.bit.bin ;;
esac
bit=${AWG_BIT:-$def}
echo "кристалл: $dev, битстрим: $bit"

# битстрим со встроенным тактом: FCLK0 = DDR PLL / (5·2) = 106.667 МГц
# (PL делает из него 122.88 МГц). FSBL образа ставит 50 МГц от IO PLL.
case $(basename "$bit") in *intclk*)
python3 -c '
import mmap, os
fd = os.open("/dev/mem", os.O_RDWR | os.O_SYNC)
m = mmap.mmap(fd, 4096, mmap.MAP_SHARED, mmap.PROT_READ | mmap.PROT_WRITE, offset=0xF8000000)
w = memoryview(m).cast("I")
fdiv = w[0x104 >> 2] >> 12 & 0x7F                  # DDR_PLL_CTRL: множитель от 33.333 МГц
w[0x008 >> 2] = 0xDF0D                             # SLCR_UNLOCK
w[0x170 >> 2] = (2 << 20) | (5 << 8) | (3 << 4)   # FPGA0_CLK_CTRL: DDR PLL / 5 / 2
# SLCR не запирать (и отпереть, если запер кто-то раньше): fpga manager ядра
# пишет в него без отпирания (сдвигатели уровней PS<->PL, сбросы PL) — в
# запертом SLCR эти записи теряются, и первое чтение регистра вешает PS
f = 100 / 3 * fdiv / 10
print("FCLK0 = %.3f МГц -> fs = %.4f МГц%s" % (f, f * 36 / 5 / 6.25,
      "" if fdiv == 32 else " (DDR PLL не 1066.67 МГц — fs не 122.88!)"))
' ;;
esac

pkill -f "$dir/web.py" 2>/dev/null || true
fpgautil -b "$bit"
# fpgautil возвращает 0 и при ошибке; без загруженной PL (или с выключенными
# сдвигателями уровней PS<->PL) первое обращение web.py к регистрам вешает PS
st=$(cat /sys/class/fpga_manager/fpga0/state 2>/dev/null || echo "?")
lvl=$(python3 -c '
import mmap, os
fd = os.open("/dev/mem", os.O_RDONLY | os.O_SYNC)
m = mmap.mmap(fd, 4096, mmap.MAP_SHARED, mmap.PROT_READ, offset=0xF8000000)
print(memoryview(m).cast("I")[0x900 >> 2] & 0xF)   # SLCR LVL_SHFTR_EN
' 2>/dev/null || echo "?")
if [ "$st" != operating ] || [ "$lvl" != 15 ]; then
    echo "битстрим не загружен (fpga0: $st, LVL_SHFTR_EN: $lvl) — веб не запускаю" >&2
    exit 1
fi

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
