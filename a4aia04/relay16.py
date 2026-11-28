"""Драйвер 16-канального RS-485 релейного модуля (Modbus RTU).

Подходит для типовых китайских модулей "RS485 16 Channel Relay Module",
которые отображают реле на coils 0x0000..0x000F и поддерживают
функции Modbus FC01 (чтение), FC05/FC0F (запись). Если ваш модуль
использует кастомный протокол (например, кадры вида FF 55 ...) -
используйте вариант прошивки с Modbus RTU либо допишите транспорт.

Модуль и плата АЦП обычно висят на одном COM-порте: передайте общий
ModbusRtuClient в параметре client, адрес модуля задаётся отдельно.
"""

from __future__ import annotations

import logging
import time
from typing import Sequence

from .modbus_rtu import ModbusRtuClient

log = logging.getLogger("a4aia04.relay16")


class Relay16:
    """Управление 16-канальным релейным модулем по RS-485.

    Пример::

        from a4aia04 import Relay16

        relay = Relay16("/dev/ttyUSB0", address=2)
        relay.on(1)           # включить реле 1
        print(relay.states()) # [True, False, ...]
        relay.all_off()
    """

    def __init__(
        self,
        port: str | None = None,
        *,
        baudrate: int = 9600,
        address: int = 2,
        timeout: float = 0.5,
        retries: int = 1,
        channels: int = 16,
        client: ModbusRtuClient | None = None,
    ) -> None:
        if not 1 <= channels <= 64:
            raise ValueError("channels должен быть 1..64")
        self.channels = channels
        self.address = address
        self._client = client or ModbusRtuClient(
            port=port, baudrate=baudrate, timeout=timeout, slave=address, retries=retries
        )

    @property
    def client(self) -> ModbusRtuClient:
        return self._client

    # ------------------------------------------------------------------ #

    def _check_channel(self, channel: int) -> None:
        if not 1 <= channel <= self.channels:
            raise ValueError(f"Номер реле должен быть 1..{self.channels}")

    def on(self, channel: int) -> None:
        """Включить реле (1..16)."""
        self._check_channel(channel)
        self._client.write_coil(channel - 1, True, slave=self.address)

    def off(self, channel: int) -> None:
        """Выключить реле (1..16)."""
        self._check_channel(channel)
        self._client.write_coil(channel - 1, False, slave=self.address)

    def set(self, channel: int, state: bool) -> None:
        """Установить реле в состояние True/False."""
        self.on(channel) if state else self.off(channel)

    def toggle(self, channel: int) -> bool:
        """Переключить реле и вернуть его новое состояние."""
        new = not self.state(channel)
        self.set(channel, new)
        return new

    def state(self, channel: int) -> bool:
        """Текущее состояние реле (True = замкнуто)."""
        self._check_channel(channel)
        return self._client.read_coils(channel - 1, 1, slave=self.address)[0]

    def states(self) -> list[bool]:
        """Состояния всех реле одним запросом (индекс 0 = реле 1)."""
        return self._client.read_coils(0, self.channels, slave=self.address)

    def set_all(self, states: Sequence[bool]) -> None:
        """Установить все реле сразу (длина списка = числу реле)."""
        if len(states) != self.channels:
            raise ValueError(f"Ожидается {self.channels} значений")
        self._client.write_coils(0, list(states), slave=self.address)

    def all_on(self) -> None:
        """Включить все реле."""
        self._client.write_coils(0, [True] * self.channels, slave=self.address)

    def all_off(self) -> None:
        """Выключить все реле."""
        self._client.write_coils(0, [False] * self.channels, slave=self.address)

    def pulse(self, channel: int, seconds: float) -> None:
        """Включить реле на заданное время, затем выключить."""
        self.on(channel)
        time.sleep(seconds)
        self.off(channel)

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> "Relay16":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()
