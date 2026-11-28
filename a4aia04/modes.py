"""Таблица режимов измерения вольтметра.

Режим определяет, какое реле замкнуть (подключение входа к нужной цепи),
какой канал АЦП читать и с каким множителем пересчитывать показания
(коэффициент делителя напряжения).

Скорректируйте таблицу под вашу схему подключения.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Mode:
    """Режим измерения: какое реле замкнуть и какой канал АЦП читать."""

    name: str
    label: str
    relay: int         # канал реле (1..16), 0 - реле не переключать
    adc_channel: int   # канал АЦП (1..4)
    multiplier: float  # множитель (коэффициент делителя напряжения)


MODES: dict[str, Mode] = {
    "ch1":    Mode("ch1",    "Канал CH1 напрямую, 0..5 В",           relay=1, adc_channel=1, multiplier=1.0),
    "ch2":    Mode("ch2",    "Канал CH2 напрямую, 0..10 В",          relay=2, adc_channel=2, multiplier=1.0),
    "div10":  Mode("div10",  "Через делитель 1:10, до 50 В (CH1)",   relay=3, adc_channel=1, multiplier=10.0),
    "div100": Mode("div100", "Через делитель 1:100, до 500 В (CH1)", relay=4, adc_channel=1, multiplier=100.0),
    "ext5":   Mode("ext5",   "Внешний вход 5 (реле 5, канал CH1)",   relay=5, adc_channel=1, multiplier=1.0),
    "ext6":   Mode("ext6",   "Внешний вход 6 (реле 6, канал CH2)",   relay=6, adc_channel=2, multiplier=1.0),
}
