# Сборка основного битстрима AWG (M2+).
#
#   cd build && vivado -mode batch -source ../fpga/scripts/build_awg.tcl [-tclargs <профиль> [<кристалл>]]
#
# Профили:
#   z020 (по умолчанию) — XC7Z020, всё: build/awg/awg.bit.bin
#   z010 — XC7Z010 (стоковые платы S9, 80 DSP): Arb без полифазного
#          ресемплера (CIC ×2^k): build/awg_z010/awg_z010.bit.bin
#   z010i — то же без генератора 122.88 МГц: такт из PS FCLK0 через MMCM
#          (start.sh ставит FCLK0 = 106.667 МГц): build/awg_z010i/awg_z010_intclk.bit.bin
# Второй аргумент — другой кристалл для того же набора функций, например
# `z010 xc7z020clg400-1` — набор z010 для проверки на плате с 7Z020
# (build/awg_z010_xc7z020/awg_z010.bit.bin).

set profile [expr {$argc > 0 ? [lindex $argv 0] : "z020"}]
switch -- $profile {
    z020    { set part xc7z020clg400-1; set generics {HAS_RESAMP=1 PROFILE=0}; set name awg }
    z010    { set part xc7z010clg400-1; set generics {HAS_RESAMP=0 PROFILE=1}; set name awg_z010 }
    z010i   { set part xc7z010clg400-1; set generics {HAS_RESAMP=0 INT_CLK=1 PROFILE=1}; set name awg_z010_intclk }
    default { puts "ERROR: unknown profile $profile (z020|z010|z010i)"; exit 1 }
}
set root   [file normalize [file dirname [info script]]/../..]
set outdir $root/build/[expr {$profile eq "z020" ? "awg" : "awg_$profile"}]
if {$argc > 1} {
    set part [lindex $argv 1]
    regexp {^xc7z0[0-9]+} $part tag
    set outdir ${outdir}_$tag
}
puts "profile $profile, part $part, generics $generics -> $outdir/$name.bit.bin"
file mkdir $outdir

create_project -force awg $outdir/prj -part $part
set ps7_gp0 1
set ps7_spi0 1   ;# SPI0 через EMIO пока без выводов (дисплей переедет)
set ps7_hp0 1
set ps7_fclk0 1  ;# FCLK0 наружу всегда (порт обёртки один); используется только в z010i
source $root/fpga/scripts/ps7_bd.tcl
add_files -norecurse [make_wrapper -files [get_files ps.bd] -top]

add_files -norecurse [glob $root/fpga/rtl/*.sv] [glob $root/fpga/rtl/*.mem]
add_files -fileset constrs_1 -norecurse \
    $root/fpga/constr/s9_dac.xdc $root/fpga/constr/timing.xdc
set_property top awg_top [current_fileset]
set_property generic $generics [current_fileset]

launch_runs impl_1 -to_step write_bitstream -jobs 8
wait_on_run impl_1
if {[get_property PROGRESS [get_runs impl_1]] ne "100%"} {
    puts "ERROR: implementation failed"; exit 1
}

open_run impl_1
report_timing_summary -file $outdir/timing.rpt
report_utilization    -file $outdir/util.rpt
set wns [get_property SLACK [get_timing_paths -delay_type max]]
set whs [get_property SLACK [get_timing_paths -delay_type min]]
puts "WNS=$wns WHS=$whs"

file copy -force [glob $outdir/prj/awg.runs/impl_1/*.bit] $outdir/$name.bit
set fh [open $outdir/$name.bif w]
puts $fh "all: { $outdir/$name.bit }"
close $fh
exec bootgen -image $outdir/$name.bif -arch zynq -process_bitstream bin -w on

if {$wns < 0 || $whs < 0} { puts "ERROR: timing not met"; exit 1 }
