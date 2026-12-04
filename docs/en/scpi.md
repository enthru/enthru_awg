# SCPI: network control

**English** · [Русский](../ru/scpi.md)

The server is `sw/awg/scpi.py`. It starts together with the web UI
(`web.py`) and shares its `Awg` object: the web UI sees changes immediately
and settings are saved as usual. Raw TCP, port **5025** (`--scpi-port N`,
`0` disables it). Standalone: `sudo python3 scpi.py [--port 5025] [--sim]`.

A message ends with `\n`. Commands in one message are separated by `;`, and
the replies to the queries in one message come back on one line, also
separated by `;`. Case does not matter; both the short (`FREQ`) and long
(`FREQuency`) forms work, nodes in `[ ]` are optional, and the channel suffix
`1` is accepted (`SOUR1`, `OUTP1`); channel 2 is `SOUR2`, `OUTP2` (its own command set, below). After a command with a path, the next one
in the same message starts from the same node: `FREQ:STAR 1kHz;STOP 1MHz`,
`AM:STAT ON;DEPT 80`. A leading `:` starts from the root; a new message
always starts from the root.

Numbers take units (`10.7 MHz`, `455kHz`, `2 ms`, `50 PCT`, `-13.5 DBFS`;
`MHZ` means megahertz) and the words `MIN`, `MAX`, `DEF`. Out-of-range values
give error `-222` and are not applied. Replies are plain numbers (Hz, s, %,
°, dB). A query returns the value that was set if the instrument holds it to
within one register step (`VOLT 0.5` → `0.5`), otherwise the actual value.

Levels are **in fractions of DAC full scale and dBFS** for now; calibration
in volts and dBm is postponed (M5).

Errors go to a per-connection queue (`SYST:ERR?`, up to 20), in English as
usual for SCPI. A failing command is skipped and the rest of the message is
still executed. All commands complete immediately (`*OPC?` is always `1`).

## Example (Python, no libraries)

```python
import socket
s = socket.create_connection(("192.168.100.21", 5025))
f = s.makefile("rwb")
def q(cmd):
    f.write(cmd.encode() + b"\n"); f.flush()
    return f.readline().decode().strip()

print(q("*IDN?"))                     # enthru,AWG1,0,3.13
q("*RST;:FREQ 7.1 MHz;:POW -20;:OUTP ON;*OPC?")
q("FREQ:STAR 1kHz;STOP 10MHz;:SWE:SPAC LOG;TIME 2;STAT ON;*OPC?")
print(q("SYST:ERR?"))                 # 0,"No error"
```

pyvisa: resource `TCPIP::192.168.100.21::5025::SOCKET`,
`read_termination = write_termination = "\n"`.

## IEEE 488.2

| Command | |
|---|---|
| `*IDN?` | `enthru,AWG1,0,<bitstream version>` |
| `*RST` | output off, 1 MHz sine, 0 dBFS, attenuator 0, modulation/sweep/burst off, trigger BUS, sync off, Arb stopped (the buffer is kept) |
| `*CLS` | clear the error queue and ESR |
| `*ESE`, `*ESE?`, `*ESR?`, `*SRE`, `*SRE?`, `*STB?` | status registers (EAV — bit 2, ESB — 5, MSS — 6) |
| `*OPC`, `*OPC?`, `*WAI` | everything completes immediately |
| `*TRG` | software trigger (same as `TRIG`) |
| `*TST?` | `0` |

## Output and level

| Command | Values | |
|---|---|---|
| `OUTPut[:STATe]` | `ON`/`OFF`/`1`/`0` | DAC output |
| `[SOURce:]VOLTage[:LEVel][:IMMediate][:AMPLitude]` | −1…1 | amplitude, fraction of full scale (sign = inversion) |
| `[SOURce:]VOLTage…:OFFSet` | −1…1 | offset |
| `[SOURce:]POWer[:LEVel][:IMMediate][:AMPLitude]` | −100…0 dBFS | total level: attenuator + DAC |
| `OUTPut:ATTenuation` | 0…31.5 dB | PE4302, 0.5 dB step |
| `OUTPut:CLIP?`, `OUTPut:CLIP:CLEar` | | clip flag |
| `OUTPut:SYNC:SOURce` | `OFF CARRier BURSt TRIGger MARKer SWEep ASTart APLay AMARker C2CArrier C2BUrst C2MArker C2SWeep` | J6.15 output (ASTart/APLay — Arb pass start / pass in progress, AMARker — sequencer step with marker) |
| `OUTPut:SYNC:POLarity` | `NORMal INVerted` | |

## Waveform and frequency

| Command | Values | |
|---|---|---|
| `[SOURce:]FUNCtion[:SHAPe]` | `SINusoid SQUare TRIangle RAMP NOISe DC TWOTone ARBitrary MTONe` | |
| `[SOURce:]FREQuency[:CW\|:FIXed]` | 0…49.152 MHz (0.4·fs) | center in two-tone mode; in multitone mode — center, setting it shifts all tones |
| `[SOURce:]FUNCtion:SQUare:DCYCle` | 0…100 % | duty cycle |
| `[SOURce:]FUNCtion:BLIMit` | ON/OFF | band-limited square and saw edges (BLEP) |
| `[SOURce:]PHASe[:ADJust]` | −360…360° | phase |
| `[SOURce:]PHASe:SYNChronize` | | phase reset |

## Modulation

`STATe ON` turns this type on (and any other off); `STATe OFF` turns it off
only if this type is the active one. The modulating frequency and shape are
shared by all types.

| Command | Values |
|---|---|
| `[SOURce:]AM:STATe`, `AM[:DEPTh]`, `AM:DSSC` | depth 0…120 %; DSSC — suppressed carrier |
| `[SOURce:]FM:STATe`, `FM[:DEViation]` | deviation, Hz |
| `[SOURce:]PM:STATe`, `PM[:DEViation]` | 0…180° |
| `[SOURce:]AM\|FM\|PM\|PWM:INTernal:FREQuency` | modulating frequency, Hz |
| `[SOURce:]AM\|FM\|PM\|PWM:INTernal:FUNCtion` | `SINusoid SQUare TRIangle RAMP NRAMp NOISe` |
| `[SOURce:]FSKey:STATe`, `FSKey[:FREQuency]` | hop frequency, Hz |
| `[SOURce:]PSK:STATe`, `PSK[:PHASe]` | phase shift 0…360° |
| `[SOURce:]FSKey\|PSK:INTernal:RATE` | keying rate, Hz |
| `[SOURce:]FSKey\|PSK:SOURce` | `INTernal` (square at RATE) / `PRBS` (PRBS-15) |
| `[SOURce:]PWM:STATe`, `PWM:DCYCle:MINimum`, `PWM:DCYCle:MAXimum` | duty limits, %; turning PWM on switches to square |

## Sweep

| Command | Values | |
|---|---|---|
| `[SOURce:]SWEep:STATe` / `[SOURce:]FREQuency:MODE` | ON/OFF / `CW FIXed SWEep` | |
| `[SOURce:]SWEep:SPACing` | `LINear LOGarithmic` | can be set before turning the sweep on |
| `[SOURce:]FREQuency:STARt`, `…:STOP` | Hz | downward if start > stop |
| `[SOURce:]SWEep:TIME` | s | sweep time |
| `[SOURce:]SWEep:RTIMe` | s | return time (0 — jump) |
| `[SOURce:]SWEep:HTIMe[:STOP]`, `…:HTIMe:STARt` | 0…34.9 s | dwell at the ends |
| `[SOURce:]SWEep:MODE` | `CONTinuous SINGle` | SINGle — one pass per trigger |
| `[SOURce:]MARKer:FREQuency` | Hz | marker threshold (sync `MARKer`) |

## Burst and trigger

| Command | Values | |
|---|---|---|
| `[SOURce:]BURSt:STATe` | ON/OFF | |
| `[SOURce:]BURSt:MODE` | `TRIGgered GATed` | GATed — while input J6.5 is active |
| `[SOURce:]BURSt:NCYCles` | 1…4294967295, `INFinity` | INF — until `ABORt`; queried as `9.9E+37` |
| `[SOURce:]BURSt:PHASe` | ° | burst start phase (same as `PHASe`) |
| `[SOURce:]BURSt:GATE:POLarity` | `NORMal INVerted` | |
| `TRIGger:SOURce` | `BUS EXTernal TIMer` | BUS — only `*TRG`/`TRIG` |
| `TRIGger:SLOPe` | `POSitive NEGative` | J6.5 input edge (shared with GATE:POL) |
| `TRIGger:TIMer` | s | timer period |
| `TRIGger:DELay` | 0…34.9 s | |
| `TRIGger[:IMMediate]` | | trigger: burst, single sweep, Arb pass |
| `ABORt` | | stop the burst |

## Two-tone

`FUNC TWOT` gives two tones at `FREQ` ∓ spacing/2; when switching, the
current frequency becomes the center. Parameters can be set in advance.

| Command | Values |
|---|---|
| `[SOURce:]TWOTone:SPACing` | spacing, Hz |
| `[SOURce:]TWOTone:BALance` | tone 2 relative to tone 1, −60…60 dB |
| `[SOURce:]TWOTone:PHASe` | tone 2 phase, ° |

## Inv-sinc

Compensation of the DAC sin(x)/x droop (bitstream v3.11+ required). The level
(`POW`) includes the loss: with inv-sinc on it cannot exceed `ISIN:LOSS?`.

| Command | Values |
|---|---|
| `[SOURce:]ISINc[:STATe]` | `ON`/`OFF` |
| `[SOURce:]ISINc:FMAX` | top of the corrected band, 6.1…55.3 MHz (default 49.152 MHz) |
| `[SOURce:]ISINc:LOSS?` | level loss, dB (0 — off) |

## 10 MHz reference

Bitstream v3.13+ required; the loop runs in the web service (details — `docs/en/regmap.md`).

| Command | Values |
|---|---|
| `[SOURce:]ROSCillator:SOURce` | `OFF` (Vc pin high-Z), `INTernal` (manual Vc), `EXTernal` (lock to the reference) |
| `[SOURce:]ROSCillator:VC` | Vc for `INT`, 0…3.3 V |
| `[SOURce:]ROSCillator:BWIDth` | loop bandwidth, 0.01…0.5 Hz (default 0.1) |
| `[SOURce:]ROSCillator:EXTernal:PRESent?` | reference present |
| `[SOURce:]ROSCillator:FERRor?` | clock frequency error against the reference, ppb (`9.91E+37` — no reference) |
| `[SOURce:]ROSCillator:LOCKed?` | locked |
| `[SOURce:]ROSCillator:CONDition?` | stage: `OFF MANUAL NOREF CAL FLL PLL LOCKED HOLDOVER NOVC` |

## Channel 2

Requires bitstream v3.15+ (the second DAC904, CH2 bank 0x200 — `docs/en/regmap.md`).
`SOUR1`/`OUTP1` — channel 1 (full path), `SOUR2`/`OUTP2` — channel 2 (simplified);
`ROUTe:CHANnel1` sets which connector each goes to. Channel 2 has its own
modulation, sweep and burst — the same commands with `SOURce2:` (`SOUR2:AM:STAT ON`,
`SOUR2:SWE:STAT ON`, `SOUR2:BURS:NCYC 5` …); the trigger is shared. In `TRACk` mode
channel 2 follows the channel 1 phase (its own AM and PM apply), in `COPY` — the
waveform, in `ARB` only its own AM applies. Sync sources `C2CA/C2BU/C2MA/C2SW` —
channel 2 carrier, burst, marker and sweep start.

| Command | Values |
|---|---|
| `OUTPut2[:STATe]` | `ON`/`OFF` |
| `OUTPut2:CLIP?` | channel 2 clipped (cleared by `OUTP:CLIP:CLE`, shared) |
| `SOURce2:MODE` | `INDependent` (own DDS), `TRACk` (channel 1 phase + `PHAS`), `COPY` (channel 1 waveform, own level; `VOLT` < 0 — inverted), `ARB` (Q of Arb pairs, channel 1 — I without upconversion) |
| `SOURce2:FUNCtion[:SHAPe]` | `SIN SQU TRI RAMP NOIS DC` (square and saw without BLEP) |
| `SOURce2:FUNCtion:SQUare:DCYCle` | 0…100 % |
| `SOURce2:FREQuency[:CW]` | frequency for `IND`, 0…0.4·fs |
| `SOURce2:PHASe[:ADJust]` | ° — own phase (`IND`, the reset is shared — `PHAS:SYNC`) or offset from channel 1 (`TRAC`) |
| `SOURce2:VOLTage[:AMPLitude]` | −1…1 FS |
| `SOURce2:VOLTage:OFFSet` | −1…1 FS |
| `SOURce2:POWer[:AMPLitude]` | level, dBFS (inv-sinc included) |

| `SOURce2:SWEep:TRIGger` | start / restart the channel 2 sweep |
| `SOURce2:FREQuency:COUPle[:MODE]` | `OFF`, `RATio` (f2 = f1 · RAT), `OFFSet` (f2 = f1 + OFFS) |
| `SOURce2:FREQuency:COUPle:RATio` / `:OFFSet` | ratio / offset, Hz |
| `SOURce2:VOLTage:COUPle` | `ON` — channel 2 amplitude and offset = channel 1 |
| `SOURce2:COPY` | copy channel 1 settings (frequency, waveform, level, modulation, sweep, burst) |
| `ROUTe:CHANnel1` | channel 1 connector: `DAC1` (through the PE4302), `DAC2` (DC, no attenuator); channel 2 is on the other |
| `ROUTe:COMBine` | `ON` — the channel 1 connector outputs the sum of channels 1 and 2 |

Example — quadrature: `SOUR2:MODE TRAC;PHAS 90;:OUTP2 ON`. Channel 1 without the
attenuator and FM on channel 2: `ROUT:CHAN1 DAC2;:SOUR2:FM:STAT ON;DEV 5kHz`.

## Multitone

`FUNC MTON` gives a sum of up to 8 sines (bitstream v3.10+ required). Tones can
be set in advance or on the fly; enabled tones take the channels in order. After
a tone change the phases of all tones are reset together. Modulation and sweep
are not available in this mode.

| Command | Values |
|---|---|
| `[SOURce:]MTONe<n>:STATe` | tone n (1…8, no suffix — 1) on: `ON`/`OFF` |
| `[SOURce:]MTONe<n>:FREQuency` | tone frequency, Hz |
| `[SOURce:]MTONe<n>:LEVel` | level relative to the other tones, −80…0 dB |
| `[SOURce:]MTONe<n>:PHASe` | phase, ° |
| `[SOURce:]MTONe:NORMalize` | `SUM` — the levels add up to full scale (no clipping at any phases); `PEAK` — by the peak of the sum over the common period (if the period is too long — as `SUM`) |
| `[SOURce:]MTONe:COMB <start>,<step>,<n>[,ZERO\|SCHRoeder\|RANDom[,<dB>]]` | comb: n tones from start with step spacing, the rest are turned off (set only) |
| `[SOURce:]MTONe:COUNt?` | number of enabled tones |

Example: `MTON:COMB 1MHz,100kHz,8,SCHR;:MTON:NORM PEAK;:FUNC MTON`.

## Arb / IQ and files

Files live in the Arb directory (`/var/lib/enthru_awg/arb`, the same one the
web UI uses). Formats and parameters are as in [Arb/IQ](arb.md).

| Command | |
|---|---|
| `MMEMory:CATalog?` | `<used>,<free>,"name,BIN,size",…` |
| `MMEMory:DOWNload:FNAMe "name"` | name for the next upload |
| `MMEMory:DOWNload:DATA #<n><length><data>` | upload a file (IEEE 488.2 block, written straight to the SD card) |
| `MMEMory:DELete "name"` | delete |
| `[SOURce:]ARB:FORMat "ci16_le"\|AUTO` | data type (AUTO — from the extension/header) |
| `[SOURce:]ARB:SRATe <Hz>\|AUTO` | sample rate (AUTO — from the file); the query returns the rate of the loaded waveform |
| `[SOURce:]ARB:GAIN`, `ARB:NORMalize ON\|OFF` | gain; peak normalization to 95 % |
| `[SOURce:]ARB:RANGe <start>,<count>\|ALL` | part of the file, in samples |
| `[SOURce:]ARB:LOAD "name"` | load into the buffer with the settings above; the query returns the loaded name |
| `[SOURce:]ARB:MODE` | `LOOP SINGle SEQuence` (one pass per trigger / sequencer) |
| `[SOURce:]ARB:RUN`, `ARB:STOP`, `ARB:RUN?` | start / stop / is it playing |
| `[SOURce:]ARB:POINts?`, `ARB:DURation?`, `ARB:IQ?`, `ARB:UNDerrun?` | length, s, I/Q or not, data underrun seen |
| `[SOURce:]ARB:CENTer?` | carrier stored in the file (0 — none) |
| `[SOURce:]ARB:SEQuence:CLEar` | clear the step list (per SCPI session) |
| `[SOURce:]ARB:SEQuence:STEP "name",<loops>[,<wait>,<marker>,<stop>[,<next>]]` | append a step: loops `0`/`TRIGger` — until a trigger; flags `0/1`; next — step number from 1 (default — the following one) |
| `[SOURce:]ARB:SEQuence:STEP? <n>` | step n: `"name",loops,wait,marker,stop,next` |
| `[SOURce:]ARB:SEQuence:COUNt?` | steps in the list |
| `[SOURce:]ARB:SEQuence:LOAD` | load the segments (FORM, SRAT, GAIN, NORM — as for LOAD) and the table into the instrument |
| `[SOURce:]ARB:SEQuence:CURRent?`, `WAITing?`, `DONE?` | playing step (from 1), waiting for a trigger, stopped by a "stop" step |

To send the waveform to the output use `FUNC ARB`; the I/Q carrier is `FREQ`.

```python
data = open("wefax.wav", "rb").read()
n = str(len(data)).encode()
f.write(b'MMEM:DOWN:FNAM "wefax.wav"\n')
f.write(b"MMEM:DOWN:DATA #" + str(len(n)).encode() + n + data + b"\n"); f.flush()
q('ARB:SRAT AUTO;FORM AUTO;LOAD "wefax.wav";MODE SING;RUN;:FUNC ARB;*OPC?')
q("FREQ %s;:OUTP ON;:TRIG;*OPC?" % q("ARB:CENT?"))
```

Sequencer (bitstream v3.12+, details — `docs/en/arb.md`): a preamble on a
trigger, 10 loops of data, then idle until the next trigger:

```python
q('ARB:SEQ:CLE;STEP "pre.cs16",1,1;STEP "data.cs16",10;STEP "idle.cs16",0,0,1')
q("ARB:SRAT 1e6;SEQ:LOAD;:ARB:MODE SEQ;RUN;:FUNC ARB;:OUTP:SYNC:SOUR AMAR;*OPC?")
```

## System

| Command | |
|---|---|
| `SYSTem:ERRor[:NEXT]?` | `<code>,"<text>"`, `0,"No error"` when empty |
| `SYSTem:ERRor:COUNt?` | number of errors in the queue |
| `SYSTem:VERSion?` | `1999.0` |
| `SYSTem:FEATures?` | bitstream profile and what it contains: `"z010,cic,ch2,multitone,blep,invsinc,seq,ref"` (z020 — `resamp` instead of `cic`) |
| `STATus:PRESet` | does nothing (for compatibility) |

Codes: −102 syntax, −104 data type, −108/−109 extra/missing parameter,
−113 undefined header, −131 suffix, −151 string, −200 execution error (text
from the driver), −221 settings conflict, −222 out of range, −224 illegal
value, −250/−256/−257 files, −350 queue overflow, −363 message too long.

Test: `python3 sw/awg/test_scpi.py` (register model, including TCP and block
upload).
