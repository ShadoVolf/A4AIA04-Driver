"""Драйвер платы АЦП A4AIA04 (4 канала, RS-485, Modbus RTU).

Карта регистров приведена по инструкции модуля eletechsup N4AIA04
(четырёхканальный сбор напряжения/тока с Modbus RTU). Если ваша плата
A4AIA04 от другого производителя - сверьте карту регистров с её мануалом
и при необходимости поправьте константы ниже.

Каналы по умолчанию:

==== ================== ========= ========== ========= =================
Канал Сигнал             Регистр   Диапазон   Шаг       Точность
==== ================== ========= ========== ========= =================
CH1  V1 - напряжение    0x0000    0..5 В     0.01 В    1 %
CH2  V2 - напряжение    0x0001    0..10 В    0.01 В    1 %
CH3  C1 - ток           0x0002    0..20 мА   0.1 мА    1 %
CH4  C2 - ток           0x0003    0..20 мА   0.1 мА    1 %
==== ================== ========= ========== ========= =================

Плата и релейный модуль обычно висят на одном COM-порте: передайте
общий ModbusRtuClient в параметре client, адреса устройств задаются
отдельно.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from .modbus_rtu import ModbusRtuClient

log = logging.getLogger("a4aia04.driver")

# --------------------------------------------------------------------- #
# Карта регистров (base = 0)
# --------------------------------------------------------------------- #

REG_CH1 = 0x0000  # V1, 0..5 В, шаг 0.01 В
REG_CH2 = 0x0001  # V2, 0..10 В, шаг 0.01 В
REG_CH3 = 0x0002  # C1, 0..20 мА, шаг 0.1 мА
REG_CH4 = 0x0003  # C2, 0..20 мА, шаг 0.1 мА

REG_DEVICE_ADDRESS = 0x0100  # Modbus-адрес устройства (FC06)
REG_BAUD_RATE = 0x0101       # Код скорости (FC06), см. BAUD_CODES

#: Код скорости -> значение baud rate (сверьте с мануалом вашей платы).
BAUD_CODES = {
    1200: 0,
    2400: 1,
    4800: 2,
    9600: 3,
    14400: 4,
    19200: 5,
    38400: 6,
    57600: 7,
    115200: 8,
}


@dataclass(frozen=True)
class ChannelInfo:
    """Описание одного измерительного канала."""

    index: int          # номер канала 1..4
    name: str           # имя, например "CH1 (V1)"
    kind: str           # "voltage" или "current"
    unit: str           # единица измерения ("В" / "мА")
    scale: float        # значение = raw * scale
    vmin: float         # нижняя граница диапазона
    vmax: float         # верхняя граница диапазона
    register: int       # адрес holding-регистра


CHANNELS: tuple[ChannelInfo, ...] = (
    ChannelInfo(1, "CH1 (V1)", "voltage", "В", 0.01, 0.0, 5.0, REG_CH1),
    ChannelInfo(2, "CH2 (V2)", "voltage", "В", 0.01, 0.0, 10.0, REG_CH2),
    ChannelInfo(3, "CH3 (C1)", "current", "мА", 0.1, 0.0, 20.0, REG_CH3),
    ChannelInfo(4, "CH4 (C2)", "current", "мА", 0.1, 0.0, 20.0, REG_CH4),
)


@dataclass(frozen=True)
class Reading:
    """Результат одного измерения."""

    channel: ChannelInfo
    raw: int
    value: float

    @property
    def unit(self) -> str:
        return self.channel.unit

    def __str__(self) -> str:
        return f"{self.channel.name}: {self.value:.2f} {self.unit}"


class A4AIA04:
    """Драйвер платы АЦП A4AIA04.

    Пример::

        from a4aia04 import A4AIA04, ModbusRtuClient, Relay16

        client = ModbusRtuClient("/dev/ttyUSB0")
        adc = A4AIA04(client=client, address=1)
        relay = Relay16(client=client, address=2)
        print(adc.read_channel(1))          # CH1 (V1): 3.42 В
    """

    #: Описания каналов, индекс = номер канала - 1
    CHANNELS = CHANNELS

    def __init__(
        self,
        port: str | None = None,
        *,
        baudrate: int = 9600,
        address: int = 1,
        timeout: float = 0.5,
        retries: int = 1,
        client: ModbusRtuClient | None = None,
    ) -> None:
        self.address = address
        self._client = client or ModbusRtuClient(
            port=port, baudrate=baudrate, timeout=timeout, slave=address, retries=retries
        )

    @property
    def client(self) -> ModbusRtuClient:
        """Доступ к базовому Modbus-клиенту (для нестандартных запросов)."""
        return self._client

    # ------------------------------------------------------------------ #
    # Измерения
    # ------------------------------------------------------------------ #

    @staticmethod
    def channel_info(channel: int) -> ChannelInfo:
        if not 1 <= channel <= len(CHANNELS):
            raise ValueError(f"Канал должен быть 1..{len(CHANNELS)}")
        return CHANNELS[channel - 1]

    def read_raw(self, channel: int) -> int:
        """Сырое значение канала (1..4) как целое число."""
        info = self.channel_info(channel)
        return self._client.read_holding_registers(info.register, 1, slave=self.address)[0]

    def read_channel(self, channel: int) -> Reading:
        """Измерение одного канала с пересчётом в инженерные единицы."""
        info = self.channel_info(channel)
        raw = self._client.read_holding_registers(info.register, 1, slave=self.address)[0]
        return Reading(channel=info, raw=raw, value=raw * info.scale)

    def read_all(self) -> list[Reading]:
        """Измерение всех четырёх каналов одним запросом."""
        regs = self._client.read_holding_registers(REG_CH1, len(CHANNELS), slave=self.address)
        readings: list[Reading] = []
        for info, raw in zip(CHANNELS, regs):
            readings.append(Reading(channel=info, raw=raw, value=raw * info.scale))
        return readings

    def read_voltage(self, channel: int = 1) -> float:
        """Удобный метод: напряжение в вольтах (каналы 1..2)."""
        reading = self.read_channel(channel)
        if reading.channel.kind != "voltage":
            raise ValueError(f"Канал {channel} не является каналом напряжения")
        return reading.value

    def read_current(self, channel: int = 3) -> float:
        """Удобный метод: ток в миллиамперах (каналы 3..4)."""
        reading = self.read_channel(channel)
        if reading.channel.kind != "current":
            raise ValueError(f"Канал {channel} не является каналом тока")
        return reading.value

    # ------------------------------------------------------------------ #
    # Конфигурация
    # ------------------------------------------------------------------ #

    def set_device_address(self, new_address: int) -> None:
        """Сменить Modbus-адрес платы (вступает в силу сразу)."""
        if not 1 <= new_address <= 247:
            raise ValueError("Адрес должен быть 1..247")
        self._client.write_register(REG_DEVICE_ADDRESS, new_address, slave=self.address)
        self.address = new_address
        log.info("Новый адрес платы: %d", new_address)

    def set_baudrate(self, baud: int) -> None:
        """Сменить скорость порта платы (после смены переподключитесь)."""
        if baud not in BAUD_CODES:
            raise ValueError(f"Скорость {baud} не поддерживается. Доступны: {sorted(BAUD_CODES)}")
        self._client.write_register(REG_BAUD_RATE, BAUD_CODES[baud], slave=self.address)
        log.info("Скорость платы изменена на %d бод", baud)

    # ------------------------------------------------------------------ #
    # Служебное
    # ------------------------------------------------------------------ #

    @staticmethod
    def scan(port: str, first: int = 1, last: int = 247, baudrate: int = 9600,
             timeout: float = 0.2) -> list[int]:
        """Поиск плат на шине: перебор адресов, опрос регистра CH1."""
        found: list[int] = []
        for addr in range(first, last + 1):
            probe = ModbusRtuClient(port=port, baudrate=baudrate, slave=addr, timeout=timeout, retries=0)
            try:
                probe.read_holding_registers(REG_CH1, 1)
                found.append(addr)
                log.info("Найдено устройство с адресом %d", addr)
            except Exception:
                pass
            finally:
                probe.close()
        return found

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> "A4AIA04":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()
