#!/usr/bin/env python3
"""Checking the SCPI server on the register model (Awg(sim=True)):
  python3 sw/awg/test_scpi.py
"""
import os
import socket
import struct
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from awg import Awg  # noqa: E402
import scpi  # noqa: E402

fails = 0


def check(name, got, want):
    global fails
    ok = got == want
    if not ok:
        fails += 1
    print("%s %-44s %r%s" % ("ok " if ok else "BAD", name, got, "" if ok else "  (want %r)" % (want,)))


def close(name, got, want, tol=1e-6):
    global fails
    ok = abs(float(got) - want) <= tol * max(1.0, abs(want))
    if not ok:
        fails += 1
    print("%s %-44s %s%s" % ("ok " if ok else "BAD", name, got, "" if ok else "  (want %g)" % want))


def main():
    tmp = tempfile.mkdtemp(prefix="scpi-test-")
    aw = Awg(sim=True)
    dev = scpi.Device(aw, tmp)
    s = scpi.Session(dev)

    def q(msg):
        return ";".join(s.execute(msg))

    def err():
        return q("SYST:ERR?")

    check("*IDN?", q("*IDN?"), "enthru,AWG1,0,3.17")
    check("SYST:FEAT?", q("SYST:FEAT?"), '"z020,resamp,ch2,multitone,blep,invsinc,seq,ref"')
    q("*RST")
    check("*RST -> output off", q("OUTP?"), "0")
    close("*RST -> 1 MHz", q("FREQ?"), 1e6)
    check("no error", err(), '0,"No error"')

    # frequency: units, MIN/MAX, long/short form, channel suffix
    q(":SOURce1:FREQuency:CW 10.7 MHz")
    close("FREQ 10.7 MHz", q("FREQ?"), 10.7e6)
    q("FREQ 455kHz")
    close("FREQ 455kHz", q("SOUR:FREQ?"), 455e3)
    q("FREQ MAX")
    close("FREQ MAX = 0.4 fs", q("FREQ?"), 49.152e6)
    q("FREQ 55MHz")
    check("FREQ 55 MHz -> -222", err()[:4], "-222")
    q("FREQ 100 MHZ")
    check("out of range -> -222", err().split(",")[0], "-222")
    q("FREQ 1 V")
    check("bad suffix -> -131", err().split(",")[0], "-131")
    q("FREQUENCY:BOGUS 1")
    check("unknown header -> -113", err().split(",")[0], "-113")
    check("ESR CME+EXE", q("*ESR?"), str(0x20 | 0x10))
    check("ESR cleared", q("*ESR?"), "0")

    # compound commands and path inheritance
    check("compound", q("FUNC SQU;FUNC?;:FUNC:SQU:DCYC 25;DCYC?"), "SQU;25")
    check("query list", q("FUNC SIN;:VOLT 0.5;VOLT?;:VOLT:OFFS -0.1;OFFS?"), "0.5;-0.1")
    close("POW -13.5 dBFS -> atten", q("POW -13.5 DBFS;:OUTP:ATT?"), 13.5)
    close("POW?", q("POW?"), -13.5, 1e-3)
    q("OUTP:ATT 0;:VOLT 1")
    check("OUTP ON", q("OUTP ON;OUTP?"), "1")

    # modulation
    check("AM on", q("AM:STAT ON;DEPT 80;INT:FREQ 1kHz;FUNC TRI;:AM:STAT?"), "1")
    st = aw.state()
    check("AM state", (st["mod"], round(st["am_depth"], 4), st["mod_shape"]), ("am", 0.8, "triangle"))
    check("FM on switches AM off", q("FM:DEV 5e3;STAT ON;:AM:STAT?;FM:STAT?"), "0;1")
    check("FM:DEV? (set value, not quantum)", q("FM:DEV?"), "5000")
    check("AM:DEPT? (set value)", q("AM:DEPT?"), "80")
    q("FM:STAT OFF")
    check("mod off", aw.state()["mod"], "off")
    q("FSK:FREQ 10.001MHz;SOUR PRBS;INT:RATE 100;:FSK:STAT ON")
    st = aw.state()
    check("FSK", (st["mod"], st["key_src"], round(st["fsk_freq"])), ("fsk", "prbs", 10001000))
    check("FSK:SOUR?", q("FSK:SOUR?"), "PRBS")
    q("FSK:STAT OFF")

    # sweep
    q("FREQ:STAR 1kHz;STOP 1MHz;:SWE:TIME 2;SPAC LOG;STAT ON")
    st = aw.state()
    check("sweep log", (st["sweep"], st["swp_start"], st["swp_stop"]), ("log", 1e3, 1e6))
    check("FREQ:MODE?", q("FREQ:MODE?"), "SWE")
    q("SWE:SPAC LIN")
    check("spacing while on", aw.state()["sweep"], "lin")
    q("FREQ:MODE CW")
    check("sweep off", q("SWE:STAT?;SPAC?"), "0;LIN")

    # burst / trigger
    q("BURS:NCYC 5;MODE TRIG;STAT ON;:TRIG:SOUR TIM;TIM 1ms;:OUTP:SYNC:SOUR BURS")
    st = aw.state()
    check("burst ncyc", (st["burst"], st["bst_cycles"], st["trig_src"], st["sync_src"]),
          ("ncyc", 5, "timer", "burst"))
    q("BURS:NCYC INF")
    check("burst inf", (aw.state()["burst"], q("BURS:NCYC?")), ("inf", scpi.INF_NR))
    q("BURS:MODE GAT;GATE:POL INV")
    check("burst gated", (aw.state()["burst"], aw.state()["trig_edge"]), ("gated", "fall"))
    check("BURS:MODE?", q("BURS:MODE?"), "GAT")
    q("BURS:STAT OFF;:TRIG:SOUR BUS;:OUTP:SYNC:SOUR OFF")
    check("burst off", q("BURS:STAT?;:TRIG:SOUR?"), "0;BUS")
    q("*TRG;TRIG;ABOR")
    check("triggers ok", err(), '0,"No error"')

    # two-tone: parameters are set in advance
    q("TWOT:SPAC 1kHz;BAL 0;:FREQ 7.1MHz;FUNC TWOT")
    st = aw.state()
    check("twotone", (st["wave"], round(st["tt_spacing"], 3)), ("twotone", 1000.0))
    close("FREQ? = center", q("FREQ?"), 7.1e6)
    q("FUNC SIN")

    # inv-sinc: the level loss is part of POW
    q("ISIN:FMAX 49.152MHz;STAT ON")
    check("isinc on", q("ISIN?"), "1")
    close("isinc loss", float(q("ISIN:LOSS?")), -2.42007)
    q("POW -10")
    close("POW with isinc", float(q("POW?")), -10.0)
    q("ISIN OFF")
    check("isinc off", (q("ISIN?"), q("ISIN:LOSS?")), ("0", "0"))
    check("isinc err", err(), '0,"No error"')

    # multitone: comb, individual tones, norm, center
    q("MTON:COMB 1MHz,100kHz,8,SCHR;:MTON:NORM PEAK;:FUNC MTON")
    st = aw.state()
    check("multitone", (st["wave"], st["mt_count"], st["mt_norm_used"], q("FUNC?")),
          ("multitone", 8, "peak", "MTON"))
    close("MTON3:FREQ?", q("MTON3:FREQ?"), 1.2e6)
    q("MTON8:STAT OFF;:MTON2:LEV -6;:MTON2:PHAS 45")
    st = aw.state()
    check("mt tone edits", (q("MTON:COUN?"), st["mt_tones"][1]["level"], st["mt_tones"][1]["phase"],
                            q("MTON8:STAT?")), ("7", -6.0, 45.0, "0"))
    q("FREQ 10MHz")      # after MTON8:STAT? the path is reset, this is :FREQ, not MTON8:FREQ
    close("mt center", aw.state()["mt_tones"][0]["freq"], 10e6 - 300e3)
    close("FREQ? = mt center", q("FREQ?"), 10e6)
    check("mt err", err(), '0,"No error"')
    q("MTON:COMB 1MHz,1kHz")
    check("mt comb missing", err()[:4], "-109")
    q("FUNC SIN;:FREQ 7.1MHz")

    # 10 MHz reference
    check("ROSC:SOUR INT;VC", q("ROSC:SOUR INT;VC 1.2;SOUR?;VC?"), "INT;1.2")
    check("  ... DAC", aw.regs.read(0x184), int(1.2 / 3.3 * 2**24))
    check("ROSC:SOUR EXT;BWID", q("ROSC:SOUR EXT;BWID 0.2;SOUR?;BWID?;COND?"), "EXT;0.2;NOLP")
    check("ROSC:EXT:PRES?/FERR?", q("ROSC:EXT:PRES?;:ROSC:FERR?"), "0;9.91E+37")
    check("ROSC:BWID 5 -> -222", (q("*CLS;:ROSC:BWID 5"), err()[:4])[1], "-222")
    check("ROSC:SOUR OFF", q("ROSC:SOUR OFF;SOUR?;:SYST:ERR?"), 'OFF;0,"No error"')
    check("  ... pin Z", aw.regs.read(0x180) & 1, 0)

    # Arb: uploading a file as a block over TCP, then ARB:LOAD
    srv = scpi.Server(dev, "127.0.0.1", 0)
    import threading
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]
    c = socket.create_connection(("127.0.0.1", port))
    f = c.makefile("rwb")

    def tq(msg):
        f.write(msg if isinstance(msg, bytes) else msg.encode() + b"\n")
        f.flush()
        return f.readline().decode().rstrip("\n")

    n = 4096
    data = b"".join(struct.pack("<hh", int(20000 * ((i % 64) < 32) - 10000), 0) for i in range(n))
    data = data.replace(b"\n", b"\n")   # the data contains 0x0A bytes - the block does not cut them
    ln = str(len(data)).encode()
    f.write(b'MMEM:DOWN:FNAM "sq.cs16"\n')
    f.write(b"MMEM:DOWN:DATA #" + str(len(ln)).encode() + ln + data + b"\n")
    f.flush()
    check("upload ok", tq("SYST:ERR?"), '0,"No error"')
    cat = tq("MMEM:CAT?")
    check("MMEM:CAT? lists file", '"sq.cs16,BIN,%d"' % len(data) in cat, True)
    check("load", tq('ARB:SRAT 1e6;FORM AUTO;LOAD "sq.cs16";:SYST:ERR?'), '0,"No error"')
    check("ARB:LOAD?", tq("ARB:LOAD?"), '"sq.cs16"')
    check("ARB:IQ?/POIN?", tq("ARB:IQ?;POIN?"), "1;%d" % n)
    close("ARB:SRAT?", tq("ARB:SRAT?"), 1e6, 1e-6)
    check("run", tq("ARB:MODE SING;RUN;RUN?;MODE?"), "1;SING")
    check("FUNC ARB", tq("FUNC ARB;FUNC?"), "ARB")
    check("stop", tq("ARB:STOP;RUN?"), "0")
    check("missing file -> -256", tq('ARB:LOAD "nope.cs16";:SYST:ERR?').split(",")[0], "-256")
    # sequencer: a second file (same format), steps, load, table in the registers
    f.write(b'MMEM:DOWN:FNAM "sq2.cs16"\n')
    f.write(b"MMEM:DOWN:DATA #" + str(len(ln)).encode() + ln + data + b"\n")
    f.flush()
    check("seq steps", tq('ARB:SEQ:CLE;STEP "sq.cs16",3,1;STEP "sq2.cs16",TRIG,0,1;'
                          'STEP "sq.cs16",1,0,0,1,1;COUN?'), "3")
    check("seq STEP? 1", tq("ARB:SEQ:STEP? 1"), '"sq.cs16",3,1,0,0,2')
    check("seq STEP? 2", tq("ARB:SEQ:STEP? 2"), '"sq2.cs16",0,0,1,0,3')
    check("seq STEP? 3", tq("ARB:SEQ:STEP? 3"), '"sq.cs16",1,0,0,1,1')
    check("seq load", tq("ARB:SEQ:LOAD;:SYST:ERR?"), '0,"No error"')
    tab = aw.regs.seq_tab
    check("seq table step 1", tab[0:4], [0x2000_0000, 2 * n, 3, 1 | 0x100])
    check("seq table step 2", tab[4:8], [0x2000_0000 + 4 * n, 2 * n, 0, 2 | 0x200])
    check("seq table step 3", tab[8:12], [0x2000_0000, 2 * n, 1, 0 | 0x400])
    check("seq run", tq("ARB:MODE SEQ;RUN;RUN?;MODE?;SEQ:CURR?;DONE?"), "1;SEQ;1;0")
    check("sync AMARker", tq("OUTP:SYNC:SOUR AMAR;SOUR?"), "AMAR")
    check("seq bad next -> -222", tq('ARB:SEQ:CLE;STEP "sq.cs16",1,0,0,0,5;LOAD;:SYST:ERR?').split(",")[0], "-222")
    check("seq empty -> -221", tq("ARB:SEQ:CLE;LOAD;:SYST:ERR?").split(",")[0], "-221")
    tq("ARB:STOP;MODE LOOP;:OUTP:SYNC:SOUR OFF;*OPC?")
    check("bad name -> -257", tq('MMEM:DEL ".hidden";:SYST:ERR?').split(",")[0], "-257")
    check("delete", tq('MMEM:DEL "sq.cs16";:MMEM:CAT?').count("sq.cs16"), 0)
    check("errors do not stop the message", tq('FREQ 1 V;FREQ?'), "7100000")
    check("  ... error queued", tq("SYST:ERR?").split(",")[0], "-131")
    check("no temp files left", [x for x in os.listdir(tmp) if x.endswith(".part")], [])
    # channel 2
    check("OUTP2?", q("*RST;:OUTP2?;:SOUR2:MODE?;FUNC?"), "0;IND;SIN")
    check("SOUR2 track", q("SOUR2:MODE TRAC;PHAS 90;FREQ 2.5 MHz;:SOUR2:MODE?;PHAS?;FREQ?"),
          "TRAC;90;2500000")
    check("SOUR2 func/dcyc", q("SOUR2:FUNC SQU;FUNC:SQU:DCYC 25;:SOUR2:FUNC?;FUNC:SQU:DCYC?"), "SQU;25")
    check("SOUR2 volt/offs", q("SOUR2:VOLT -0.5;VOLT:OFFS 0.1;:SOUR2:VOLT?;VOLT:OFFS?"), "-0.5;0.1")
    check("SOUR2 pow", q("SOUR2:POW -6;:SOUR2:POW?"), "-6")
    check("SOUR2 path: POW after FUNC:SQU", q("SOUR2:FUNC:SQU:DCYC?;POW?"), "25;-6")
    check("OUTP2 on", q("OUTP2 ON;:OUTP2?;:OUTP2:CLIP?;:OUTP?"), "1;0;0")
    check("SOUR2:MODE ARB dual", (q("SOUR2:MODE ARB"), aw.state()["arb_dual"])[1], True)
    check("SOUR2:FUNC TWOT -> -224", (q("*CLS;:SOUR2:FUNC TWOT"), err()[:4])[1], "-224")
    check("SOUR3 -> -113", (q("*CLS;:SOUR3:FREQ 1"), err()[:4])[1], "-113")
    check("*RST CH2", q("*RST;:OUTP2?;:SOUR2:MODE?"), "0;IND")
    check("SOUR2:FM", q("SOUR2:FM:STAT ON;DEV 2kHz;INT:FREQ 50;:SOUR2:FM:STAT?;DEV?;:FM:STAT?"), "1;2000;0")
    close("SOUR2:FM driver", aw.state()["ch2_fm_dev"], 2000)
    check("SOUR2:SWE", q("SOUR2:SWE:SPAC LOG;:SOUR2:FREQ:STAR 1kHz;STOP 1MHz;:SOUR2:SWE:STAT ON;:SOUR2:SWE:STAT?;SPAC?;:SWE:STAT?"),
          "1;LOG;0")
    check("SOUR2:BURS", q("SOUR2:BURS:NCYC 4;STAT ON;:SOUR2:BURS:STAT?;NCYC?;:BURS:STAT?"), "1;4;0")
    check("ROUT", q("ROUT:CHAN1 DAC2;COMB ON;:ROUT:CHAN1?;COMB?"), "DAC2;1")
    check("COUPle", q("FREQ 1MHz;:SOUR2:FREQ:COUP RAT;COUP:RAT 3;:FREQ 2MHz;:SOUR2:FREQ?"), "6000000")
    check("SOUR2:COPY", q("AM:STAT ON;:SOUR2:COPY;:SOUR2:AM:STAT?;:SOUR2:MODE?"), "1;IND")
    check("SYNC C2CA", q("OUTP:SYNC:SOUR C2CA;:OUTP:SYNC:SOUR?;:OUTP:SYNC:SOUR OFF;:SYST:ERR?"), 'C2CA;0,"No error"')
    check("*RST route", q("*RST;:ROUT:CHAN1?;COMB?;:SOUR2:FM:STAT?;:SOUR2:FREQ:COUP?"), "DAC1;0;0;OFF")
    c.close()
    srv.shutdown()

    print("\n%s" % ("ВСЁ OK" if not fails else "ОШИБОК: %d" % fails))
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
