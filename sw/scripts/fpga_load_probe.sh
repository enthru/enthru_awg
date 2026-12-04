#!/bin/sh
# Diagnostic bitstream load: log on the SD card, auto-reboot if the network is lost.
FW="$1"; LOG=/var/tmp/awg_load.log; MGR=/sys/class/fpga_manager/fpga0
{ date; echo "load $FW"; ip -br link; } > $LOG; sync
echo 0 > $MGR/flags
echo "$FW" > $MGR/firmware; echo "rc=$?" >> $LOG
echo "state=$(cat $MGR/state)" >> $LOG; dmesg | tail -5 >> $LOG; sync
ok=0
for i in 1 2 3 4 5 6 7 8 9 10 11 12; do
  sleep 5
  if ping -c1 -W2 192.168.100.16 >/dev/null 2>&1; then p=ok; ok=1; else p=FAIL; fi
  { echo "tick $i ping=$p"; ip -br link show eth0; dmesg | tail -3; } >> $LOG; sync
  [ -f /var/tmp/awg_load.cancel ] && { echo cancelled >> $LOG; sync; exit 0; }
done
[ $ok -eq 0 ] && { echo "no network -> reboot" >> $LOG; sync; reboot -f; }
