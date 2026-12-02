# enthru AWG

[English](README.md) · **Русский**

Генератор сигналов произвольной формы (DDS/AWG) на плате управления
Antminer S9 с перепаянным Zynq **XC7Z020** и ЦАП **DAC904** (14 бит),
такт **122.88 МГц** от VCXO Crystek CVHD-950. Управление — веб-интерфейс
(русский/английский), SCPI по TCP (порт 5025), командная строка и Python.

## Возможности

| | |
|---|---|
| Ядро | 122.88 Msps, 14 бит; DDS с 48-битной фазой (шаг 0.44 мкГц); синус — LUT + Тейлор, цифровой SFDR > 100 дБн |
| Формы | синус, меандр (скважность), треугольник, пила, шум, DC; фронты меандра и пилы с ограниченной полосой (BLEP) |
| Двухтон | два синуса с раздельными частотой, фазой и уровнем — тест IMD3/IMD5 (цифровой IMD3 −99.6 дБн) |
| Модуляции | AM (вкл. DSB-SC), FM, PM, FSK, PSK (BPSK), PWM; источник — синус, меандр, треугольник, пила ↑/↓, шум, PRBS-15 |
| Свип | линейный и логарифмический, время прохода, возврат, стоянки, одиночный по триггеру, маркер |
| Бурст и триггер | N периодов / бесконечно / по уровню входа; триггер — ручной, таймер, внешний (J6.5); выход sync (J6.15) |
| Arb / IQ | буфер 512 МБ в DDR, чтение PL через HP0; вещественная форма или I/Q с переносом на несущую DDS (y = I·cos − Q·sin); любая частота отсчётов до 122.88 Msps — полифазный интерполятор в PL (32 отвода × 512 фаз, образы −95 дБ); по кругу или проход на триггер |
| Файлы | SigMF, WAV (I/Q, блок auxi), raw cu8/cs8/cs16/cf32/cfile, CSV, NPY; загрузка через веб с превью огибающей и спектра |
| Уровень | цифровая амплитуда и смещение + аттенюатор PE4302 (0…31.5 дБ); режим «уровень одним числом» |
| SCPI | raw TCP 5025, IEEE 488.2, дерево команд в стиле функциональных генераторов, загрузка файлов блоком, очередь ошибок — [команды](docs/scpi.md) |
| Сервис | подстройка фазы такта ЦАП (MMCM, шаг 18 пс), замер частоты такта, сохранение настроек и автозапуск |
| Дисплей | канал к ILI9341 (PS SPI0 через EMIO, spidev) готов; экран состояния — в работе |

Подробности: [спецификация](docs/SPEC.md), [карта регистров](docs/regmap.md),
[пинаут](docs/pinout.md), [Arb/IQ](docs/arb.md), [SCPI](docs/scpi.md), [загрузочный DT](sw/boot/README.md).

## Как устроено

```
браузер ─HTTP/JSON─► web.py ─► awg.py ─mmap /dev/mem─► регистры PL (AXI-Lite, GP0)
SCPI :5025 ─► scpi.py ─────────┤
awgctl.py ─────────────────────┘   │                       │
                                   └─ буфер Arb (DDR) ◄─HP0─┘
PL: регистры → свип → DDS/формы/модуляции → Arb (DDR → интерполятор → I/Q) →
    AM → амплитуда/смещение → DAC904
```

- `fpga/rtl` — SystemVerilog, `fpga/sim` — тестбенчи xsim + анализ на Python,
  `fpga/constr` — XDC, `fpga/scripts` — сборка в Vivado.
- `sw/awg` — драйвер (`awg.py`), веб (`web.py`, `static/index.html`), CLI
  (`awgctl.py`), SCPI (`scpi.py`), чтение файлов (`arbfile.py`), коэффициенты интерполятора
  (`resamp.py`), дисплей (`lcd.py`), переводы сообщений (`i18n.py`).
- `sw/boot` — device tree с резервом памяти под Arb; `sw/scripts` — сборка
  spidev, диагностика загрузки битстрима.

## Быстрый старт (на плате)

Плата: Ubuntu 20.04 (armhf) с SD-карты, ядро 6.6 xilinx, `fpgautil`.

1. Битстрим: собрать (см. ниже) или взять готовый `awg.bit.bin`.
2. Скопировать `sw/awg/*` и `awg.bit.bin` в `/opt/enthru_awg/`.
3. Для Arb — numpy и резерв памяти:
   `sudo apt install python3-numpy` и загрузочный DT из `sw/boot`
   (инструкция и откат — в `sw/boot/README.md`).
4. Запуск вручную: `sudo /opt/enthru_awg/start.sh` — или автозапуск:
   `sudo cp sw/awg/enthru-awg.service /etc/systemd/system/ &&
   sudo systemctl enable --now enthru-awg`.
5. Открыть `http://<плата>:8080`. Язык — кнопка EN/RU в шапке (по умолчанию —
   язык браузера).

Командная строка:

    sudo ./awgctl.py set freq=10e6 wave=sine ampl=0.5
    sudo ./awgctl.py on
    sudo ./awgctl.py arb load rec.sigmf-meta play=1 freq=center
    AWG_LANG=en sudo -E ./awgctl.py          # сообщения по-английски

Python:

```python
import awg, numpy as np
a = awg.Awg()
a.arb_load(np.exp(2j*np.pi*100e3*np.arange(10000)/1e6), rate=1e6)   # I/Q, 1 Msps
a.arb_start("loop"); a.set(wave="arb", freq=10e6, ampl=0.5); a.enable(True)
```

Без платы: `python3 sw/awg/web.py --sim` — интерфейс на модели регистров.

## Сборка и проверка

- Битстрим (Vivado 2025.2):
  `mkdir -p build && cd build && vivado -mode batch -source ../fpga/scripts/build_awg.tcl`
  → `build/awg/awg.bit.bin`. В каждом битстриме обязателен PS7, иначе PS виснет
  при загрузке PL.
- Тестбенчи: `fpga/sim/run_sim.sh` (из корня, в окружении Vivado) — 9 тестов,
  включая спектральные проверки модуляций, BLEP и интерполятора.
- Чтение форматов: `python3 sw/awg/test_arbfile.py`; SCPI: `python3 sw/awg/test_scpi.py`.

## Состояние

Сделано: ядро DDS и формы, BLEP, модуляции, свип, двухтон, бурст/триггер/sync,
аттенюатор, Arb/IQ с пересчётом частоты и файлами, веб на двух языках, канал
к дисплею, SCPI. Дальше: экран состояния на дисплее, калибровка в вольтах,
опора 10 МГц (ФАПЧ на Vc VCXO).

Измерено на плате: синус 10.1 МГц на 0.45 полной шкалы — вторая гармоника
около −47 дБн (ЦАП и аналоговая часть); VCXO уходит примерно на −50 ppm
(вход Vc не подключён).
