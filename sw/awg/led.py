"""D3 LED of the S9 board (two LEDs, PS MIO through 2N7002): MIO38 - green,
MIO37 - red. Controlled through sysfs GPIO (gpiochip zynq_gpio), no PL needed.
MIO39 next to them is the buzzer, do not touch.

Green - output on (CH1 or CH2). Registers are polled in a web service thread:
this also catches enabling from awgctl / SCPI.
"""
import glob
import os
import threading
import time

GREEN, RED = 38, 37
SYS = "/sys/class/gpio"


def _base():
    for c in glob.glob(os.path.join(SYS, "gpiochip*")):
        try:
            with open(os.path.join(c, "label")) as f:
                if f.read().strip() == "zynq_gpio":
                    with open(os.path.join(c, "base")) as f2:
                        return int(f2.read())
        except OSError:
            pass
    return None


def _mio_out(pins):
    """The image's FSBL leaves MIO37/38 with TRI_ENABLE (output off, pulled
    up). Clear TRI_ENABLE (bit 0 of MIO_PIN_n in the SLCR;
    the mux there is already GPIO). Lasts until reboot."""
    import mmap
    import struct
    fd = os.open("/dev/mem", os.O_RDWR | os.O_SYNC)
    try:
        m = mmap.mmap(fd, 4096, mmap.MAP_SHARED, mmap.PROT_READ | mmap.PROT_WRITE, offset=0xF8000000)
    finally:
        os.close(fd)
    w = memoryview(m).cast("I")
    w[0x008 >> 2] = 0xDF0D                           # SLCR_UNLOCK
    for p in pins:
        v = w[(0x700 + 4 * p) >> 2]
        if v & 0xFE == 0:                            # only if the pin is a GPIO
            w[(0x700 + 4 * p) >> 2] = v & ~1
    # do not lock the SLCR again: the kernel unlocks it at boot and writes to it
    # without checking (fpga manager: PS<->PL level shifters, PL resets) -
    # in a locked SLCR these writes are lost, and the first register read hangs the PS
    w.release()
    m.close()


class Led:
    """GPIO output MIO n (0/1). Unavailable (no sysfs, no permission) - silently does nothing."""

    def __init__(self, mio):
        self.path, self.val = None, None
        b = _base()
        if b is None:
            return
        g = os.path.join(SYS, "gpio%d" % (b + mio))
        try:
            if not os.path.isdir(g):
                with open(os.path.join(SYS, "export"), "w") as f:
                    f.write(str(b + mio))
            with open(os.path.join(g, "direction"), "w") as f:
                f.write("out")
            self.path = os.path.join(g, "value")
        except OSError:
            self.path = None

    def set(self, on):
        on = bool(on)
        if self.path is None or on == self.val:
            return
        try:
            with open(self.path, "w") as f:
                f.write("1" if on else "0")
            self.val = on
        except OSError:
            pass


def run(awg, period=0.2):
    """Thread: green D3 = output on (any channel); red - off."""
    green, red = Led(GREEN), Led(RED)
    if green.path is None:
        return None
    red.set(False)
    green.set(False)
    try:
        _mio_out((GREEN, RED))           # after writing 0: the pin is enabled already dark
    except OSError:
        return None

    def loop():
        while True:
            try:
                green.set(awg.output_on())
            except Exception:  # noqa: BLE001 - the indication must not bring the service down
                pass
            time.sleep(period)
    t = threading.Thread(target=loop, daemon=True)
    t.start()
    return t
