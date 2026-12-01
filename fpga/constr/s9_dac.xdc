# enthru_awg — пинаут S9 control board (XC7Z020-CLG400) + DAC904E
# Источник: docs/AntMiner_ControlBoard.pdf, лист 6 (PL bank 34/35) и лист 13
# (разъёмы хэшплат J1..J9). Подробная таблица — docs/pinout.md.
# Bank 34 и 35: VCCO = 3.3 В.

# ---------------------------------------------------------------------------
# Шина данных DAC904 (bank 34, разъёмы J1..J4)
# Комментарий: ножка Zynq / цепь на схеме S9 / разъём.контакт
# ---------------------------------------------------------------------------
set_property PACKAGE_PIN T11 [get_ports {dac_dat_o[0]}]   ;# IO_L1P_T0_34  PLUG1  J1.5
set_property PACKAGE_PIN T10 [get_ports {dac_dat_o[1]}]   ;# IO_L1N_T0_34  RST1   J1.15
set_property PACKAGE_PIN U12 [get_ports {dac_dat_o[2]}]   ;# IO_L2N_T0_34  RXD1   J1.12
set_property PACKAGE_PIN T12 [get_ports {dac_dat_o[3]}]   ;# IO_L2P_T0_34  TXD1   J1.11
set_property PACKAGE_PIN R19 [get_ports {dac_dat_o[4]}]   ;# IO_0_34       PLUG2  J2.5
set_property PACKAGE_PIN V13 [get_ports {dac_dat_o[5]}]   ;# IO_L3N_T0_34  RST2   J2.15
set_property PACKAGE_PIN W13 [get_ports {dac_dat_o[6]}]   ;# IO_L4N_T0_34  RXD2   J2.12
set_property PACKAGE_PIN V12 [get_ports {dac_dat_o[7]}]   ;# IO_L4P_T0_34  TXD2   J2.11
set_property PACKAGE_PIN T14 [get_ports {dac_dat_o[8]}]   ;# IO_L5P_T0_34  PLUG3  J3.5
set_property PACKAGE_PIN T15 [get_ports {dac_dat_o[9]}]   ;# IO_L5N_T0_34  RST3   J3.15
set_property PACKAGE_PIN R14 [get_ports {dac_dat_o[10]}]  ;# IO_L6N_T0_34  RXD3   J3.12
set_property PACKAGE_PIN P14 [get_ports {dac_dat_o[11]}]  ;# IO_L6P_T0_34  TXD3   J3.11
set_property PACKAGE_PIN Y14 [get_ports {dac_dat_o[12]}]  ;# IO_L8N_T1_34  RXD4   J4.12
set_property PACKAGE_PIN W14 [get_ports {dac_dat_o[13]}]  ;# IO_L8P_T1_34  TXD4   J4.11

set_property IOSTANDARD LVCMOS33 [get_ports {dac_dat_o[*]}]
# Стартовые значения против звона на проводах; подбирать по осциллографу.
set_property DRIVE 8             [get_ports {dac_dat_o[*]}]
set_property SLEW SLOW           [get_ports {dac_dat_o[*]}]
# Выходные регистры — в IOB, чтобы задержка до ножки была одинаковой.
set_property IOB TRUE            [get_ports {dac_dat_o[*]}]

# ---------------------------------------------------------------------------
# Тактовый вход 122.88 МГц — ПРЕДЛОЖЕНИЕ, пока не подключено.
# U18 = IO_L12P_T1_MRCC_34 = TXD6 = J6.11 — clock-capable вход прямо на разъёме.
# Альтернативы: N18 (L13P_MRCC_34, площадка Y3/R51 на плате),
#               U14 (L11P_SRCC_34, J6.5).
# ---------------------------------------------------------------------------
# set_property PACKAGE_PIN U18 [get_ports clk_122m88_i]
# set_property IOSTANDARD LVCMOS33 [get_ports clk_122m88_i]
# create_clock -name clk_122m88 -period 8.138 [get_ports clk_122m88_i]

# ---------------------------------------------------------------------------
# Свободные линии J4, ПРЕДЛОЖЕНИЕ
# ---------------------------------------------------------------------------
# set_property PACKAGE_PIN Y16 [get_ports vcxo_vc_pwm_o]   ;# IO_L7P_T1_34 PLUG4 J4.5
# set_property PACKAGE_PIN Y17 [get_ports dac_pd_o]        ;# IO_L7N_T1_34 RST4  J4.15
# set_property IOSTANDARD LVCMOS33 [get_ports {vcxo_vc_pwm_o dac_pd_o}]

# ---------------------------------------------------------------------------
# Аттенюатор PE4302, serial-режим — ПРЕДЛОЖЕНИЕ, пока не подключён (J5)
# ---------------------------------------------------------------------------
# set_property PACKAGE_PIN T16 [get_ports att_clk_o]       ;# IO_L9P_T1_34  PLUG5 J5.5
# set_property PACKAGE_PIN U17 [get_ports att_le_o]        ;# IO_L9N_T1_34  RST5  J5.15
# set_property PACKAGE_PIN V15 [get_ports att_si_o]        ;# IO_L10P_T1_34 TXD5  J5.11
# set_property IOSTANDARD LVCMOS33 [get_ports {att_clk_o att_le_o att_si_o}]

# ---------------------------------------------------------------------------
# Светодиоды на плате (bank 35, анод на 3.3 В через 220 Ом → активный 0)
# ---------------------------------------------------------------------------
set_property PACKAGE_PIN F16 [get_ports {led_n_o[0]}]     ;# IO_L6P_T0_35  D7
set_property PACKAGE_PIN M19 [get_ports {led_n_o[1]}]     ;# IO_L7P_T1_35  D5
set_property PACKAGE_PIN M17 [get_ports {led_n_o[2]}]     ;# IO_L8P_T1_35  D6
set_property PACKAGE_PIN L19 [get_ports {led_n_o[3]}]     ;# IO_L9P_T1_35  D8
set_property IOSTANDARD LVCMOS33 [get_ports {led_n_o[*]}]
