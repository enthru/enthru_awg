# Сборка bring-up битстрима в non-project режиме.
#
#   vivado -mode batch -source fpga/scripts/build_bringup.tcl \
#          -tclargs [TEST_MODE] [F_OUT_HZ]
#
# Запускать из корня репозитория. Результат: build/bringup_m<MODE>/
#   awg_bringup.bit      — для JTAG
#   awg_bringup.bit.bin  — для /sys/class/fpga_manager (через bootgen)

set test_mode [expr {[llength $argv] > 0 ? [lindex $argv 0] : 0}]
set f_out     [expr {[llength $argv] > 1 ? [lindex $argv 1] : 1.0e6}]
set f_clk     122.88e6
set ftw       [expr {wide(round($f_out * pow(2,32) / $f_clk))}]

set part   xc7z020clg400-1
set root   [file normalize [file dirname [info script]]/../..]
set outdir $root/build/bringup_m$test_mode
file mkdir $outdir

puts "TEST_MODE=$test_mode F_OUT=$f_out FTW=$ftw"

read_verilog -sv [glob $root/fpga/rtl/*.sv]
read_xdc $root/fpga/constr/s9_dac.xdc
read_xdc $root/fpga/constr/timing.xdc
# $readmemh ищет файл относительно рабочего каталога синтеза.
add_files $root/fpga/rtl/sine_lut_4096x14.mem

synth_design -top awg_bringup_top -part $part \
    -generic TEST_MODE=$test_mode -generic FTW=$ftw
opt_design
place_design
phys_opt_design
route_design

report_timing_summary -file $outdir/timing.rpt
report_utilization    -file $outdir/util.rpt
report_io             -file $outdir/io.rpt

set wns [get_property SLACK [get_timing_paths -delay_type max]]
set whs [get_property SLACK [get_timing_paths -delay_type min]]
puts "WNS=$wns WHS=$whs"

write_bitstream -force $outdir/awg_bringup.bit

# .bit.bin для fpga_manager
set bif $outdir/awg_bringup.bif
set fh [open $bif w]
puts $fh "all: { $outdir/awg_bringup.bit }"
close $fh
if {[catch {exec bootgen -image $bif -arch zynq -process_bitstream bin -w on} msg]} {
    puts "WARNING: bootgen: $msg"
}

if {$wns < 0 || $whs < 0} {
    puts "ERROR: timing not met"
    exit 1
}
