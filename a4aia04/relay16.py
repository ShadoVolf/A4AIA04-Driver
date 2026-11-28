"""Драйвер 16-канального RS-485 релейного модуля.

Поддерживаются два распространённых варианта протокола:

* protocol="coil" (по умолчанию): реле отображены на coils
  0x0000..0x000F, FC01 - чтение, FC05/FC0F - запись;

* protocol="register": реле отображены на holding-регистры 1..16,
  запись FC06 значением 0x0100 (ВКЛ) / 0x0200 (ВЫКЛ), чтение FC03
  (чтение трактуёт 0x0001/0x0100/0xFF00 как ВКЛ). Такой протокол
  используют модули вида "RS485 16 Channel Relay Module" - см. драйвер
  relay_controller.py в проекте Power_Measure.

Модуль и плата АЦП обычно висят на одном COM-порте: передайте общий
ModbusRtuClient в параметре client, адрес модуля задаётся отдельно.
"""

from __future__ import annotations

import logging
import time
from typing import Sequence

from .modbus_rtu import ModbusRtuClient

log = logging.getLogger("a4aia04.relay16")

REG_CMD_ON = 0x0100   # register-протокол: реле ВКЛ
REG_CMD_OFF = 0x0200  # register-протокол: реле ВЫКЛ
REG_ON_VALUES = frozenset({0x0001, 0x0100, 0xFF00})


class Relay16:
    """Управление 16-канальным релейным модулем по RS-485.

    Пример::

        from a4aia04 import Relay16

        relay = Relay16("/dev/ttyUSB0", address=2)                  # coil-протокол
        relay = Relay16("/dev/ttyUSB0", address=2, protocol="register")  # регистровый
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
        protocol: str = "coil",
        reg_base: int = 0,
    ) -> None:
        if not 1 <= channels <= 64:
            raise ValueError("channels должен быть 1..64")
        if protocol not in ("coil", "register"):
            raise ValueError("protocol должен быть 'coil' или 'register'")
        if protocol == "register" and reg_base == 0:
            reg_base = 1  # адресация регистров на таких платах начинается с 1
        self.channels = channels
        self.protocol = protocol
        self.reg_base = reg_base
        self.address = address
        self._client = client or ModbusRtuClient(
            port=port, baudrate=baudrate, timeout=timeout, slave=address, retries=retries
        )

    @property
    def client(self) -> ModbusRtuClient:
        return self._client

    # ------------------------------------------------------------------ #
    # Внутренние операции, зависящие от протокола
    # ------------------------------------------------------------------ #

    def _check_channel(self, channel: int) -> None:
        if not 1 <= channel <= self.channels:
            raise ValueError(f"Номер реле должен быть 1..{self.channels}")

    def _write_one(self, channel: int, state: bool) -> None:
        idx = channel - 1
        if self.protocol == "coil":
            self._client.write_coil(idx, state, slave=self.address)
        else:
            self._client.write_register(
                self.reg_base + idx,
                REG_CMD_ON if state else REG_CMD_OFF,
                slave=self.address,
            )

    def _read_all(self) -> list[bool]:
        if self.protocol == "coil":
            return self._client.read_coils(0, self.channels, slave=self.address)
        regs = self._client.read_holding_registers(
            self.reg_base, self.channels, slave=self.address
        )
        return [reg in REG_ON_VALUES for reg in regs]

    # ------------------------------------------------------------------ #
    # Публичный API
    # ------------------------------------------------------------------ #

    def on(self, channel: int) -> None:
        """Включить реле (1..16)."""
        self._check_channel(channel)
        self._write_one(channel, True)

    def off(self, channel: int) -> None:
        """Выключить реле (1..16)."""
        self._check_channel(channel)
        self._write_one(channel, False)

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
        return self._read_all()[channel - 1]

    def states(self) -> list[bool]:
        """Состояния всех реле одним запросом (индекс 0 = реле 1)."""
        return self._read_all()

    def set_all(self, states: Sequence[bool]) -> None:
        """Установить все реле (coil: одним кадром FC0F, register: по одному)."""
        if len(states) != self.channels:
            raise ValueError(f"Ожидается {self.channels} значений")
        if self.protocol == "coil":
            self._client.write_coils(0, list(states), slave=self.address)
        else:
            for idx, state in enumerate(states):
                self._write_one(idx + 1, state)

    def all_on(self) -> None:
        """Включить все реле."""
        self.set_all([True] * self.channels)

    def all_off(self) -> None:
        """Выключить все реле."""
        self.set_all([False] * self.channels)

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
