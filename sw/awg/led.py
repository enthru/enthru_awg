"""Светодиод D3 платы S9 (два светодиода, PS MIO через 2N7002): MIO38 — зелёный,
MIO37 — красный. Управление — sysfs GPIO (gpiochip zynq_gpio), PL не нужен.
MIO39 рядом — пищалка, не трогать.

Зелёный — выход включён (CH1 или CH2). Опрос регистров в потоке веб-сервиса:
ловит и включение из awgctl / SCPI.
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
    """FSBL образа оставляет MIO37/38 с TRI_ENABLE (выход выключен, подтяжка
    вверх). Снять TRI_ENABLE (бит 0 MIO_PIN_n в SLCR;
    мультиплексор там уже GPIO). Действует до перезагрузки."""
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
        if v & 0xFE == 0:                            # только если пин — GPIO
            w[(0x700 + 4 * p) >> 2] = v & ~1
    # SLCR обратно не запирать: ядро отпирает его при загрузке и пишет в него
    # без проверки (fpga manager: сдвигатели уровней PS<->PL, сбросы PL) —
    # в запертом SLCR эти записи теряются, и первое чтение регистра вешает PS
    w.release()
    m.close()


class Led:
    """GPIO-выход MIO n (0/1). Недоступен (нет sysfs, нет прав) — молча ничего."""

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
    """Поток: зелёный D3 = выход включён (любой канал); красный — выключен."""
    green, red = Led(GREEN), Led(RED)
    if green.path is None:
        return None
    red.set(False)
    green.set(False)
    try:
        _mio_out((GREEN, RED))           # после записи 0: пин включается уже погашенным
    except OSError:
        return None

    def loop():
        while True:
            try:
                green.set(awg.output_on())
            except Exception:  # noqa: BLE001 — индикация не должна ронять сервис
                pass
            time.sleep(period)
    t = threading.Thread(target=loop, daemon=True)
    t.start()
    return t
