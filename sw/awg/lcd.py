"""ILI9341 display (240x320, SPI, RGB565) on J7/J8.

Since bitstream v3.14 there are no pins: J7/J8 went to the second DAC, PS SPI0 and the LCD register
have no pins; the display moves to an ST7789 (SCL/SDA). This file is a stub.

SPI - the PS SPI0 controller (Cadence) through EMIO, from Linux - /dev/spidevN.0
(overlay spi0-lcd.dtbo + module spidev.ko, see start.sh).
DC / RST / backlight - the LCD register (0xC4) in the PL.

Python 3.8, stdlib only.

    sudo python3 lcd.py            # test: ID, fills, bars, frame time
"""
import ctypes
import fcntl
import glob
import os
import struct
import time

from awg import _MemRegs

R_LCD = 0xC4
LCD_DC, LCD_RST, LCD_BL = 1, 2, 4

SPI_IOC_MESSAGE_1 = 0x40206B00          # _IOW('k', 0, struct spi_ioc_transfer)
SPEED_HZ = 25_000_000                    # SPI0 limit through EMIO
CHUNK = 65536                            # bufsiz spidev (start.sh: insmod bufsiz=65536)

W, H = 320, 240                          # landscape orientation

# MADCTL: MY 0x80, MX 0x40, MV 0x20, BGR 0x08
MADCTL_LANDSCAPE = 0x20 | 0x08


def rgb565(r, g, b):
    return ((r & 0xF8) << 8) | ((g & 0xFC) << 3) | (b >> 3)


def find_spidev():
    """spidev whose DT node is lcd@0 (the bus number is dynamic)."""
    for d in sorted(glob.glob("/sys/class/spidev/spidev*")):
        try:
            name = open(d + "/device/of_node/name").read().strip("\0\n")
        except OSError:
            continue
        if name == "lcd":
            return "/dev/" + os.path.basename(d)
    raise OSError("spidev для дисплея не найден (оверлей spi0-lcd / spidev.ko?)")


class Spi:
    def __init__(self, dev=None, speed=SPEED_HZ):
        self.fd = os.open(dev or find_spidev(), os.O_RDWR)
        self.speed = speed

    def xfer(self, tx, rx_len=0):
        """One transfer with CS: tx, then rx_len bytes read (half duplex
        in one transaction: we read while sending zeros after tx)."""
        n = len(tx) + rx_len
        txb = ctypes.create_string_buffer(bytes(tx) + bytes(rx_len), n)
        rxb = ctypes.create_string_buffer(n) if rx_len else None
        tr = struct.pack("<QQIIHBBBBBB",
                         ctypes.addressof(txb),
                         ctypes.addressof(rxb) if rxb else 0,
                         n, self.speed, 0, 8, 0, 0, 0, 0, 0)
        fcntl.ioctl(self.fd, SPI_IOC_MESSAGE_1, tr)
        return rxb.raw[len(tx):] if rxb else b""

    def write(self, data):
        mv = memoryview(data)
        for i in range(0, len(mv), CHUNK):
            self.xfer(mv[i:i + CHUNK])


class Lcd:
    def __init__(self, regs=None, spi=None):
        self.regs = regs or _MemRegs()
        self.spi = spi or Spi()
        self.ctl = self.regs.read(R_LCD) & 7

    def _ctl(self, mask, on):
        self.ctl = (self.ctl | mask) if on else (self.ctl & ~mask)
        self.regs.write(R_LCD, self.ctl)
        self.regs.read(R_LCD)            # wait for the write before SPI starts

    def backlight(self, on):
        self._ctl(LCD_BL, on)

    def cmd(self, c, data=b""):
        self._ctl(LCD_DC, False)
        self.spi.xfer(bytes([c]))
        if data:
            self._ctl(LCD_DC, True)
            self.spi.write(bytes(data))

    def read(self, c, n):
        """Register read: command and n bytes in one transaction (DC = 0).
        For 24/32-bit ILI9341 reads the first bit is a dummy clock."""
        self._ctl(LCD_DC, False)
        return self.spi.xfer(bytes([c]), n)

    def reset(self):
        self._ctl(LCD_RST, False)
        time.sleep(0.01)
        self._ctl(LCD_RST, True)
        time.sleep(0.12)

    def init(self):
        self.reset()
        self.cmd(0x01)                   # SWRESET
        time.sleep(0.12)
        self.cmd(0x11)                   # SLPOUT
        time.sleep(0.12)
        self.cmd(0x3A, [0x55])           # COLMOD: 16 bits
        self.cmd(0x36, [MADCTL_LANDSCAPE])
        self.cmd(0x29)                   # DISPON
        self.backlight(True)

    def window(self, x0, y0, x1, y1):
        self.cmd(0x2A, struct.pack(">HH", x0, x1))
        self.cmd(0x2B, struct.pack(">HH", y0, y1))
        self._ctl(LCD_DC, False)
        self.spi.xfer(b"\x2C")           # RAMWR
        self._ctl(LCD_DC, True)

    def blit(self, x, y, w, h, data):
        """data - w*h RGB565 pixels, high byte first."""
        self.window(x, y, x + w - 1, y + h - 1)
        self.spi.write(data)

    def fill(self, x, y, w, h, color):
        self.window(x, y, x + w - 1, y + h - 1)
        px = struct.pack(">H", color)
        n = w * h
        line = px * min(n, CHUNK // 2)
        while n > 0:
            k = min(n, CHUNK // 2)
            self.spi.xfer(line[:2 * k])
            n -= k


def _test():
    lcd = Lcd()
    lcd.init()
    print("RDDID  (0x04):", lcd.read(0x04, 4).hex())
    print("RDDST  (0x09):", lcd.read(0x09, 5).hex())
    print("RDDPM  (0x0A):", lcd.read(0x0A, 2).hex(), "(после DISPON ожидается 9c)")
    print("RDDCOLMOD (0x0C):", lcd.read(0x0C, 2).hex(), "(16 бит: 05/55)")
    for name, c in (("красный", rgb565(255, 0, 0)), ("зелёный", rgb565(0, 255, 0)),
                    ("синий", rgb565(0, 0, 255)), ("белый", 0xFFFF)):
        t = time.monotonic()
        lcd.fill(0, 0, W, H, c)
        print("заливка %-8s %.1f мс" % (name, (time.monotonic() - t) * 1e3))
        time.sleep(0.4)
    bars = [0xFFFF, rgb565(255, 255, 0), rgb565(0, 255, 255), rgb565(0, 255, 0),
            rgb565(255, 0, 255), rgb565(255, 0, 0), rgb565(0, 0, 255), 0x0000]
    for i, c in enumerate(bars):
        lcd.fill(i * W // 8, 0, W // 8, H, c)
    lcd.fill(0, 0, 40, 20, rgb565(255, 0, 0))   # marker: top left corner
    print("полосы: белый..чёрный слева направо, красная метка в левом верхнем углу")


if __name__ == "__main__":
    _test()
