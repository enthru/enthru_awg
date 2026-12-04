#!/bin/bash
# Add the Arb buffer (reserved-memory awg_buf) to the board's device tree, sized for its DDR.
#
#   mk_awg_dtb.sh <source.dtb> <result.dtb> [RAM, MB]
#
# RAM by default - from the live DT (/proc/device-tree/memory@0, after u-boot),
# i.e. run it on the board the DT is made for. Layout:
#   1024 MB: awg_buf 512 MB @ 0x2000_0000 (Linux 512 MB) - as devicetree_awg.dtb
#    512 MB: awg_buf 128 MB @ 0x1800_0000 (Linux 384 MB)
# The driver (awg.py) reads the base and size from /proc/device-tree/reserved-memory/awg_buf@*.
# Needs fdtget/fdtput (apt install device-tree-compiler).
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
