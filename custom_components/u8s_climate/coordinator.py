"""Data update coordinator for U8S 地冷温控器."""

from __future__ import annotations

import logging
from datetime import timedelta

from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import (
    DataUpdateCoordinator,
    UpdateFailed,
)
from pymodbus.client import AsyncModbusTcpClient

from .const import (
    DEFAULT_SCAN_INTERVAL,
    REG_DEW_TEMP,
    REG_ERROR,
    REG_IN_HUM,
    REG_IN_TEMP,
    REG_OUT_TEMP,
    REG_RELAY,
)
from .modbus_client import (
    ModbusError,
    async_read_registers,
    async_write_register,
    create_client,
)

_LOGGER = logging.getLogger(__name__)


class U8SCoordinator(DataUpdateCoordinator[dict[int, dict]]):
    """Poll all U8S devices over Modbus TCP."""

    def __init__(
        self,
        hass: HomeAssistant,
        host: str,
        port: int,
        slave_ids: list[int],
        scan_interval: int = DEFAULT_SCAN_INTERVAL,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name="u8s_climate",
            update_interval=timedelta(seconds=scan_interval),
        )
        self.host = host
        self.port = port
        self.slave_ids = slave_ids
        self.client: AsyncModbusTcpClient = create_client(host, port)

    async def _ensure_connected(self) -> None:
        if not self.client.connected:
            connected = await self.client.connect()
            if not connected:
                raise UpdateFailed(f"无法连接 Modbus TCP {self.host}:{self.port}")

    async def _async_update_data(self) -> dict[int, dict]:
        await self._ensure_connected()

        data: dict[int, dict] = {}
        for slave in self.slave_ids:
            try:
                # 寄存器 0..17（18 个）
                block1 = await async_read_registers(self.client, 0, 18, slave)
                # 寄存器 18..23（6 个：继电器 + 4 温度 + 故障）
                block2 = await async_read_registers(self.client, 18, 6, slave)
            except ModbusError as err:
                _LOGGER.warning("设备 slave=%s 读取失败: %s", slave, err)
                # 保留上一轮数据，避免实体闪断
                if self.data and slave in self.data:
                    data[slave] = self.data[slave]
                continue

            regs = block1 + block2
            data[slave] = {
                "power": regs[REG_POWER],
                "mode": regs[REG_MODE],
                "fan": regs[REG_FAN],
                "target_temp": regs[REG_TEMP],
                "relay": regs[REG_RELAY],
                "in_temp": regs[REG_IN_TEMP] / 10,
                "in_hum": regs[REG_IN_HUM] / 10,
                "out_temp": regs[REG_OUT_TEMP] / 10,
                "dew_temp": regs[REG_DEW_TEMP] / 10,
                "error": regs[REG_ERROR],
            }

        if not data:
            raise UpdateFailed("所有设备读取失败")

        return data

    async def async_write_register(self, slave: int, address: int, value: int) -> None:
        """Write a register then refresh state."""
        await self._ensure_connected()
        try:
            await async_write_register(self.client, address, int(value), slave)
        except ModbusError as err:
            _LOGGER.error("写入失败 slave=%s addr=%s: %s", slave, address, err)
            raise
        await self.async_request_refresh()

    async def async_close(self) -> None:
        if self.client.connected:
            self.client.close()
