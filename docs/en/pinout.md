# Pinout: S9 control board → DAC904 board

**English** · [Русский](../ru/pinout.md)

Source: the Antminer S9 control board schematic "AntMiner_ControlBoard.pdf" (XC7010 V1.0,
sheets 6 and 13). It is not included in the repository (a Bitmain document) - search for it
by name. On the 7Z020-CLG400 banks 34/35 are on the same balls. VCCO of banks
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
| DAC CLK | Y16 = IO_L7P_T1_34 | ODDR, inverted clock → J4.5 (PLUG4), label CLK_OUT; shared by DAC1 and DAC2 |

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
| J4.15 RST4 | Y17 | **used**: 10 MHz reference input (3.3 V, pull-down), since v3.14 |
| J6.11 / J6.12 | U18 / U19 (MRCC_34) | **used**: DAC2 D0 / D1 |
| J6.5 / J6.15 | U14 / U15 (SRCC) | **used**: trigger input / sync output (M3c) |
| J5.5 PLUG5 / J5.15 RST5 / J5.11 TXD5 | T16 / U17 / V15 | **used**: PE4302 serial CLK / LE / DATA |
| J5.12 RXD5 | W15 | **used**: ΣΔ to the oscillator Vc (via RC 2 × 1 kΩ / 10 µF to the Y2 side of the R47 pad), high-Z when off |
| J7, J8, J9 | see below | **used**: DAC2 D2…D13 |
| SCL1/SDA1, SCL2/SDA2 | W18/W19, N17/P18 (via R50…R54, 1 kΩ) | ST7789 display (later); not suitable for fast signals |
| EN1..EN9 | PS MIO28..36 | slow control lines from Linux (gpiochip) |
| Y3 pad (100 MHz, NC) | N18 (L13P_MRCC_34) via R51 | free |
| TP1 CLOCK_OUT | K18 (L12N_MRCC_35) | test point (clock/debug output to a scope) |
| LED D7/D5/D6/D8 | F16 / M19 / M17 / L19 | status (active low) |
| LED D3 (two LEDs in one package) | PS MIO38 green / MIO37 red (through 2N7002) | green — output on (CH1 or CH2); set by the web service through sysfs GPIO (`led.py`), clearing TRI_ENABLE of these MIOs in the SLCR (the FSBL leaves them as pulled-up inputs). MIO39 is the buzzer |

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

## Second DAC (DAC2, v3.14+)

Wiring sheet with the connectors — [wiring.html](wiring.html). Which generator channel goes
to which connector — the ROUTE register (v3.15): DAC1 goes through the PE4302, DAC2 is DC.

The second DAC904E module. The clock is **shared** with the first: pin J4.5 (CLK)
is wired to both modules, preferably with equal-length clock wires. Data — as for
DAC1 (label DACnn on the module = `dac2_dat_o[14-nn]`); within a connector the
bits go up in the order PLUG(5), RST(15), RXD(12), TXD(11). Module supply and
ground — as for DAC1.

| Bit | Label | Ball | Pair | Connector |
|---|---|---|---|---|
| D0 (LSB) | DAC14 | U18 | IO_L12P_T1_MRCC_34 | J6.11 TXD6 |
| D1 | DAC13 | U19 | IO_L12N_T1_MRCC_34 | J6.12 RXD6 |
| D2 | DAC12 | T20 | IO_L15P_T2_DQS_34 | J7.5 PLUG7 |
| D3 | DAC11 | U20 | IO_L15N_T2_DQS_34 | J7.15 RST7 |
| D4 | DAC10 | W20 | IO_L16N_T2_34 | J7.12 RXD7 |
| D5 | DAC09 | V20 | IO_L16P_T2_34 | J7.11 TXD7 |
| D6 | DAC08 | Y18 | IO_L17P_T2_34 | J8.5 PLUG8 |
| D7 | DAC07 | Y19 | IO_L17N_T2_34 | J8.15 RST8 |
| D8 | DAC06 | W16 | IO_L18N_T2_34 | J8.12 RXD8 |
| D9 | DAC05 | V16 | IO_L18P_T2_34 | J8.11 TXD8 |
| D10 | DAC04 | R16 | IO_L19P_T3_34 | J9.5 PLUG9 |
| D11 | DAC03 | R17 | IO_L19N_T3_VREF_34 | J9.15 RST9 |
| D12 | DAC02 | R18 | IO_L20N_T3_34 | J9.12 RXD9 |
| D13 (MSB) | DAC01 | T17 | IO_L20P_T3_34 | J9.11 TXD9 |

The display (ILI9341 on J7/J8, v3.7…v3.13) is removed: the new ST7789 display goes
to SCL/SDA, later. PS SPI0 (EMIO) and the LCD register stay in the bitstream, but
without pins.
