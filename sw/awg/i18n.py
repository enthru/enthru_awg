"""Перевод сообщений (ошибок) на английский / message translation to English.

Исходные сообщения в коде — русские (форматные строки с %s/%r/%d/%g/%x).
tr(msg, "en") ищет шаблон, совпадающий с готовым сообщением, и подставляет
значения в английский шаблон; вложенные сообщения ("Arb: %s") переводятся
рекурсивно. Неизвестное сообщение возвращается как есть.

lang_from_env() — язык командной строки: AWG_LANG, иначе LANG/LC_ALL
(ru* — русский, иначе английский).
"""
import os
import re

CATALOG = {
    # awg.py
    "нет доступа к %s — запускать от root": "no access to %s — run as root",
    "ID = 0x%08x, ожидался 0x%08x: битстрим AWG не загружен?": "ID = 0x%08x, expected 0x%08x: is the AWG bitstream loaded?",
    "битстрим v%d.%d устарел — нужен v3.6+": "bitstream v%d.%d is too old — v3.6+ required",
    "%s: неизвестное значение %r": "%s: unknown value %r",
    "Arb: нужен битстрим v3.8+": "Arb: bitstream v3.8+ required",
    "Arb: нет буфера awg_buf в device tree (или он вне ОЗУ) — sw/boot/mk_awg_dtb.sh": "Arb: no awg_buf buffer in the device tree (or it is outside RAM) — sw/boot/mk_awg_dtb.sh",
    "Arb: пересчёт частоты и I/Q — нужен битстрим v3.9+": "Arb: resampling and I/Q require bitstream v3.9+",
    "Arb: частота отсчётов %g Гц вне 0…%g": "Arb: sample rate %g Hz is outside 0…%g",
    "Arb: частота отсчётов %g Гц слишком мала": "Arb: sample rate %g Hz is too low",
    "Arb: частота %g Гц — в этом битстриме только fs/2^k": "Arb: rate %g Hz — this bitstream supports only fs/2^k",
    "Arb: пустая форма": "Arb: empty waveform",
    "Arb: %d отсчётов не помещается в буфер (%d)": "Arb: %d samples do not fit in the buffer (%d)",
    "Arb: частота отсчётов не задана в файле — укажите rate": "Arb: the file has no sample rate — set rate",
    "Arb: участок вне файла (%d отсчётов)": "Arb: range is outside the file (%d samples)",
    "Arb: неизвестный режим %r": "Arb: unknown mode %r",
    "Arb: не удалось восстановить %s: %s": "Arb: could not restore %s: %s",
    "Arb: секвенсор — нужен битстрим v3.12+": "Arb: sequencer requires bitstream v3.12+",
    "Arb: нет сегментов": "Arb: no segments",
    "Arb: сегментов больше %d": "Arb: more than %d segments",
    "Arb: у сегментов разная частота отсчётов (%g и %g Гц)": "Arb: segments have different sample rates (%g and %g Hz)",
    "Arb: нет шагов": "Arb: no steps",
    "Arb: шагов больше %d": "Arb: more than %d steps",
    "Arb: шаг %d — нет сегмента %r": "Arb: step %d — no segment %r",
    "Arb: шаг %d — переход на несуществующий шаг %d": "Arb: step %d — next step %d does not exist",
    "Arb: шаг %d — повторов %d вне 0…%d": "Arb: step %d — loops %d outside 0…%d",
    "Arb: сегменты секвенсора не загружены": "Arb: sequencer segments are not loaded",
    "нет шагов": "no steps",
    "опора 10 МГц: нужен битстрим v3.13+": "10 MHz reference: bitstream v3.13+ required",
    "опора: не удалось восстановить: %s": "reference: could not restore: %s",
    "второй канал: нужен битстрим v3.15+": "channel 2: bitstream v3.15+ required",
    "CH2: не удалось восстановить: %s": "CH2: could not restore: %s",
    "флаги шага: w, m, s": "step flags: w, m, s",
    "Arb: %s": "Arb: %s",
    "неизвестный свип: %r": "unknown sweep: %r",
    "неизвестные параметры: %s": "unknown parameters: %s",
    "неизвестная форма: %r": "unknown waveform: %r",
    "модуляция и свип недоступны в режиме двухтона": "modulation and sweep are not available in two-tone mode",
    "модуляция и свип недоступны в режиме мультитона": "modulation and sweep are not available in multitone mode",
    "мультитон: нужен битстрим v3.10+": "multitone: bitstream v3.10+ required",
    "inv-sinc: нужен битстрим v3.11+": "inv-sinc: bitstream v3.11+ required",
    "мультитон: нет включённых тонов": "multitone: no tones enabled",
    "mt_tones: нужен список до %d тонов": "mt_tones: a list of up to %d tones is required",
    "mt_comb: неизвестные фазы %r": "mt_comb: unknown phases %r",
    "неизвестная модуляция: %r": "unknown modulation: %r",
    "неизвестная форма модуляции: %r": "unknown modulation shape: %r",
    "неизвестный источник FSK/PSK: %r": "unknown FSK/PSK key source: %r",
    # arbfile.py
    "неизвестный тип данных %r": "unknown data type %r",
    "неподдерживаемый тип данных %r": "unsupported data type %r",
    "%s: нет данных": "%s: no data",
    "SigMF: нет core:datatype": "SigMF: no core:datatype",
    "SigMF-архив: нет .sigmf-meta/.sigmf-data": "SigMF archive: no .sigmf-meta/.sigmf-data",
    "WAV: не RIFF/WAVE": "WAV: not RIFF/WAVE",
    "WAV: нет блока fmt или data": "WAV: no fmt or data chunk",
    "WAV: %d каналов (нужно 1 — вещественный, 2 — I/Q)": "WAV: %d channels (need 1 — real, 2 — I/Q)",
    "WAV: формат 0x%x не поддерживается": "WAV: format 0x%x is not supported",
    "CSV: нет чисел": "CSV: no numbers",
    "NPY: тип %s не поддерживается": "NPY: type %s is not supported",
    "нет файла %s": "no such file %s",
    "неизвестный формат %r — укажите fmt (%s)": "unknown format %r — set fmt (%s)",
    # web.py, awgctl.py
    "нет имени файла": "no file name",
    "загрузка оборвалась": "upload was interrupted",
    "not found": "not found",
    "Arb: нет в битстриме": "Arb: not in this bitstream",
    "загружено %d отсчётов (%s, %.6g Hz, gain %.4g)": "loaded %d samples (%s, %.6g Hz, gain %.4g)",
    "в файле нет несущей (center)": "the file has no center frequency",
    "нет связи": "no connection",
}

_SPEC = re.compile(r"%[-+ #0]*\d*(?:\.\d+)?[sdrgxXfe]")
_PATTERNS = []
for _ru, _en in CATALOG.items():
    parts = _SPEC.split(_ru)
    rx = "(.+?)".join(re.escape(p) for p in parts)
    _PATTERNS.append((re.compile("^" + rx + "$", re.S), _SPEC.split(_en), len(parts) - 1))
# длинные шаблоны раньше: "Arb: %s" — в последнюю очередь
_PATTERNS.sort(key=lambda p: -len(p[0].pattern))


def tr(msg, lang="en"):
    """Перевести готовое сообщение (русское) на язык lang ("ru" — как есть)."""
    msg = str(msg)
    if lang != "en" or not re.search("[А-Яа-яЁё]", msg):
        return msg
    for rx, en_parts, n in _PATTERNS:
        m = rx.match(msg)
        if m:
            vals = [tr(v, lang) for v in m.groups()]
            out = en_parts[0]
            for i in range(n):
                out += vals[i] + en_parts[i + 1]
            return out
    return msg


def lang_from_env():
    v = os.environ.get("AWG_LANG") or os.environ.get("LC_ALL") or os.environ.get("LANG") or ""
    return "ru" if v.lower().startswith("ru") else "en"


if __name__ == "__main__":
    for m in ["Arb: частота отсчётов 2e+08 Гц вне 0…1.2288e+08",
              "Arb: нет файла /x/y.cu8", "Arb: неизвестный формат '.iq' — укажите fmt (cu8, ci8)",
              "WAV: 6 каналов (нужно 1 — вещественный, 2 — I/Q)", "что-то новое"]:
        print(tr(m))
