#!/usr/bin/env python3
"""Вольтметр постоянного тока на плате A4AIA04 + RS-485 релейный модуль.

Релейный модуль используется для переключения режимов измерения:
каждый режим включает своё реле, которое подключает измеряемую цепь
к нужному каналу АЦП (напрямую или через делитель напряжения).

Примеры::

    # Непрерывное измерение в режиме 0..5 В (канал CH1):
    python scripts/voltmeter_dc.py -p /dev/ttyUSB0 --mode ch1

    # Измерение до 50 В через делитель 1:10 (реле 3):
    python scripts/voltmeter_dc.py -p /dev/ttyUSB0 --mode div10

    # 50 показаний с усреднением по 10 замерам:
    python scripts/voltmeter_dc.py -p COM3 --mode ch2 --samples 10 --count 50
"""

from __future__ import annotations

import argparse
import statistics
import sys
import time
from dataclasses import dataclass

from a4aia04 import A4AIA04, Relay16


@dataclass(frozen=True)
class Mode:
    """Режим измерения: какое реле замкнуть и какой канал АЦП читать."""

    name: str
    label: str
    relay: int         # канал реле (1..16), 0 - реле не переключать
    adc_channel: int   # канал АЦП (1..4)
    multiplier: float  # множитель (коэффициент делителя напряжения)


#: Таблица режимов. Скорректируйте под вашу схему подключения.
MODES: dict[str, Mode] = {
    "ch1":    Mode("ch1",    "Канал CH1 напрямую, 0..5 В",           relay=1, adc_channel=1, multiplier=1.0),
    "ch2":    Mode("ch2",    "Канал CH2 напрямую, 0..10 В",          relay=2, adc_channel=2, multiplier=1.0),
    "div10":  Mode("div10",  "Через делитель 1:10, до 50 В (CH1)",   relay=3, adc_channel=1, multiplier=10.0),
    "div100": Mode("div100", "Через делитель 1:100, до 500 В (CH1)", relay=4, adc_channel=1, multiplier=100.0),
    "ext5":   Mode("ext5",   "Внешний вход 5 (реле 5, канал CH1)",   relay=5, adc_channel=1, multiplier=1.0),
    "ext6":   Mode("ext6",   "Внешний вход 6 (реле 6, канал CH2)",   relay=6, adc_channel=2, multiplier=1.0),
}


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Вольтметр DC на A4AIA04 с переключением режимов через RS-485 реле",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("-p", "--port", required=True, help="COM-порт, например /dev/ttyUSB0 или COM3")
    parser.add_argument("--baud", type=int, default=9600, help="скорость RS-485")
    parser.add_argument("--adc-address", type=int, default=1, help="Modbus-адрес платы A4AIA04")
    parser.add_argument("--relay-address", type=int, default=2, help="Modbus-адрес релейного модуля")
    parser.add_argument("--mode", choices=sorted(MODES), default="ch1", help="режим измерения")
    parser.add_argument("--list-modes", action="store_true", help="показать таблицу режимов и выйти")
    parser.add_argument("--no-relay", action="store_true", help="не переключать реле (без релейного модуля)")
    parser.add_argument("--interval", type=float, default=1.0, help="период вывода показаний, с")
    parser.add_argument("--samples", type=int, default=5, help="число замеров для усреднения")
    parser.add_argument("--count", type=int, default=0, help="сколько показаний вывести (0 = бесконечно)")
    return parser.parse_args(argv)


def select_mode(args: argparse.Namespace, adc: A4AIA04, relay: Relay16 | None) -> Mode:
    mode = MODES[args.mode]
    if relay is None or mode.relay == 0:
        return mode
    relay.all_off()          # детерминированное состояние: все реле разомкнуты
    relay.on(mode.relay)     # замыкаем реле выбранного режима
    info = adc.channel_info(mode.adc_channel)
    print(f"Режим: {mode.label} (реле {mode.relay}, канал АЦП {mode.adc_channel}, x{mode.multiplier:g})")
    print(f"Диапазон канала: {info.vmin:g}..{info.vmax:g} {info.unit}")
    return mode


def read_averaged(adc: A4AIA04, mode: Mode, samples: int) -> tuple[float, float]:
    """Вернуть (среднее, минимум) по(samples) замерам в вольтах."""
    values: list[float] = []
    for _ in range(samples):
        reading = adc.read_channel(mode.adc_channel)
        values.append(reading.value * mode.multiplier)
    return statistics.fmean(values), min(values)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    logging_setup()

    if args.list_modes:
        print(f"{'Режим':8} {'Описание':40} {'Реле':>4} {'АЦП':>4} {'Множитель':>10}")
        for mode in MODES.values():
            print(f"{mode.name:8} {mode.label:40} {mode.relay:>4} {mode.adc_channel:>4} {mode.multiplier:>10:g}")
        return 0

    adc = A4AIA04(args.port, baudrate=args.baud, address=args.adc_address)
    relay = None if args.no_relay else Relay16(args.port, baudrate=args.baud, address=args.relay_address)

    try:
        mode = select_mode(args, adc, relay)
        history: list[float] = []
        shown = 0
        print("Ctrl+C - остановить измерения")
        while args.count <= 0 or shown < args.count:
            mean_v, min_v = read_averaged(adc, mode, max(1, args.samples))
            history.append(mean_v)
            stamp = time.strftime("%H:%M:%S")
            print(f"[{stamp}] U = {mean_v:8.3f} В   (min за показание {min_v:8.3f} В)")
            shown += 1
            if args.count <= 0 or shown < args.count:
                time.sleep(max(0.0, args.interval))
        # Итоговая статистика сессии
        print("")
        print(f"Замеров: {len(history)}")
        print(f"Среднее: {statistics.fmean(history):.3f} В")
        print(f"Минимум: {min(history):.3f} В")
        print(f"Максимум: {max(history):.3f} В")
        return 0
    except KeyboardInterrupt:
        print("")
        print("Измерения остановлены")
        return 0
    finally:
        if relay is not None:
            try:
                relay.all_off()
            except Exception:
                pass
            relay.close()
        adc.close()


def logging_setup() -> None:
    import logging

    logging.basicConfig(level=logging.WARNING, format="%(levelname)s: %(message)s")


if __name__ == "__main__":
    sys.exit(main())
