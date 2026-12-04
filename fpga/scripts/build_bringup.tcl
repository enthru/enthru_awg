# Build of the bring-up bitstream (project mode, needs a BD with PS7).
#
#   cd build && vivado -mode batch -source ../fpga/scripts/build_bringup.tcl \
#                      -tclargs [TEST_MODE] [F_OUT_HZ]
#
# Result: build/bringup_m<MODE>/
#   awg_bringup.bit      - for JTAG
#   awg_bringup.bit.bin  - for fpgautil / fpga_manager

set test_mode [expr {[llength $argv] > 0 ? [lindex $argv 0] : 0}]
set f_out     [expr {[llength $argv] > 1 ? [lindex $argv 1] : 1.0e6}]
set f_clk     122.88e6
set ftw       [expr {wide(round($f_out * pow(2,32) / $f_clk))}]

set part   xc7z020clg400-1
set root   [file normalize [file dirname [info script]]/../..]
set outdir $root/build/bringup_m$test_mode
file mkdir $outdir
puts "TEST_MODE=$test_mode F_OUT=$f_out FTW=$ftw"

create_project -force bringup $outdir/prj -part $part
source $root/fpga/scripts/ps7_bd.tcl
add_files -norecurse [make_wrapper -files [get_files ps.bd] -top]

add_files -norecurse [glob $root/fpga/rtl/*.sv] $root/fpga/rtl/sine_lut_4096x14.mem
add_files -fileset constrs_1 -norecurse \
    $root/fpga/constr/s9_dac.xdc $root/fpga/constr/timing.xdc
set_property top awg_bringup_top [current_fileset]
set_property generic "TEST_MODE=$test_mode FTW=$ftw" [current_fileset]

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

file copy -force [glob $outdir/prj/bringup.runs/impl_1/*.bit] $outdir/awg_bringup.bit
set fh [open $outdir/awg_bringup.bif w]
puts $fh "all: { $outdir/awg_bringup.bit }"
close $fh
exec bootgen -image $outdir/awg_bringup.bif -arch zynq -process_bitstream bin -w on

if {$wns < 0 || $whs < 0} { puts "ERROR: timing not met"; exit 1 }
