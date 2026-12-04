# Timing: 122.88 MHz and a source-synchronous output to the DAC904.

create_clock -name clk_122m88 -period 8.138 [get_ports clk_122m88_i]

# The DAC clock = inverted clk through an ODDR. The DAC latches on its rising edge,
# i.e. on the falling edge of the internal clk.
create_generated_clock -name dac_clk \
    -source [get_pins -hier -filter {NAME =~ *u_clk_fwd/C}] \
    -divide_by 1 -invert [get_ports dac_clk_o]

# DAC904 (SBAS095C): tS = 1.0 ns, tH = 1.5 ns.
# Plus a 0.5 ns margin for the length difference between the data and clock wires.
set dac_skew 0.5
# DAC2 is clocked from the same pin (J4.5), data comes from its own connectors.
set_output_delay -clock dac_clk -max [expr {1.0 + $dac_skew}] [get_ports {dac_dat_o[*] dac2_dat_o[*]}]
set_output_delay -clock dac_clk -min [expr {-1.5 - $dac_skew}] [get_ports {dac_dat_o[*] dac2_dat_o[*]}]

# LEDs are asynchronous.
set_false_path -to [get_ports {led_n_o[*]}]

# Trigger (asynchronous, synchronizer in trig_unit) and sync - not tied to the clock.
set_false_path -from [get_ports trig_in_i]
set_false_path -to   [get_ports sync_o]
set_false_path -to [get_ports {att_clk_o att_le_o att_data_o}]

# Vc (sigma-delta through RC) and the 10 MHz reference (synchronizer in ref_unit) are asynchronous.
set_false_path -to   [get_ports vc_o]
set_false_path -from [get_ports ref_in_i]
