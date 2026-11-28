"""Минимальный Modbus RTU клиент поверх pyserial.

Реализованы функции, достаточные для платы A4AIA04 и типовых
RS-485 релейных модулей:

* FC 0x01 - чтение битов (coils);
* FC 0x03 - чтение holding-регистров;
* FC 0x05 - запись одного бита;
* FC 0x06 - запись одного регистра;
* FC 0x0F - запись нескольких битов;
* FC 0x10 - запись нескольких регистров.

Все методы принимают опциональный параметр slave: один клиент
(и один COM-порт) может обслуживать несколько устройств на шине.

Единственная внешняя зависимость - pyserial.
"""

from __future__ import annotations

import logging
import struct
import time

import serial

log = logging.getLogger("a4aia04.modbus")

_F_EXCEPTION = 0x80


def crc16(data: bytes) -> bytes:
    """CRC-16/MODBUS, в проводном порядке: младший байт первый."""
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            if crc & 0x0001:
                crc = (crc >> 1) ^ 0xA001
            else:
                crc >>= 1
    return struct.pack("<H", crc)


class ModbusError(Exception):
    """Устройство ответило кадром-исключением."""

    TEXT = {
        0x01: "ILLEGAL FUNCTION",
        0x02: "ILLEGAL DATA ADDRESS",
        0x03: "ILLEGAL DATA VALUE",
        0x04: "SLAVE DEVICE FAILURE",
        0x05: "ACKNOWLEDGE",
        0x06: "SLAVE DEVICE BUSY",
        0x08: "MEMORY PARITY ERROR",
        0x0A: "GATEWAY PATH UNAVAILABLE",
        0x0B: "GATEWAY TARGET FAILED TO RESPOND",
    }

    def __init__(self, function: int, code: int) -> None:
        self.function = function
        self.code = code
        text = self.TEXT.get(code, "UNKNOWN")
        super().__init__(
            f"Modbus exception 0x{code:02X} ({text}) в ответе на функцию 0x{function:02X}"
        )


class ModbusTimeout(Exception):
    """Устройство не ответило за отведённое время."""


class ModbusRtuClient:
    """Синхронный Modbus RTU мастер для одного COM-порта."""

    def __init__(
        self,
        port: str,
        *,
        baudrate: int = 9600,
        slave: int = 1,
        timeout: float = 0.5,
        retries: int = 1,
    ) -> None:
        if not 1 <= slave <= 247:
            raise ValueError("Modbus адрес должен быть в диапазоне 1..247")
        self.slave = slave
        self.retries = retries
        self._serial = serial.Serial(
            port=port,
            baudrate=baudrate,
            bytesize=serial.EIGHTBITS,
            parity=serial.PARITY_NONE,
            stopbits=serial.STOPBITS_ONE,
            timeout=timeout,
            write_timeout=timeout,
        )
        # Тиша 3.5 символа между кадрами (для скоростей выше 19200 - 1.75 мс).
        char_time = 11.0 / baudrate
        self.t3_5 = max(3.5 * char_time, 0.00175)

    # ------------------------------------------------------------------ #
    # Низкоуровневый обмен
    # ------------------------------------------------------------------ #

    def _flush_input(self) -> None:
        self._serial.reset_input_buffer()

    def _read_until(self, count: int, deadline: float) -> bytearray:
        buf = bytearray()
        while len(buf) < count:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            self._serial.timeout = min(remaining, 0.1)
            chunk = self._serial.read(count - len(buf))
            if chunk:
                buf.extend(chunk)
        return buf

    def _check_crc(self, frame: bytes) -> None:
        if len(frame) < 4:
            raise ModbusTimeout(f"Слишком короткий кадр: {frame.hex(' ')}")
        expected = crc16(frame[:-2])
        if frame[-2:] != expected:
            raise ModbusTimeout(
                f"Неверная CRC: ожидалось {expected.hex()}, получено {frame[-2:].hex()}"
            )

    def _transact(self, function: int, payload: bytes, expected_len: int | None,
                  slave: int) -> bytes:
        frame = bytes([slave, function]) + payload
        frame += crc16(frame)

        last_error: Exception | None = None
        for attempt in range(self.retries + 1):
            try:
                return self._transact_once(function, frame, expected_len, slave)
            except ModbusTimeout as exc:
                last_error = exc
                log.warning("Попытка %d: %s", attempt + 1, exc)
        raise last_error  # type: ignore[misc]

    def _transact_once(self, function: int, request: bytes, expected_len: int | None,
                       slave: int) -> bytes:
        self._flush_input()
        self._serial.write(request)
        self._serial.flush()
        time.sleep(self.t3_5)

        deadline = time.monotonic() + float(self._serial.timeout)
        head = self._read_until(2, deadline)
        if len(head) < 2:
            raise ModbusTimeout("Нет ответа от устройства (таймаут)")
        if head[0] != slave:
            raise ModbusTimeout(f"Чужой адрес в ответе: {head[0]}, ожидался {slave}")

        resp_func = head[1]
        if resp_func & _F_EXCEPTION:
            rest = self._read_until(3, deadline)
            frame = bytes(head + rest)
            self._check_crc(frame)
            raise ModbusError(function, frame[2])

        if expected_len is None:
            rest = self._read_until(256, deadline)
            frame = bytes(head + rest)
        else:
            rest = self._read_until(expected_len - 2, deadline)
            frame = bytes(head + rest)

        self._check_crc(frame)
        if frame[1] != function:
            raise ModbusTimeout(f"Неожиданный код функции в ответе: 0x{frame[1]:02X}")
        return frame

    # ------------------------------------------------------------------ #
    # Публичный API
    # ------------------------------------------------------------------ #

    def read_holding_registers(self, start: int, count: int,
                               slave: int | None = None) -> list[int]:
        """FC03: чтение holding-регистров."""
        if not 1 <= count <= 125:
            raise ValueError("count должен быть 1..125")
        addr = slave or self.slave
        resp = self._transact(0x03, struct.pack(">HH", start, count), 5 + 2 * count, addr)
        byte_count = resp[2]
        return list(struct.unpack(f">{byte_count // 2}H", resp[3 : 3 + byte_count]))

    def read_input_registers(self, start: int, count: int,
                             slave: int | None = None) -> list[int]:
        """FC04: чтение input-регистров."""
        if not 1 <= count <= 125:
            raise ValueError("count должен быть 1..125")
        addr = slave or self.slave
        resp = self._transact(0x04, struct.pack(">HH", start, count), 5 + 2 * count, addr)
        byte_count = resp[2]
        return list(struct.unpack(f">{byte_count // 2}H", resp[3 : 3 + byte_count]))

    def write_register(self, reg: int, value: int,
                       slave: int | None = None) -> int:
        """FC06: запись одного регистра. Возвращает записанное значение."""
        addr = slave or self.slave
        resp = self._transact(0x06, struct.pack(">HH", reg, value), 8, addr)
        return struct.unpack(">H", resp[4:6])[0]

    def write_registers(self, start: int, values: list[int],
                        slave: int | None = None) -> int:
        """FC10 (0x10): запись нескольких регистров. Возвращает число записанных."""
        count = len(values)
        if not 1 <= count <= 123:
            raise ValueError("Количество регистров должно быть 1..123")
        addr = slave or self.slave
        payload = struct.pack(">HHB", start, count, 2 * count)
        payload += struct.pack(f">{count}H", *values)
        resp = self._transact(0x10, payload, 8, addr)
        return struct.unpack(">H", resp[4:6])[0]

    def read_coils(self, start: int, count: int,
                   slave: int | None = None) -> list[bool]:
        """FC01: чтение битов (coils)."""
        byte_count = (count + 7) // 8
        addr = slave or self.slave
        resp = self._transact(0x01, struct.pack(">HH", start, count), 5 + byte_count, addr)
        data = resp[3 : 3 + resp[2]]
        bits: list[bool] = []
        for byte in data:
            for bit in range(8):
                if len(bits) >= count:
                    break
                bits.append(bool((byte >> bit) & 1))
        return bits

    def write_coil(self, coil: int, value: bool,
                   slave: int | None = None) -> None:
        """FC05: запись одного бита."""
        addr = slave or self.slave
        payload = struct.pack(">HH", coil, 0xFF00 if value else 0x0000)
        self._transact(0x05, payload, 8, addr)

    def write_coils(self, start: int, values: list[bool],
                    slave: int | None = None) -> int:
        """FC0F (0x0F): запись нескольких битов. Возвращает число записанных."""
        count = len(values)
        byte_count = (count + 7) // 8
        addr = slave or self.slave
        data = bytearray(byte_count)
        for i, val in enumerate(values):
            if val:
                data[i // 8] |= 1 << (i % 8)
        payload = struct.pack(">HHB", start, count, byte_count) + bytes(data)
        resp = self._transact(0x0F, payload, 8, addr)
        return struct.unpack(">H", resp[4:6])[0]

    # ------------------------------------------------------------------ #

    def close(self) -> None:
        self._serial.close()

    def __enter__(self) -> "ModbusRtuClient":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()
