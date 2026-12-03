#!/bin/bash
# Добавить в device tree платы буфер Arb (reserved-memory awg_buf) под объём DDR.
#
#   mk_awg_dtb.sh <исходный.dtb> <результат.dtb> [ОЗУ, МБ]
#
# ОЗУ по умолчанию — из живого DT (/proc/device-tree/memory@0, после u-boot),
# то есть запускать на той плате, для которой делается DT. Раскладка:
#   1024 МБ: awg_buf 512 МБ @ 0x2000_0000 (Linux 512 МБ) — как devicetree_awg.dtb
#    512 МБ: awg_buf 128 МБ @ 0x1800_0000 (Linux 384 МБ)
# Драйвер (awg.py) читает базу и размер из /proc/device-tree/reserved-memory/awg_buf@*.
# Нужны fdtget/fdtput (apt install device-tree-compiler).
set -e
in=$1; out=$2; ram=$3
[ -n "$in" ] && [ -n "$out" ] || { sed -n '2,12p' "$0"; exit 1; }
if [ -z "$ram" ]; then
    reg=$(od -An -tx1 -v /proc/device-tree/memory@0/reg 2>/dev/null | tr -d ' \n')
    [ -n "$reg" ] || { echo "нет /proc/device-tree/memory@0/reg — укажите ОЗУ, МБ" >&2; exit 1; }
    ram=$(( 0x${reg:8:8} >> 20 ))
fi
case $ram in
    1024) base=0x20000000; size=0x20000000 ;;
    512)  base=0x18000000; size=0x08000000 ;;
    *)    echo "ОЗУ $ram МБ: раскладка не задана (есть 512 и 1024)" >&2; exit 1 ;;
esac
node=/reserved-memory/awg_buf@${base#0x}
cp "$in" "$out"
if fdtget -l "$out" /reserved-memory | grep -q '^awg_buf@'; then
    echo "в $in уже есть awg_buf — нужен исходный DT" >&2; rm -f "$out"; exit 1
fi
fdtput -c "$out" "$node"
fdtput -t x "$out" "$node" reg $base $size
fdtput "$out" "$node" no-map
echo "ОЗУ $ram МБ: $node reg <$base $size> -> $out"
