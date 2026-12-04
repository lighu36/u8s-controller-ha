"""U8 控制器 Modbus TCP 通讯协调器。

一台 Modbus TCP 网关（串口服务器）下可以挂多台 485 控制器，通过从站地址区分。
因此本模块把「连接」与「设备」拆开：

- U8ModbusClient  : 一条 TCP 连接，可被同一网关下的多台设备共用；
- U8ConnectionPool: 按 (host, port) 复用连接并做引用计数；
- U8Coordinator   : 每台控制器一个，持有共享连接 + 自己的从站地址。

读取数据通过 DataUpdateCoordinator 定时轮询，写入在 executor 中同步执行，
避免阻塞 Home Assistant 事件循环。
"""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import logging
import threading
from datetime import timedelta
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import READ_END_REG, READ_START_REG

_LOGGER = logging.getLogger(__name__)


class U8ModbusClient:
    """一条 Modbus TCP 连接，可被多台从站设备共用。

    pymodbus 各版本之间从站参数名变过多次，这里做运行时探测以保持兼容：

    ============  ==================  ==========================
    版本           从站参数            说明
    ============  ==================  ==========================
    2.x            unit               旧接口
    3.6 ~ 3.15     slave              3.8 起 count 变为 keyword-only
    3.16+          device_id          slave 参数已移除
    ============  ==================  ==========================

    由于 3.8 起 ``count`` 为 keyword-only，本模块所有调用一律使用关键字传参。

    一条连接会被同一网关下的多个 coordinator 并发使用（各自在 executor 线程中），
    而 pymodbus 的同步客户端不是线程安全的，因此所有读写都用一把锁串行化。
    """

    def __init__(self, host: str, port: int, timeout: float = 3, retries: int = 1) -> None:
        self._host = host
        self._port = port
        self._timeout = timeout
        self._retries = retries
        self._client: Any = None
        self._slave_param = "slave"
        self._lock = threading.Lock()
        self._init_client()

    def _init_client(self) -> None:
        """创建 pymodbus 客户端（兼容不同版本的导入路径）。"""
        try:
            from pymodbus.client import ModbusTcpClient  # pymodbus >= 3.0
        except ImportError:  # pragma: no cover - 旧版本兜底
            from pymodbus.client.sync import ModbusTcpClient  # pymodbus 2.x

        # 内部重试压低到 1：网关响应错位时快速失败，由外层 close + 重连接管，
        # 避免 3 次重试 × 超时 累计十几秒才返回
        self._client = ModbusTcpClient(
            self._host,
            port=self._port,
            timeout=self._timeout,
            retries=self._retries,
        )
        self._slave_param = self._detect_slave_param()

    def _detect_slave_param(self) -> str:
        """探测当前 pymodbus 版本使用的从站地址参数名。"""
        for name in ("device_id", "slave", "unit"):
            try:
                params = inspect.signature(
                    self._client.read_holding_registers
                ).parameters
            except (TypeError, ValueError):  # pragma: no cover - 动态签名
                break
            if name in params:
                return name
        return "slave"

    def _slave_kwargs(self, slave: int) -> dict[str, int]:
        """按探测结果生成从站地址关键字参数。"""
        return {self._slave_param: slave}

    def _connect(self) -> None:
        """建立连接；已连接则直接返回。调用方需持有 self._lock。"""
        if self._client is None:
            self._init_client()
        try:
            connected = self._client.connect()
        except Exception as exc:  # noqa: BLE001 - pymodbus 抛自家异常
            self.close()
            raise ConnectionError(
                f"无法连接 {self._host}:{self._port}: {exc}"
            ) from exc
        if not connected:
            self.close()
            raise ConnectionError(f"无法连接 {self._host}:{self._port}")

    def _drain_socket(self) -> None:
        """丢弃 socket 接收缓冲里残留的旧响应。

        塔石这类串口服务器在请求超时后会延迟吐回响应，导致后续请求的
        transaction_id 对不上（"request ask for transaction_id=1 but got id=3"）。
        发请求前把缓冲清空可以避免这种错位。
        """
        client = self._client
        if client is None:
            return
        sock = getattr(client, "socket", None)
        if sock is None:
            return
        # 这里的任何失败都不能影响主流程：不同 pymodbus 版本的 socket
        # 对象可能是原始 socket、封装对象或 None，能力并不一致。
        try:
            sock.setblocking(False)
            for _ in range(64):  # 上限防止网关持续灌数据时死循环
                chunk = sock.recv(4096)
                if not chunk:
                    break
        except Exception:  # noqa: BLE001 - 清理失败一律忽略
            pass
        finally:
            with contextlib.suppress(Exception):
                sock.settimeout(self._timeout)

    @staticmethod
    def _is_error(result: Any) -> bool:
        """判断响应是否为 Modbus 异常响应。"""
        if result is None:
            return True
        checker = getattr(result, "isError", None)
        if callable(checker):
            return bool(checker())
        return False

    def read_holding(self, address: int, count: int, slave: int) -> list[int]:
        """读取指定从站的保持寄存器。

        485 总线偶发丢包时 pymodbus 会关闭连接，这里重建连接再试一次，
        避免单次干扰导致整个实体短暂不可用。
        """
        with self._lock:
            last_error: Exception | None = None
            for attempt in range(2):
                try:
                    self._connect()
                    self._drain_socket()
                    result = self._client.read_holding_registers(
                        address, count=count, **self._slave_kwargs(slave)
                    )
                    if not self._is_error(result):
                        return list(result.registers)
                    last_error = ConnectionError(str(result))
                except Exception as exc:  # noqa: BLE001 - pymodbus 抛自家异常
                    last_error = exc
                # 连接可能已被 pymodbus 关闭，强制丢弃后重连
                self.close()
                if attempt == 0:
                    continue
            raise ConnectionError(
                f"读取 {self._host} 从站 {slave} 寄存器 {address} 失败: {last_error}"
            )

    def write_register(self, address: int, value: int, slave: int) -> None:
        """写指定从站的单个保持寄存器（功能码 06）。"""
        with self._lock:
            last_error: Exception | None = None
            for attempt in range(2):
                try:
                    self._connect()
                    self._drain_socket()
                    result = self._client.write_register(
                        address, value & 0xFFFF, **self._slave_kwargs(slave)
                    )
                    if not self._is_error(result):
                        return
                    last_error = ConnectionError(str(result))
                except Exception as exc:  # noqa: BLE001
                    last_error = exc
                self.close()
                if attempt == 0:
                    continue
            raise ConnectionError(
                f"写入 {self._host} 从站 {slave} 寄存器 {address}={value} 失败: {last_error}"
            )

    def close(self) -> None:
        """关闭连接。"""
        if self._client is not None:
            with contextlib.suppress(Exception):
                self._client.close()
            self._client = None


class U8ConnectionPool:
    """按 (host, port) 复用 Modbus TCP 连接，并做引用计数。

    同一网关下挂多台控制器时只会建立一条 TCP 连接，避免部分串口服务器
    并发连接数不足（常见仅 1~2 条）导致设备连不上。
    """

    def __init__(self) -> None:
        self._clients: dict[tuple[str, int], tuple[U8ModbusClient, int]] = {}

    async def async_get(
        self, hass: HomeAssistant, host: str, port: int
    ) -> U8ModbusClient:
        """获取（或创建）一条连接，引用计数 +1。"""
        key = (host, port)
        existing = self._clients.get(key)
        if existing is not None:
            client, refs = existing
            self._clients[key] = (client, refs + 1)
            return client

        client = await hass.async_add_executor_job(U8ModbusClient, host, port)
        self._clients[key] = (client, 1)
        _LOGGER.debug("建立新的 Modbus 连接 %s:%s", host, port)
        return client

    async def async_release(self, hass: HomeAssistant, host: str, port: int) -> None:
        """释放连接，引用计数归零时真正关闭。"""
        key = (host, port)
        entry = self._clients.get(key)
        if entry is None:
            return
        client, refs = entry
        if refs <= 1:
            self._clients.pop(key, None)
            await hass.async_add_executor_job(client.close)
            _LOGGER.debug("关闭 Modbus 连接 %s:%s", host, port)
        else:
            self._clients[key] = (client, refs - 1)

    async def async_close_all(self, hass: HomeAssistant) -> None:
        """关闭全部连接（HA 停止时调用）。"""
        clients = [client for client, _ in self._clients.values()]
        self._clients.clear()
        for client in clients:
            await hass.async_add_executor_job(client.close)


class U8Coordinator(DataUpdateCoordinator[dict[int, int]]):
    """按设备维护的轮询协调器。数据以"协议寄存器号"为键。"""

    def __init__(
        self,
        hass: HomeAssistant,
        client: U8ModbusClient,
        name: str,
        slave: int,
        scan_interval: int,
        register_offset: int,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=name,
            update_interval=timedelta(seconds=scan_interval),
        )
        self.client = client
        self.slave = slave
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
                self.client.read_holding, start_addr, count, self.slave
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

    async def async_write(self, reg: int, value: int, refresh: bool = True) -> None:
        """写单个寄存器。

        reg 为协议寄存器号，value 为原始 16 位整数（缩放前的协议值）。
        refresh=False 时不立即刷新，便于一次操作写入多个寄存器后再统一刷新。
        """
        address = self._to_address(reg)
        async with self._write_lock:
            try:
                await self.hass.async_add_executor_job(
                    self.client.write_register, address, value, self.slave
                )
            except Exception as exc:  # noqa: BLE001
                raise HomeAssistantError(
                    f"写入 {self.device_name} 寄存器 {reg} 失败: {exc}"
                ) from exc
        if refresh:
            await self.async_request_refresh()

    async def async_write_many(self, values: dict[int, int]) -> None:
        """依次写入多个寄存器，结束后只刷新一次。

        values: {寄存器号: 原始值}
        """
        for reg, value in values.items():
            await self.async_write(reg, value, refresh=False)
        await self.async_request_refresh()

