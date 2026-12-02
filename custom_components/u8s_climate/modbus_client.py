"""Modbus helpers with pymodbus 3.x compatibility."""

from __future__ import annotations

import logging

from pymodbus.client import AsyncModbusTcpClient

_LOGGER = logging.getLogger(__name__)


class ModbusError(Exception):
    """Raised when a Modbus operation fails."""


def create_client(host: str, port: int) -> AsyncModbusTcpClient:
    return AsyncModbusTcpClient(host=host, port=port, timeout=5)


async def async_read_registers(
    client: AsyncModbusTcpClient, address: int, count: int, slave: int
) -> list[int]:
    """Read holding registers across pymodbus 3.6/3.7/3.8+ signatures."""
    try:
        # pymodbus >= 3.8 uses device_id (keyword-only)
        result = await client.read_holding_registers(
            address=address, count=count, device_id=slave
        )
    except TypeError:
        # pymodbus 3.6/3.7
        result = await client.read_holding_registers(
            address=address, count=count, slave=slave
        )

    if result is None or result.isError():
        raise ModbusError(f"读取寄存器失败 addr={address} slave={slave}: {result}")
    return list(result.registers)


async def async_write_register(
    client: AsyncModbusTcpClient, address: int, value: int, slave: int
) -> None:
    """Write a single holding register across pymodbus versions."""
    try:
        result = await client.write_register(
            address=address, value=value, device_id=slave
        )
    except TypeError:
        result = await client.write_register(
            address=address, value=value, slave=slave
        )

    if result is None or result.isError():
        raise ModbusError(
            f"写入寄存器失败 addr={address} value={value} slave={slave}: {result}"
        )
