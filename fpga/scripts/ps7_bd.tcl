# Block design "ps": экземпляр PS7 для S9.
# PS7 обязателен в каждом битстриме: без него сигналы PL->PS (IRQ_F2P,
# DDRARB и т.д.) не заданы, и после загрузки PL система виснет
# (проверено на плате).
# Настройки PS здесь на PL не влияют: PS настраивает FSBL образа.
create_bd_design ps
set ps [create_bd_cell -type ip -vlnv xilinx.com:ip:processing_system7 ps7]
set_property -dict [list \
    CONFIG.PCW_USE_M_AXI_GP0 0 \
    CONFIG.PCW_EN_CLK0_PORT  0 \
    CONFIG.PCW_EN_RST0_PORT  0 \
] $ps
make_bd_intf_pins_external [get_bd_intf_pins ps7/DDR]
make_bd_intf_pins_external [get_bd_intf_pins ps7/FIXED_IO]
set_property name DDR      [get_bd_intf_ports DDR_0]
set_property name FIXED_IO [get_bd_intf_ports FIXED_IO_0]
validate_bd_design
save_bd_design
