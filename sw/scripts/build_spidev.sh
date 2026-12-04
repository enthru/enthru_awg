#!/bin/bash
# Building spidev.ko for the board's kernel (6.6.0-xilinx-gd8528968a1b3) on the build machine.
#
# The board kernel is Xilinx/linux-xlnx, commit d8528968a1b3; the config is taken from the board
# (/proc/config.gz). MODVERSIONS is on, so we build the whole vmlinux
# (needs a Module.symvers with the same CRCs). Module signing is off.
#
#   sw/scripts/build_spidev.sh [board-host]     # default 192.168.100.21
# Result: ~/kbuild/linux-xlnx/drivers/spi/spidev.ko -> /opt/enthru_awg/
set -e
board=${1:-192.168.100.21}
sha=d8528968a1b313254305cfdc224c39db2d7bf562
src=~/kbuild/linux-xlnx
mk="make ARCH=arm CROSS_COMPILE=arm-linux-gnueabihf-"

mkdir -p "$src" && cd "$src"
if [ "$(git rev-parse HEAD 2>/dev/null)" != "$sha" ]; then
    git init -q
    git remote add origin https://github.com/Xilinx/linux-xlnx.git 2>/dev/null || true
    git fetch -q --depth 1 origin $sha
    git checkout -q FETCH_HEAD
fi
ssh "$board" 'zcat /proc/config.gz' > .config
$mk olddefconfig
./scripts/config --module SPI_SPIDEV
$mk olddefconfig
[ "$($mk -s kernelrelease)" = "$(ssh "$board" uname -r)" ] || { echo "kernelrelease не совпадает"; exit 1; }
$mk -j"$(nproc)" vmlinux modules
modinfo drivers/spi/spidev.ko | grep vermagic
