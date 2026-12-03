# Сборка основного битстрима AWG (M2+).
#
#   cd build && vivado -mode batch -source ../fpga/scripts/build_awg.tcl
#
# Результат: build/awg/awg.bit, build/awg/awg.bit.bin

set part   xc7z020clg400-1
set root   [file normalize [file dirname [info script]]/../..]
set outdir $root/build/awg
file mkdir $outdir

create_project -force awg $outdir/prj -part $part
set ps7_gp0 1
set ps7_spi0 1   ;# SPI0 через EMIO пока без выводов (дисплей переедет)
set ps7_hp0 1
source $root/fpga/scripts/ps7_bd.tcl
add_files -norecurse [make_wrapper -files [get_files ps.bd] -top]

add_files -norecurse [glob $root/fpga/rtl/*.sv] [glob $root/fpga/rtl/*.mem]
add_files -fileset constrs_1 -norecurse \
    $root/fpga/constr/s9_dac.xdc $root/fpga/constr/timing.xdc
set_property top awg_top [current_fileset]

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

file copy -force [glob $outdir/prj/awg.runs/impl_1/*.bit] $outdir/awg.bit
set fh [open $outdir/awg.bif w]
puts $fh "all: { $outdir/awg.bit }"
close $fh
exec bootgen -image $outdir/awg.bif -arch zynq -process_bitstream bin -w on

if {$wns < 0 || $whs < 0} { puts "ERROR: timing not met"; exit 1 }
