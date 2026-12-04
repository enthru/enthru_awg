# enthru_awg - pinout of the S9 control board (XC7Z020-CLG400) + DAC904E
# Source: the S9 control board schematic (AntMiner_ControlBoard.pdf), sheet 6 (PL bank 34/35) and sheet 13
# (hash board connectors J1..J9). Detailed table - docs/en/pinout.md.
# Banks 34 and 35: VCCO = 3.3 V.

# ---------------------------------------------------------------------------
# 122.88 MHz clock: CVHD-950 in place of Y2 -> R49 -> K17 (IO_L12P_T1_MRCC_35)
# ---------------------------------------------------------------------------
set_property PACKAGE_PIN K17 [get_ports clk_122m88_i]
set_property IOSTANDARD LVCMOS33 [get_ports clk_122m88_i]

# ---------------------------------------------------------------------------
# DAC clock through the FPGA (ODDR): J4.5 = PLUG4 = Y16 (IO_L7P_T1_34)
# ---------------------------------------------------------------------------
set_property PACKAGE_PIN Y16 [get_ports dac_clk_o]
set_property IOSTANDARD LVCMOS33 [get_ports dac_clk_o]
set_property DRIVE 8 [get_ports dac_clk_o]
set_property SLEW FAST [get_ports dac_clk_o]

# ---------------------------------------------------------------------------
# DAC904 data bus (bank 34, connectors J1..J4)
# The DACnn label on the board = DAC904 pin "Bit nn" (Bit 1 = MSB) = dac_dat_o[14-nn]
# Comment: Zynq pin / net on the S9 schematic / connector.pin / label
# ---------------------------------------------------------------------------
set_property PACKAGE_PIN T11 [get_ports {dac_dat_o[0]}]   ;# IO_L1P_T0_34  PLUG1  J1.5   DAC14
set_property PACKAGE_PIN T10 [get_ports {dac_dat_o[1]}]   ;# IO_L1N_T0_34  RST1   J1.15  DAC13
set_property PACKAGE_PIN U12 [get_ports {dac_dat_o[2]}]   ;# IO_L2N_T0_34  RXD1   J1.12  DAC12
set_property PACKAGE_PIN T12 [get_ports {dac_dat_o[3]}]   ;# IO_L2P_T0_34  TXD1   J1.11  DAC11
set_property PACKAGE_PIN R19 [get_ports {dac_dat_o[4]}]   ;# IO_0_34       PLUG2  J2.5   DAC10
set_property PACKAGE_PIN V13 [get_ports {dac_dat_o[5]}]   ;# IO_L3N_T0_34  RST2   J2.15  DAC09
set_property PACKAGE_PIN W13 [get_ports {dac_dat_o[6]}]   ;# IO_L4N_T0_34  RXD2   J2.12  DAC08
set_property PACKAGE_PIN V12 [get_ports {dac_dat_o[7]}]   ;# IO_L4P_T0_34  TXD2   J2.11  DAC07
set_property PACKAGE_PIN T14 [get_ports {dac_dat_o[8]}]   ;# IO_L5P_T0_34  PLUG3  J3.5   DAC06
set_property PACKAGE_PIN T15 [get_ports {dac_dat_o[9]}]   ;# IO_L5N_T0_34  RST3   J3.15  DAC05
set_property PACKAGE_PIN R14 [get_ports {dac_dat_o[10]}]  ;# IO_L6N_T0_34  RXD3   J3.12  DAC04
set_property PACKAGE_PIN P14 [get_ports {dac_dat_o[11]}]  ;# IO_L6P_T0_34  TXD3   J3.11  DAC03
set_property PACKAGE_PIN Y14 [get_ports {dac_dat_o[12]}]  ;# IO_L8N_T1_34  RXD4   J4.12  DAC02
set_property PACKAGE_PIN W14 [get_ports {dac_dat_o[13]}]  ;# IO_L8P_T1_34  TXD4   J4.11  DAC01

set_property IOSTANDARD LVCMOS33 [get_ports {dac_dat_o[*]}]
# Starting values against ringing on the wires; tune with a scope.
set_property DRIVE 8             [get_ports {dac_dat_o[*]}]
set_property SLEW SLOW           [get_ports {dac_dat_o[*]}]

# ---------------------------------------------------------------------------
# Trigger and sync (J6). The input is unprotected: 0..3.3 V only, a series
# 100..330 Ohm resistor on the cable. Pull-down - no false triggers
# without a cable.
# ---------------------------------------------------------------------------
set_property PACKAGE_PIN U14 [get_ports trig_in_i]   ;# IO_L11P_T1_SRCC_34  PLUG6  J6.5
set_property PACKAGE_PIN U15 [get_ports sync_o]      ;# IO_L11N_T1_SRCC_34  RST6   J6.15
set_property IOSTANDARD LVCMOS33 [get_ports {trig_in_i sync_o}]
set_property PULLTYPE PULLDOWN [get_ports trig_in_i]
set_property DRIVE 8 [get_ports sync_o]

# ---------------------------------------------------------------------------
# PE4302 attenuator, serial mode (P/S = 1 on the module), ~1 MHz
# ---------------------------------------------------------------------------
set_property PACKAGE_PIN T16 [get_ports att_clk_o]    ;# PLUG5  J5.5
set_property PACKAGE_PIN U17 [get_ports att_le_o]     ;# RST5   J5.15
set_property PACKAGE_PIN V15 [get_ports att_data_o]   ;# TXD5   J5.11
set_property IOSTANDARD LVCMOS33 [get_ports {att_clk_o att_le_o att_data_o}]
set_property DRIVE 4 [get_ports {att_clk_o att_le_o att_data_o}]
set_property SLEW SLOW [get_ports {att_clk_o att_le_o att_data_o}]

# ---------------------------------------------------------------------------
# Second DAC (DAC2): data on J6.11/J6.12, J7, J8, J9; clock - the shared J4.5.
# Order within a connector as for DAC1: PLUG(5), RST(15), RXD(12), TXD(11) - in
# ascending bit order. Comment: pin / net / connector.pin / module label
# ---------------------------------------------------------------------------
set_property PACKAGE_PIN U18 [get_ports {dac2_dat_o[0]}]   ;# IO_L12P_T1_MRCC_34  TXD6   J6.11  DAC14
set_property PACKAGE_PIN U19 [get_ports {dac2_dat_o[1]}]   ;# IO_L12N_T1_MRCC_34  RXD6   J6.12  DAC13
set_property PACKAGE_PIN T20 [get_ports {dac2_dat_o[2]}]   ;# IO_L15P_T2_DQS_34   PLUG7  J7.5   DAC12
set_property PACKAGE_PIN U20 [get_ports {dac2_dat_o[3]}]   ;# IO_L15N_T2_DQS_34   RST7   J7.15  DAC11
set_property PACKAGE_PIN W20 [get_ports {dac2_dat_o[4]}]   ;# IO_L16N_T2_34       RXD7   J7.12  DAC10
set_property PACKAGE_PIN V20 [get_ports {dac2_dat_o[5]}]   ;# IO_L16P_T2_34       TXD7   J7.11  DAC09
set_property PACKAGE_PIN Y18 [get_ports {dac2_dat_o[6]}]   ;# IO_L17P_T2_34       PLUG8  J8.5   DAC08
set_property PACKAGE_PIN Y19 [get_ports {dac2_dat_o[7]}]   ;# IO_L17N_T2_34       RST8   J8.15  DAC07
set_property PACKAGE_PIN W16 [get_ports {dac2_dat_o[8]}]   ;# IO_L18N_T2_34       RXD8   J8.12  DAC06
set_property PACKAGE_PIN V16 [get_ports {dac2_dat_o[9]}]   ;# IO_L18P_T2_34       TXD8   J8.11  DAC05
set_property PACKAGE_PIN R16 [get_ports {dac2_dat_o[10]}]  ;# IO_L19P_T3_34       PLUG9  J9.5   DAC04
set_property PACKAGE_PIN R17 [get_ports {dac2_dat_o[11]}]  ;# IO_L19N_T3_VREF_34  RST9   J9.15  DAC03
set_property PACKAGE_PIN R18 [get_ports {dac2_dat_o[12]}]  ;# IO_L20N_T3_34       RXD9   J9.12  DAC02
set_property PACKAGE_PIN T17 [get_ports {dac2_dat_o[13]}]  ;# IO_L20P_T3_34       TXD9   J9.11  DAC01
set_property IOSTANDARD LVCMOS33 [get_ports {dac2_dat_o[*]}]
set_property DRIVE 8             [get_ports {dac2_dat_o[*]}]
set_property SLEW SLOW           [get_ports {dac2_dat_o[*]}]

# ---------------------------------------------------------------------------
# Proposals, not connected yet
# ---------------------------------------------------------------------------
# Display (ST7789, later): SCL1/SDA1 (W18/W19, through 1 kOhm) or SCL2/SDA2 (N17/P18)

# ---------------------------------------------------------------------------
# On-board LEDs (bank 35, anode to 3.3 V through 220 Ohm -> active low)
# ---------------------------------------------------------------------------
set_property PACKAGE_PIN F16 [get_ports {led_n_o[0]}]     ;# IO_L6P_T0_35  D7
set_property PACKAGE_PIN M19 [get_ports {led_n_o[1]}]     ;# IO_L7P_T1_35  D5
set_property PACKAGE_PIN M17 [get_ports {led_n_o[2]}]     ;# IO_L8P_T1_35  D6
set_property PACKAGE_PIN L19 [get_ports {led_n_o[3]}]     ;# IO_L9P_T1_35  D8
set_property IOSTANDARD LVCMOS33 [get_ports {led_n_o[*]}]

set_property CFGBVS VCCO        [current_design]
set_property CONFIG_VOLTAGE 3.3 [current_design]

# 10 MHz reference: sigma-delta to the oscillator Vc (through RC) and the reference input
set_property PACKAGE_PIN W15 [get_ports vc_o]       ;# RXD5   J5.12
set_property PACKAGE_PIN Y17 [get_ports ref_in_i]   ;# IO_L7N_T1_34  RST4  J4.15
set_property IOSTANDARD LVCMOS33 [get_ports {vc_o ref_in_i}]
set_property DRIVE 4 [get_ports vc_o]
set_property PULLTYPE PULLDOWN [get_ports ref_in_i]
