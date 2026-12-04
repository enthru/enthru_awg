# SCPI: управление по сети

[English](../en/scpi.md) · **Русский**

Сервер — `sw/awg/scpi.py`, запускается вместе с веб-интерфейсом (`web.py`,
тот же объект `Awg`: веб сразу видит изменения, настройки сохраняются как
обычно). Raw TCP, порт **5025** (`--scpi-port N`, `0` — выключить).
Отдельно: `sudo python3 scpi.py [--port 5025] [--sim]`.

Сообщение заканчивается `\n`; команды в одном сообщении — через `;`, ответы
на запросы в одном сообщении — тоже через `;` одной строкой. Регистр букв не
важен, допустимы короткая (`FREQ`) и длинная (`FREQuency`) формы,
необязательные узлы в `[ ]`, суффикс канала `1` (`SOUR1`, `OUTP1`); канал 2 — `SOUR2`, `OUTP2` (свой набор команд, ниже).
После команды с путём следующая в том же сообщении начинается от того же
узла: `FREQ:STAR 1kHz;STOP 1MHz`, `AM:STAT ON;DEPT 80`. С `:` — от корня;
новое сообщение всегда начинается от корня.

Числа — с единицами (`10.7 MHz`, `455kHz`, `2 ms`, `50 PCT`, `-13.5 DBFS`;
`MHZ` — мегагерцы) и словами `MIN`, `MAX`, `DEF`. Выход за пределы — ошибка
`-222`, значение не применяется. Ответы — числа без единиц (Гц, с, %, °, дБ).
Запрос возвращает заданное значение, если прибор держит его с точностью до
шага регистра (`VOLT 0.5` → `0.5`), иначе — фактическое.

Уровни пока **в долях полной шкалы ЦАП и dBFS** — калибровка в вольтах и dBm
отложена (M5).

Ошибки — в очереди подключения (`SYST:ERR?`, до 20), тексты по-английски,
как принято в SCPI; ошибочная команда пропускается, остальные в сообщении
выполняются. Все команды выполняются сразу (`*OPC?` всегда `1`).

## Пример (Python, без библиотек)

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

pyvisa: ресурс `TCPIP::192.168.100.21::5025::SOCKET`,
`read_termination = write_termination = "\n"`.

## IEEE 488.2

| Команда | |
|---|---|
| `*IDN?` | `enthru,AWG1,0,<версия битстрима>` |
| `*RST` | выход выкл., синус 1 МГц, 0 dBFS, аттенюатор 0, модуляция/свип/бурст выкл., триггер BUS, sync выкл., Arb стоп (буфер не трогается) |
| `*CLS` | очистить очередь ошибок и ESR |
| `*ESE`, `*ESE?`, `*ESR?`, `*SRE`, `*SRE?`, `*STB?` | регистры состояния (EAV — бит 2, ESB — 5, MSS — 6) |
| `*OPC`, `*OPC?`, `*WAI` | всё выполняется сразу |
| `*TRG` | программный триггер (как `TRIG`) |
| `*TST?` | `0` |

## Выход и уровень

| Команда | Значения | |
|---|---|---|
| `OUTPut[:STATe]` | `ON`/`OFF`/`1`/`0` | выход ЦАП |
| `[SOURce:]VOLTage[:LEVel][:IMMediate][:AMPLitude]` | −1…1 | амплитуда, доля полной шкалы (знак — инверсия) |
| `[SOURce:]VOLTage…:OFFSet` | −1…1 | смещение |
| `[SOURce:]POWer[:LEVel][:IMMediate][:AMPLitude]` | −100…0 dBFS | итоговый уровень: аттенюатор + ЦАП |
| `OUTPut:ATTenuation` | 0…31.5 дБ | PE4302, шаг 0.5 |
| `OUTPut:CLIP?`, `OUTPut:CLIP:CLEar` | | признак клипа |
| `OUTPut:SYNC:SOURce` | `OFF CARRier BURSt TRIGger MARKer SWEep ASTart APLay AMARker C2CArrier C2BUrst C2MArker C2SWeep` | выход J6.15 (ASTart/APLay — начало прохода Arb / идёт проход, AMARker — шаг секвенсора с маркером) |
| `OUTPut:SYNC:POLarity` | `NORMal INVerted` | |

## Форма и частота

| Команда | Значения | |
|---|---|---|
| `[SOURce:]FUNCtion[:SHAPe]` | `SINusoid SQUare TRIangle RAMP NOISe DC TWOTone ARBitrary MTONe` | |
| `[SOURce:]FREQuency[:CW\|:FIXed]` | 0…49.152 МГц (0.4·fs) | в двухтоне — центр; в мультитоне — центр, установка сдвигает все тоны |
| `[SOURce:]FUNCtion:SQUare:DCYCle` | 0…100 % | скважность |
| `[SOURce:]FUNCtion:BLIMit` | ON/OFF | фронты меандра и пилы с ограниченной полосой (BLEP) |
| `[SOURce:]PHASe[:ADJust]` | −360…360° | фаза |
| `[SOURce:]PHASe:SYNChronize` | | сброс фазы |

## Модуляция

`STATe ON` включает этот вид (другой выключается), `STATe OFF` — выключает,
если включён именно он. Частота и форма модулирующего сигнала общие для всех
видов.

| Команда | Значения |
|---|---|
| `[SOURce:]AM:STATe`, `AM[:DEPTh]`, `AM:DSSC` | глубина 0…120 %; DSSC — подавленная несущая |
| `[SOURce:]FM:STATe`, `FM[:DEViation]` | девиация, Гц |
| `[SOURce:]PM:STATe`, `PM[:DEViation]` | 0…180° |
| `[SOURce:]AM\|FM\|PM\|PWM:INTernal:FREQuency` | частота модулирующего, Гц |
| `[SOURce:]AM\|FM\|PM\|PWM:INTernal:FUNCtion` | `SINusoid SQUare TRIangle RAMP NRAMp NOISe` |
| `[SOURce:]FSKey:STATe`, `FSKey[:FREQuency]` | вторая частота, Гц |
| `[SOURce:]PSK:STATe`, `PSK[:PHASe]` | сдвиг фазы 0…360° |
| `[SOURce:]FSKey\|PSK:INTernal:RATE` | скорость манипуляции, Гц |
| `[SOURce:]FSKey\|PSK:SOURce` | `INTernal` (меандр с RATE) / `PRBS` (PRBS-15) |
| `[SOURce:]PWM:STATe`, `PWM:DCYCle:MINimum`, `PWM:DCYCle:MAXimum` | границы скважности, %; включение PWM переключает на меандр |

## Свип

| Команда | Значения | |
|---|---|---|
| `[SOURce:]SWEep:STATe` / `[SOURce:]FREQuency:MODE` | ON/OFF / `CW FIXed SWEep` | |
| `[SOURce:]SWEep:SPACing` | `LINear LOGarithmic` | можно менять до включения |
| `[SOURce:]FREQuency:STARt`, `…:STOP` | Гц | вниз — если start > stop |
| `[SOURce:]SWEep:TIME` | с | проход |
| `[SOURce:]SWEep:RTIMe` | с | возврат (0 — скачком) |
| `[SOURce:]SWEep:HTIMe[:STOP]`, `…:HTIMe:STARt` | 0…34.9 с | стоянка на концах |
| `[SOURce:]SWEep:MODE` | `CONTinuous SINGle` | SINGle — один проход по триггеру |
| `[SOURce:]MARKer:FREQuency` | Гц | порог маркера (sync `MARKer`) |

## Бурст и триггер

| Команда | Значения | |
|---|---|---|
| `[SOURce:]BURSt:STATe` | ON/OFF | |
| `[SOURce:]BURSt:MODE` | `TRIGgered GATed` | GATed — пока активен вход J6.5 |
| `[SOURce:]BURSt:NCYCles` | 1…4294967295, `INFinity` | INF — до `ABORt`; в ответе `9.9E+37` |
| `[SOURce:]BURSt:PHASe` | ° | начальная фаза пачки (= `PHASe`) |
| `[SOURce:]BURSt:GATE:POLarity` | `NORMal INVerted` | |
| `TRIGger:SOURce` | `BUS EXTernal TIMer` | BUS — только `*TRG`/`TRIG` |
| `TRIGger:SLOPe` | `POSitive NEGative` | фронт входа J6.5 (общий с GATE:POL) |
| `TRIGger:TIMer` | с | период таймера |
| `TRIGger:DELay` | 0…34.9 с | |
| `TRIGger[:IMMediate]` | | триггер: пачка, одиночный свип, проход Arb |
| `ABORt` | | остановить пачку |

## Двухтон

`FUNC TWOT` — два тона на `FREQ` ∓ spacing/2; при переключении текущая
частота становится центром. Параметры можно задать заранее.

| Команда | Значения |
|---|---|
| `[SOURce:]TWOTone:SPACing` | разнос, Гц |
| `[SOURce:]TWOTone:BALance` | тон 2 относительно тона 1, −60…60 дБ |
| `[SOURce:]TWOTone:PHASe` | фаза тона 2, ° |

## Inv-sinc

Компенсация спада ЦАП sin(x)/x (нужен битстрим v3.11+). Уровень (`POW`)
учитывает потерю: при включённом inv-sinc он не выше `ISIN:LOSS?`.

| Команда | Значения |
|---|---|
| `[SOURce:]ISINc[:STATe]` | `ON`/`OFF` |
| `[SOURce:]ISINc:FMAX` | верх полосы коррекции, 6.1…55.3 МГц (по умолчанию 49.152 МГц) |
| `[SOURce:]ISINc:LOSS?` | потеря уровня, дБ (0 — выключен) |

## Опора 10 МГц

Нужен битстрим v3.13+; петля работает в веб-сервисе (подробно — `docs/ru/regmap.md`).

| Команда | Значения |
|---|---|
| `[SOURce:]ROSCillator:SOURce` | `OFF` (вывод Vc в Z), `INTernal` (Vc вручную), `EXTernal` (подстройка по опоре) |
| `[SOURce:]ROSCillator:VC` | Vc для `INT`, 0…3.3 В |
| `[SOURce:]ROSCillator:BWIDth` | полоса петли, 0.01…0.5 Гц (по умолчанию 0.1) |
| `[SOURce:]ROSCillator:EXTernal:PRESent?` | опора есть |
| `[SOURce:]ROSCillator:FERRor?` | ошибка частоты такта относительно опоры, ppb (`9.91E+37` — опоры нет) |
| `[SOURce:]ROSCillator:LOCKed?` | захвачено |
| `[SOURce:]ROSCillator:CONDition?` | этап: `OFF MANUAL NOREF CAL FLL PLL LOCKED HOLDOVER NOVC` |

## Канал 2

Нужен битстрим v3.15+ (второй DAC904, банк CH2 0x200 — `docs/ru/regmap.md`).
`SOUR1`/`OUTP1` — канал 1 (полный тракт), `SOUR2`/`OUTP2` — канал 2 (упрощённый);
на какой разъём идёт каждый, задаёт `ROUTe:CHANnel1`. Модуляции, свип и бурст
у канала 2 свои — те же команды с `SOURce2:` (`SOUR2:AM:STAT ON`, `SOUR2:SWE:STAT ON`,
`SOUR2:BURS:NCYC 5` …); триггер общий. В режиме `TRACk` канал 2 следует за фазой
канала 1 (действуют свои AM и PM), в `COPY` — за формой, в `ARB` — свой только AM.
Источники sync `C2CA/C2BU/C2MA/C2SW` — несущая, пачка, маркер и начало свипа канала 2.

| Команда | Значения |
|---|---|
| `OUTPut2[:STATe]` | `ON`/`OFF` |
| `OUTPut2:CLIP?` | было насыщение в канале 2 (сброс — `OUTP:CLIP:CLE`, общий) |
| `SOURce2:MODE` | `INDependent` (свой DDS), `TRACk` (фаза канала 1 + `PHAS`), `COPY` (форма канала 1, свой уровень; `VOLT` < 0 — инверсия), `ARB` (Q пар Arb, канал 1 — I без переноса) |
| `SOURce2:FUNCtion[:SHAPe]` | `SIN SQU TRI RAMP NOIS DC` (меандр и пила без BLEP) |
| `SOURce2:FUNCtion:SQUare:DCYCle` | 0…100 % |
| `SOURce2:FREQuency[:CW]` | частота для `IND`, 0…0.4·fs |
| `SOURce2:PHASe[:ADJust]` | ° — своя фаза (`IND`, сброс общий — `PHAS:SYNC`) или сдвиг от канала 1 (`TRAC`) |
| `SOURce2:VOLTage[:AMPLitude]` | −1…1 FS |
| `SOURce2:VOLTage:OFFSet` | −1…1 FS |
| `SOURce2:POWer[:AMPLitude]` | уровень, dBFS (с учётом inv-sinc) |

| `SOURce2:SWEep:TRIGger` | запуск / перезапуск свипа канала 2 |
| `SOURce2:FREQuency:COUPle[:MODE]` | `OFF`, `RATio` (f2 = f1 · RAT), `OFFSet` (f2 = f1 + OFFS) |
| `SOURce2:FREQuency:COUPle:RATio` / `:OFFSet` | отношение / сдвиг, Гц |
| `SOURce2:VOLTage:COUPle` | `ON` — амплитуда и смещение канала 2 = канала 1 |
| `SOURce2:COPY` | скопировать настройки канала 1 (частота, форма, уровень, модуляция, свип, бурст) |
| `ROUTe:CHANnel1` | разъём канала 1: `DAC1` (через PE4302), `DAC2` (DC, без аттенюатора); канал 2 — на другом |
| `ROUTe:COMBine` | `ON` — на разъёме канала 1 сумма каналов 1 и 2 |

Пример — квадратура: `SOUR2:MODE TRAC;PHAS 90;:OUTP2 ON`. Канал 1 без аттенюатора
и FM на канале 2: `ROUT:CHAN1 DAC2;:SOUR2:FM:STAT ON;DEV 5kHz`.

## Мультитон

`FUNC MTON` — сумма до 8 синусов (нужен битстрим v3.10+). Тоны задаются заранее
или на ходу; включённые тоны занимают каналы по порядку. После изменения тонов
фазы всех тонов сбрасываются вместе. Модуляция и свип в этом режиме недоступны.

| Команда | Значения |
|---|---|
| `[SOURce:]MTONe<n>:STATe` | тон n (1…8, без номера — 1) включён: `ON`/`OFF` |
| `[SOURce:]MTONe<n>:FREQuency` | частота тона, Гц |
| `[SOURce:]MTONe<n>:LEVel` | уровень относительно других тонов, −80…0 дБ |
| `[SOURce:]MTONe<n>:PHASe` | фаза, ° |
| `[SOURce:]MTONe:NORMalize` | `SUM` — сумма уровней = полная шкала (без клипа при любых фазах); `PEAK` — по пику суммы на общем периоде (если период слишком длинный — как `SUM`) |
| `[SOURce:]MTONe:COMB <start>,<step>,<n>[,ZERO\|SCHRoeder\|RANDom[,<дБ>]]` | гребёнка: n тонов от start с шагом step, остальные выключаются (только установка) |
| `[SOURce:]MTONe:COUNt?` | число включённых тонов |

Пример: `MTON:COMB 1MHz,100kHz,8,SCHR;:MTON:NORM PEAK;:FUNC MTON`.

## Arb / IQ и файлы

Файлы — в каталоге Arb (`/var/lib/enthru_awg/arb`, тот же, что в вебе).
Форматы и параметры — как в [Arb/IQ](arb.md).

| Команда | |
|---|---|
| `MMEMory:CATalog?` | `<занято>,<свободно>,"имя,BIN,размер",…` |
| `MMEMory:DOWNload:FNAMe "имя"` | имя для следующей загрузки |
| `MMEMory:DOWNload:DATA #<n><длина><данные>` | загрузить файл (блок IEEE 488.2, пишется сразу на карту) |
| `MMEMory:DELete "имя"` | удалить |
| `[SOURce:]ARB:FORMat "ci16_le"\|AUTO` | тип данных (AUTO — по расширению/заголовку) |
| `[SOURce:]ARB:SRATe <Гц>\|AUTO` | частота отсчётов (AUTO — из файла); запрос — частота загруженной формы |
| `[SOURce:]ARB:GAIN`, `ARB:NORMalize ON\|OFF` | усиление; нормировка пика к 95 % |
| `[SOURce:]ARB:RANGe <начало>,<число>\|ALL` | участок файла, отсчёты |
| `[SOURce:]ARB:LOAD "имя"` | загрузить в буфер с параметрами выше; запрос — имя загруженного |
| `[SOURce:]ARB:MODE` | `LOOP SINGle SEQuence` (один проход на триггер / секвенсор) |
| `[SOURce:]ARB:RUN`, `ARB:STOP`, `ARB:RUN?` | пуск / стоп / играет ли |
| `[SOURce:]ARB:POINts?`, `ARB:DURation?`, `ARB:IQ?`, `ARB:UNDerrun?` | длина, с, I/Q ли, был ли недобор данных |
| `[SOURce:]ARB:CENTer?` | несущая из файла (0 — нет) |
| `[SOURce:]ARB:SEQuence:CLEar` | очистить список шагов (в сеансе SCPI) |
| `[SOURce:]ARB:SEQuence:STEP "имя",<повторов>[,<ждать>,<маркер>,<стоп>[,<далее>]]` | добавить шаг: повторов `0`/`TRIGger` — до триггера; флаги `0/1`; далее — номер шага с 1 (по умолчанию следующий) |
| `[SOURce:]ARB:SEQuence:STEP? <n>` | шаг n: `"имя",повторов,ждать,маркер,стоп,далее` |
| `[SOURce:]ARB:SEQuence:COUNt?` | шагов в списке |
| `[SOURce:]ARB:SEQuence:LOAD` | загрузить сегменты (FORM, SRAT, GAIN, NORM — как у LOAD) и таблицу в прибор |
| `[SOURce:]ARB:SEQuence:CURRent?`, `WAITing?`, `DONE?` | играющий шаг (с 1), ждёт ли триггер, остановлен ли шагом «стоп» |

Чтобы форма шла на выход — `FUNC ARB`; несущая I/Q — `FREQ`.

```python
data = open("wefax.wav", "rb").read()
n = str(len(data)).encode()
f.write(b'MMEM:DOWN:FNAM "wefax.wav"\n')
f.write(b"MMEM:DOWN:DATA #" + str(len(n)).encode() + n + data + b"\n"); f.flush()
q('ARB:SRAT AUTO;FORM AUTO;LOAD "wefax.wav";MODE SING;RUN;:FUNC ARB;*OPC?')
q("FREQ %s;:OUTP ON;:TRIG;*OPC?" % q("ARB:CENT?"))
```

Секвенсор (битстрим v3.12+, подробно — `docs/ru/arb.md`): преамбула по триггеру,
10 повторов данных, затем пауза до следующего триггера:

```python
q('ARB:SEQ:CLE;STEP "pre.cs16",1,1;STEP "data.cs16",10;STEP "idle.cs16",0,0,1')
q("ARB:SRAT 1e6;SEQ:LOAD;:ARB:MODE SEQ;RUN;:FUNC ARB;:OUTP:SYNC:SOUR AMAR;*OPC?")
```

## Системные

| Команда | |
|---|---|
| `SYSTem:ERRor[:NEXT]?` | `<код>,"<текст>"`, `0,"No error"` — пусто |
| `SYSTem:ERRor:COUNt?` | число ошибок в очереди |
| `SYSTem:VERSion?` | `1999.0` |
| `SYSTem:FEATures?` | профиль битстрима и что в нём есть: `"z010,cic,ch2,multitone,blep,invsinc,seq,ref"` (z020 — `resamp` вместо `cic`) |
| `STATus:PRESet` | ничего не делает (для совместимости) |

Коды: −102 синтаксис, −104 тип данных, −108/−109 лишний/нет параметра,
−113 неизвестная команда, −131 единица, −151 строка, −200 ошибка выполнения
(текст от драйвера), −221 конфликт настроек, −222 вне диапазона, −224
недопустимое значение, −250/−256/−257 файлы, −350 очередь переполнена,
−363 слишком длинное сообщение.

Проверка: `python3 sw/awg/test_scpi.py` (модель регистров, в т.ч. TCP и
загрузка блоком).
