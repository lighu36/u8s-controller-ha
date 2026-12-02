"""U8 控制器 Modbus TCP 通讯协调器。

每台设备对应一个 U8Coordinator 实例，独立维护一条 Modbus TCP 连接。
读取数据通过 DataUpdateCoordinator 定时轮询，写入在 executor 中同步执行，
避免阻塞 Home Assistant 事件循环。
"""

from __future__ import annotations

import asyncio
import logging
from datetime import timedelta
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import (
    DEFAULT_PORT,
    DEFAULT_SLAVE,
    READ_END_REG,
    READ_START_REG,
)

_LOGGER = logging.getLogger(__name__)


class U8ModbusClient:
    """对 pymodbus ModbusTcpClient 的轻量封装，兼容 2.x/3.x 关键字差异。"""

    def __init__(self, host: str, port: int, slave: int, timeout: int = 5) -> None:
        self._host = host
        self._port = port
        self._slave = slave
        self._timeout = timeout
        self._client = None
        self._init_client()

    def _init_client(self) -> None:
        """创建 pymodbus 客户端（兼容不同版本的导入路径）。"""
        try:
            from pymodbus.client import ModbusTcpClient  # pymodbus >= 3.0
        except ImportError:  # pragma: no cover - 旧版本兜底
            from pymodbus.client.sync import ModbusTcpClient  # pymodbus 2.x

        self._client = ModbusTcpClient(
            self._host, port=self._port, timeout=self._timeout
        )
        # 关闭自动重连导致的日志噪声，改为手动管理连接
        if hasattr(self._client, "connect"):
            pass

    def _slave_kwargs(self) -> dict:
        """生成从站地址关键字（3.x 用 slave，2.x 用 unit）。"""
        return {"slave": self._slave}

    def _connect(self) -> None:
        """建立连接；已连接则跳过。"""
        if self._client is None:
            self._init_client()
        if not self._client.connect():
            raise ConnectionError(
                f"无法连接 {self._host}:{self._port} (slave={self._slave})"
            )

    def read_holding(self, address: int, count: int) -> list[int]:
        """读取保持寄存器，返回寄存器值列表。"""
        self._connect()
        kwargs = self._slave_kwargs()
        try:
            result = self._client.read_holding_registers(address, count, **kwargs)
        except TypeError:  # pymodbus 2.x 使用 unit
            result = self._client.read_holding_registers(address, count, unit=self._slave)
        if result is None or getattr(result, "isError", lambda: True)():
            raise ConnectionError(f"读取寄存器 {address} 失败: {result}")
        return list(result.registers)

    def write_register(self, address: int, value: int) -> None:
        """写单个保持寄存器（功能码 06）。"""
        self._connect()
        kwargs = self._slave_kwargs()
        try:
            result = self._client.write_register(address, value & 0xFFFF, **kwargs)
        except TypeError:  # pymodbus 2.x 使用 unit
            result = self._client.write_register(
                address, value & 0xFFFF, unit=self._slave
            )
        if result is None or getattr(result, "isError", lambda: True)():
            raise ConnectionError(f"写寄存器 {address}={value} 失败: {result}")

    def close(self) -> None:
        """关闭连接。"""
        if self._client is not None:
            try:
                self._client.close()
            except Exception:  # noqa: BLE001
                pass
            self._client = None


class U8Coordinator(DataUpdateCoordinator[dict[int, int]]):
    """按设备维护的轮询协调器。数据以"协议寄存器号"为键。"""

    def __init__(
        self,
        hass: HomeAssistant,
        client: U8ModbusClient,
        name: str,
        scan_interval: int,
        register_offset: int,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=f"U8 {name}",
            update_interval=timedelta(seconds=scan_interval),
        )
        self.client = client
        self.register_offset = register_offset
        self.device_name = name
        self._write_lock = asyncio.Lock()

    def _to_address(self, reg: int) -> int:
        """协议寄存器号 -> Modbus 地址。"""
        return reg + self.register_offset

    async def _async_update_data(self) -> dict[int, int]:
        """轮询读取寄存器 1~24，返回 {寄存器号: 值}。"""
        start_addr = self._to_address(READ_START_REG)
        count = READ_END_REG - READ_START_REG + 1
        try:
            values = await self.hass.async_add_executor_job(
                self.client.read_holding, start_addr, count
            )
        except Exception as exc:  # noqa: BLE001
            raise UpdateFailed(f"读取 {self.device_name} 失败: {exc}") from exc

        if len(values) < count:
            raise UpdateFailed(
                f"读取 {self.device_name} 数据不完整: 期望 {count} 个寄存器，实得 {len(values)}"
            )

        data: dict[int, int] = {}
        for i, value in enumerate(values):
            reg = READ_START_REG + i
            data[reg] = int(value)
        return data

    async def async_write(self, reg: int, value: int) -> None:
        """写单个寄存器并刷新数据。

        reg 为协议寄存器号，value 为原始 16 位整数（缩放前的协议值）。
        """
        address = self._to_address(reg)
        async with self._write_lock:
            try:
                await self.hass.async_add_executor_job(
                    self.client.write_register, address, value
                )
            except Exception as exc:  # noqa: BLE001
                raise HomeAssistantErrorWrite(
                    f"写入 {self.device_name} 寄存器 {reg} 失败: {exc}"
                ) from exc
        # 写入成功后立即刷新状态
        await self.async_request_refresh()

    async def async_close(self) -> None:
        """关闭连接。"""
        await self.hass.async_add_executor_job(self.client.close)


class HomeAssistantErrorWrite(Exception):
    """写入失败异常，供实体层捕获并提示用户。"""
