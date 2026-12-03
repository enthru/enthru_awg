# Тайминги: 122.88 МГц и источник-синхронный выход на DAC904.

create_clock -name clk_122m88 -period 8.138 [get_ports clk_122m88_i]

# Такт ЦАП = инвертированный clk через ODDR. ЦАП защёлкивает по своему фронту,
# то есть по спаду внутреннего clk.
create_generated_clock -name dac_clk \
    -source [get_pins -hier -filter {NAME =~ *u_clk_fwd/C}] \
    -divide_by 1 -invert [get_ports dac_clk_o]

# DAC904 (SBAS095C): tS = 1.0 нс, tH = 1.5 нс.
# Плюс 0.5 нс запаса на разницу длины проводов данных и такта.
set dac_skew 0.5
# DAC2 тактуется тем же выводом (J4.5), данные — со своих разъёмов.
set_output_delay -clock dac_clk -max [expr {1.0 + $dac_skew}] [get_ports {dac_dat_o[*] dac2_dat_o[*]}]
set_output_delay -clock dac_clk -min [expr {-1.5 - $dac_skew}] [get_ports {dac_dat_o[*] dac2_dat_o[*]}]

# Светодиоды асинхронные.
set_false_path -to [get_ports {led_n_o[*]}]

# Триггер (асинхронный, синхронизатор в trig_unit) и sync — без привязки к такту.
set_false_path -from [get_ports trig_in_i]
set_false_path -to   [get_ports sync_o]
set_false_path -to [get_ports {att_clk_o att_le_o att_data_o}]

# Vc (ΣΔ через RC) и опора 10 МГц (синхронизатор в ref_unit) — асинхронные.
set_false_path -to   [get_ports vc_o]
set_false_path -from [get_ports ref_in_i]
