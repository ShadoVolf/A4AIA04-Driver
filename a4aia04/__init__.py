"""A4AIA04: драйвер платы АЦП (RS-485 / Modbus RTU) и 16-канального релейного модуля."""

from .modbus_rtu import ModbusRtuClient, ModbusError, ModbusTimeout, crc16
from .driver import A4AIA04, ChannelInfo, Reading, CHANNELS
from .relay16 import Relay16
from .modes import Mode, MODES

__all__ = [
    "A4AIA04",
    "Relay16",
    "ModbusRtuClient",
    "ModbusError",
    "ModbusTimeout",
    "crc16",
    "ChannelInfo",
    "Reading",
    "CHANNELS",
    "Mode",
    "MODES",
]

__version__ = "0.2.0"
