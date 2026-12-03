# Pinout: S9 control board → DAC904 board

**English** · [Русский](../pinout.md)

Source: `docs/AntMiner_ControlBoard.pdf` (XC7010 V1.0 schematic, sheets 6
and 13). On the 7Z020-CLG400 banks 34/35 are on the same balls. VCCO of banks
34 and 35 = 3.3 V.

Hash board connectors J1..J9 (2×9), the contact assignment is the same on all:

| Contact | Signal | Goes to |
|---|---|---|
| 16 | VCC | 3.3 V |
| 18 | EN | PS MIO28..36 (EN1..EN9) — PS GPIO |
| 5 | PLUG | PL bank 34 |
| 15 | RST | PL bank 34 |
| 12 | RXD | PL bank 34 |
| 11 | TXD | PL bank 34 |
| 4 / 3 | SCL / SDA | shared by all connectors: J1–J8 → L22P/L22N (SCL1/SDA1), J9 → L23P/L23N (SCL2/SDA2) |
| 6–8 | A2..A0 | 4.7 kΩ pull-ups (address), not connected to the PL |
| 1, 2, 9, 10, 13, 14 | GND | |

In the schematic the signal lines go straight to the Zynq balls, with no
buffers or pull-ups.

## Clock

| Signal | Ball | From / to |
|---|---|---|
| 122.88 MHz input | K17 = IO_L12P_T1_MRCC_35 | CVHD-950 on Y2 (100 MHz NC) → R49 |
| DAC CLK | Y16 = IO_L7P_T1_34 | ODDR, inverted clock → J4.5 (PLUG4), label CLK_OUT |

Check on the board:
- R49 (33 Ω, NC in the schematic) is fitted, otherwise the clock does not
  reach the FPGA;
- C52 (0.1 µF, NC in the schematic) — oscillator supply decoupling — better
  fitted;
- **pin 1 of the Y2 pad** in the schematic is ENA, to 3.3 V via R47 (NC). On
  the VCXO this is the Vc input: a floating Vc = unpredictable frequency and
  extra phase noise. For now — a Vdd/2 divider with a capacitor, later — PWM
  from the PL.

## DAC904 data bus (as wired)

The DACnn label on the board = DAC904 pin "Bit nn" (per the datasheet Bit 1 =
MSB = D13), i.e. `dac_dat_o[14-nn]`.

| Bit | Label | Ball | Pair | S9 net | Connector |
|---|---|---|---|---|---|
| D0 (LSB) | DAC14 | T11 | IO_L1P_T0_34 | PLUG1 | J1.5 |
| D1 | DAC13 | T10 | IO_L1N_T0_34 | RST1 | J1.15 |
| D2 | DAC12 | U12 | IO_L2N_T0_34 | RXD1 | J1.12 |
| D3 | DAC11 | T12 | IO_L2P_T0_34 | TXD1 | J1.11 |
| D4 | DAC10 | R19 | IO_0_34 | PLUG2 | J2.5 |
| D5 | DAC09 | V13 | IO_L3N_T0_34 | RST2 | J2.15 |
| D6 | DAC08 | W13 | IO_L4N_T0_34 | RXD2 | J2.12 |
| D7 | DAC07 | V12 | IO_L4P_T0_34 | TXD2 | J2.11 |
| D8 | DAC06 | T14 | IO_L5P_T0_34 | PLUG3 | J3.5 |
| D9 | DAC05 | T15 | IO_L5N_T0_34 | RST3 | J3.15 |
| D10 | DAC04 | R14 | IO_L6N_T0_34 | RXD3 | J3.12 |
| D11 | DAC03 | P14 | IO_L6P_T0_34 | TXD3 | J3.11 |
| D12 | DAC02 | Y14 | IO_L8N_T1_34 | RXD4 | J4.12 |
| D13 (MSB) | DAC01 | W14 | IO_L8P_T1_34 | TXD4 | J4.11 |

Connector layout: top row — odd contacts, bottom row — even, contact 1 on the
left (triangle). Checked against a photo of the wiring.

## DAC904: what matters for the interface (SBAS095C)

- Straight binary code, latched on the CLK rising edge, tS = 1.0 ns,
  tH = 1.5 ns, CLK high/low ≥ 3 ns.
- With +VD = 2.7…3.3 V 125 MSPS is guaranteed (typ. 165) — 122.88 is fine.
- **With +VD = 5 V, VIH min = 3.5 V — 3.3 V LVCMOS from the FPGA is not
  enough.** The DAC board digital supply must be 3.3 V.

## Free resources

| Resource | Balls | Proposal |
|---|---|---|
| J4.15 RST4 | Y17 | DAC PD |
| J6.11 / J6.12 | U18 / U19 (MRCC_34) | **J6.11 used**: 10 MHz reference input (3.3 V, pull-down); J6.12 free |
| J6.5 / J6.15 | U14 / U15 (SRCC) | **used**: trigger input / sync output (M3c) |
| J5.5 PLUG5 / J5.15 RST5 / J5.11 TXD5 | T16 / U17 / V15 | **used**: PE4302 serial CLK / LE / DATA |
| J5.12 RXD5 | W15 | **used**: ΣΔ to the oscillator Vc (via RC 2 × 1 kΩ / 10 µF to the Y2 side of the R47 pad), high-Z when off |
| J7, J8 | T20 U20 V20 W20 / Y18 Y19 V16 W16 | **used**: ILI9341 display (see below), J8.15 RST8 (Y19) free |
| J9 | 4 PL lines | free |
| SCL1/SDA1 | shared on J1..J8 | I²C to the DAC board (offset, attenuator, calibration EEPROM) |
| EN1..EN9 | PS MIO28..36 | slow control lines from Linux (gpiochip) |
| Y3 pad (100 MHz, NC) | N18 (L13P_MRCC_34) via R51 | free |
| TP1 CLOCK_OUT | K18 (L12N_MRCC_35) | test point (clock/debug output to a scope) |
| LED D7/D5/D6/D8 | F16 / M19 / M17 / L19 | status (active low) |

## PE4302 module ("数控程控衰减器 DC-4GHz V1.0", +5 V supply)

Module connector J3 "DATA CLK LE" ← J5.11 / J5.5 / J5.15 of the S9 board,
common ground. Jumpers under the shield (checked 2026-12-02):

| Jumper | What it does | Needed |
|---|---|---|
| J5 | LE → 3.3 V (manual mode, latch always open) | **remove** — otherwise the FPGA drives against the supply |
| J7 | LE → GND | do not fit |
| J6 / J4 | P/S | as shipped (serial mode works) |

In serial mode the DIP switches C16…C0.5 only set the power-up attenuation,
PUP1/PUP2 are not used. Bit order (MSB first) verified: 0 ↔ 16 dB.

## ILI9341 display (SPI, 240×320)

SPI — PS SPI0 via EMIO, DC/RST/LED — the LCD register (0xC4). Module supply —
J7.16 (3.3 V), ground — J7.1.

| Module | Signal | Connector | Ball | Pair |
|---|---|---|---|---|
| SCK | SPI0 SCLK | J7.5 PLUG7 | T20 | IO_L15P_T2_DQS_34 |
| SDI (MOSI) | SPI0 MOSI | J7.11 TXD7 | V20 | IO_L16P_T2_34 |
| CS | SPI0 SS0 | J7.15 RST7 | U20 | IO_L15N_T2_DQS_34 |
| DC | LCD[0] | J7.12 RXD7 | W20 | IO_L16N_T2_34 |
| RESET | LCD[1] | J8.5 PLUG8 | Y18 | IO_L17P_T2_34 |
| LED | LCD[2] | J8.11 TXD8 | V16 | IO_L18P_T2_34 |
| SDO (MISO) | SPI0 MISO | J8.12 RXD8 | W16 | IO_L18N_T2_34 (pull-up) |
| VCC / GND | | J7.16 / J7.1 | | |
