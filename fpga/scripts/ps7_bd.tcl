# Block design "ps": экземпляр PS7 для S9.
#
# PS7 обязателен в каждом битстриме: без него сигналы PL->PS (IRQ_F2P,
# DDRARB и т.д.) не заданы, и после загрузки PL система виснет
# (проверено на плате 2026-12-02).
# Настройки PS здесь на PS не влияют: PS настраивает FSBL образа.
#
# Если перед source задано `set ps7_gp0 1`, наружу выводится AXI4-Lite
# мастер M_AXI (PS M_AXI_GP0 -> протокол-конвертер), адрес 0x4000_0000,
# 64 КБ. Такт aclk и сброс aresetn подаются извне (из PL).

if {![info exists ps7_gp0]} { set ps7_gp0 0 }

create_bd_design ps
set ps [create_bd_cell -type ip -vlnv xilinx.com:ip:processing_system7 ps7]
set_property -dict [list \
    CONFIG.PCW_USE_M_AXI_GP0 $ps7_gp0 \
    CONFIG.PCW_EN_CLK0_PORT  0 \
    CONFIG.PCW_EN_RST0_PORT  0 \
] $ps

# Если задано `set ps7_fclk0 1`, наружу выводится FCLK_CLK0 (такт PL от PS для
# сборок без VCXO). Частота здесь — только для констрейнта: в железе её ставит
# start.sh (DDR PLL 1066.67 / 10 = 106.667 МГц).
if {![info exists ps7_fclk0]} { set ps7_fclk0 0 }
if {$ps7_fclk0} {
    set_property -dict [list \
        CONFIG.PCW_EN_CLK0_PORT 1 \
        CONFIG.PCW_FCLK0_PERIPHERAL_CLKSRC {DDR PLL} \
        CONFIG.PCW_FPGA0_PERIPHERAL_FREQMHZ 106.666666 \
    ] $ps
    make_bd_pins_external [get_bd_pins ps7/FCLK_CLK0]
    set_property name FCLK_CLK0 [get_bd_ports FCLK_CLK0_0]
}
make_bd_intf_pins_external [get_bd_intf_pins ps7/DDR]
make_bd_intf_pins_external [get_bd_intf_pins ps7/FIXED_IO]
set_property name DDR      [get_bd_intf_ports DDR_0]
set_property name FIXED_IO [get_bd_intf_ports FIXED_IO_0]

if {$ps7_gp0} {
    create_bd_port -dir I -type clk -freq_hz 122880000 aclk
    create_bd_port -dir I -type rst aresetn
    set_property CONFIG.POLARITY ACTIVE_LOW [get_bd_ports aresetn]

    set conv [create_bd_cell -type ip -vlnv xilinx.com:ip:axi_protocol_converter conv]
    set_property CONFIG.MI_PROTOCOL AXI4LITE $conv

    connect_bd_intf_net [get_bd_intf_pins ps7/M_AXI_GP0] [get_bd_intf_pins conv/S_AXI]
    connect_bd_net [get_bd_ports aclk] \
        [get_bd_pins ps7/M_AXI_GP0_ACLK] [get_bd_pins conv/aclk]
    connect_bd_net [get_bd_ports aresetn] [get_bd_pins conv/aresetn]

    set m [create_bd_intf_port -mode Master \
        -vlnv xilinx.com:interface:aximm_rtl:1.0 M_AXI]
    set_property -dict [list CONFIG.PROTOCOL AXI4LITE \
        CONFIG.ADDR_WIDTH 32 CONFIG.DATA_WIDTH 32] $m
    connect_bd_intf_net [get_bd_intf_pins conv/M_AXI] $m
    set_property CONFIG.ASSOCIATED_BUSIF M_AXI [get_bd_ports aclk]
    set_property CONFIG.ASSOCIATED_RESET aresetn [get_bd_ports aclk]

    assign_bd_address -offset 0x40000000 -range 64K \
        -target_address_space [get_bd_addr_spaces ps7/Data] \
        [get_bd_addr_segs M_AXI/Reg] -force
}

# Если задано `set ps7_spi0 1`, SPI0 (контроллер Cadence) выводится через
# EMIO: порты SPI0_SCLK_O, SPI0_MOSI_O, SPI0_MISO_I, SPI0_SS_O (CS0).
# Такт и включение контроллера делает Linux (оверлей + драйвер spi-cadence).
if {![info exists ps7_spi0]} { set ps7_spi0 0 }
if {$ps7_spi0} {
    set_property -dict [list \
        CONFIG.PCW_SPI0_PERIPHERAL_ENABLE 1 \
        CONFIG.PCW_SPI0_SPI0_IO EMIO \
    ] $ps
    foreach {pin dir} {SPI0_SCLK_O O SPI0_MOSI_O O SPI0_MISO_I I SPI0_SS_O O} {
        create_bd_port -dir $dir $pin
        connect_bd_net [get_bd_pins ps7/$pin] [get_bd_ports $pin]
    }
    # входы, которые в режиме мастера не нужны: SS_I = 1 (нет mode fault)
    set one [create_bd_cell -type ip -vlnv xilinx.com:ip:xlconstant one]
    connect_bd_net [get_bd_pins one/dout] [get_bd_pins ps7/SPI0_SS_I]
}

# Если задано `set ps7_hp0 1`, наружу выводится S_AXI_HP0 (AXI3, 64 бита):
# PL читает DDR (буфер Arb/IQ). Такт — тот же aclk, окно — вся DDR (1 ГБ).
if {![info exists ps7_hp0]} { set ps7_hp0 0 }
if {$ps7_hp0} {
    set_property -dict [list \
        CONFIG.PCW_USE_S_AXI_HP0 1 \
        CONFIG.PCW_S_AXI_HP0_DATA_WIDTH 64 \
    ] $ps
    set hp [create_bd_intf_port -mode Slave \
        -vlnv xilinx.com:interface:aximm_rtl:1.0 S_AXI_HP0]
    set_property -dict [list CONFIG.PROTOCOL AXI3 CONFIG.DATA_WIDTH 64 \
        CONFIG.ADDR_WIDTH 32 CONFIG.ID_WIDTH 6 CONFIG.FREQ_HZ 122880000 \
        CONFIG.HAS_REGION 0] $hp
    connect_bd_intf_net $hp [get_bd_intf_pins ps7/S_AXI_HP0]
    connect_bd_net [get_bd_ports aclk] [get_bd_pins ps7/S_AXI_HP0_ACLK]
    set_property CONFIG.ASSOCIATED_BUSIF M_AXI:S_AXI_HP0 [get_bd_ports aclk]
    assign_bd_address -offset 0x00000000 -range 1G \
        -target_address_space [get_bd_addr_spaces S_AXI_HP0] \
        [get_bd_addr_segs ps7/S_AXI_HP0/HP0_DDR_LOWOCM] -force
}

validate_bd_design
save_bd_design
