"""U8 控制器配置流：自动识别 485 从站地址与寄存器映射。

为什么改成两段式
----------------
一台 Modbus TCP 网关（串口服务器）下可以挂多台 485 控制器，靠从站地址区分。
以前添加设备要用户自己填「从站地址 1-247」和「寄存器映射 -1/0」，填错就是
cannot_connect，而且不知道错在哪一项。

现在：

1. 第一步只填 IP 和端口；
2. 集成自己去总线上扫一遍，把真正有应答的从站地址列出来（同时自动判定
   寄存器是 0-based 还是 1-based 映射）；
3. 第二步让用户从扫描结果里挑一台，已有条目的地址会被自动排除，
   所以挂 8 台设备就是重复添加 8 次、每次点一下。

高级选项（轮询间隔）仍然可以在第二步调整，但都有默认值，不填也能过。
"""

from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.helpers import config_validation as cv

from .const import (
    CONF_NAME,
    CONF_REGISTER_OFFSET,
    CONF_SCAN_INTERVAL,
    CONF_SLAVE,
    DEFAULT_NAME,
    DEFAULT_PORT,
    DEFAULT_REGISTER_OFFSET,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    READ_START_REG,
    SLAVE_SCAN_END,
    SLAVE_SCAN_START,
    SLAVE_SCAN_TIMEOUT,
)
from .coordinator import OFFSET_CANDIDATES, U8ModbusClient, detect_register_offset

_LOGGER = logging.getLogger(__name__)

# 扫描候选的寄存器映射（与 coordinator 保持一致）
_OFFSET_CANDIDATES = OFFSET_CANDIDATES


def _build_conn_schema(defaults: dict[str, Any]) -> vol.Schema:
    """第一步：只问连接信息。"""
    return vol.Schema(
        {
            vol.Required(CONF_HOST, default=defaults.get(CONF_HOST, "")): cv.string,
            vol.Optional(
                CONF_PORT, default=defaults.get(CONF_PORT, DEFAULT_PORT)
            ): cv.port,
        }
    )


def _build_pick_schema(
    slaves: list[int], defaults: dict[str, Any]
) -> vol.Schema:
    """第二步：从扫描到的从站地址里挑一台，并允许改名/调轮询间隔。"""
    return vol.Schema(
        {
            vol.Required(
                CONF_SLAVE,
                default=defaults.get(CONF_SLAVE, slaves[0] if slaves else 1),
            ): vol.All(vol.Coerce(int), vol.In(slaves)),
            vol.Optional(
                CONF_NAME, default=defaults.get(CONF_NAME, DEFAULT_NAME)
            ): cv.string,
            vol.Optional(
                CONF_SCAN_INTERVAL,
                default=defaults.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
            ): vol.All(vol.Coerce(int), vol.Range(min=5, max=3600)),
        }
    )


class U8ConfigFlow(ConfigFlow, domain=DOMAIN):
    """U8 控制器配置流。"""

    VERSION = 1

    def __init__(self) -> None:
        self._host: str = ""
        self._port: int = DEFAULT_PORT
        self._found: list[int] = []
        self._register_offset: int = DEFAULT_REGISTER_OFFSET

    # ------------------------------------------------------------------
    # 第一步：连接信息
    # ------------------------------------------------------------------
    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            self._host = user_input[CONF_HOST]
            self._port = user_input.get(CONF_PORT, DEFAULT_PORT)

            found, offset, gateway_ok = await self.hass.async_add_executor_job(
                self._scan_bus, self._host, self._port
            )

            if not gateway_ok:
                # 网关连不上 ≠ 总线上没设备，提示必须分开，否则用户会去查 485
                errors["base"] = "cannot_connect"
            elif not found:
                errors["base"] = "no_device_found"
            else:
                # 排除已经添加过的 (host, slave)
                configured = await self._configured_slaves()
                pending = [s for s in found if s not in configured]
                if not pending:
                    errors["base"] = "all_configured"
                else:
                    self._found = pending
                    self._register_offset = offset
                    _LOGGER.info(
                        "扫描 %s:%s 完成，寄存器映射 offset=%s，可用从站 %s",
                        self._host,
                        self._port,
                        offset,
                        pending,
                    )
                    return await self.async_step_pick()

        return self.async_show_form(
            step_id="user",
            data_schema=_build_conn_schema(user_input or {}),
            errors=errors,
        )

    # ------------------------------------------------------------------
    # 第二步：选择从站地址
    # ------------------------------------------------------------------
    async def async_step_pick(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            slave = user_input[CONF_SLAVE]
            unique_id = f"{self._host}:{slave}"

            await self.async_set_unique_id(unique_id)
            self._abort_if_unique_id_configured()

            data = {
                CONF_HOST: self._host,
                CONF_PORT: self._port,
                CONF_SLAVE: slave,
                CONF_NAME: user_input.get(CONF_NAME) or f"U8 {self._host} #{slave}",
                CONF_SCAN_INTERVAL: user_input.get(
                    CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL
                ),
                CONF_REGISTER_OFFSET: self._register_offset,
            }
            title = data[CONF_NAME]
            return self.async_create_entry(title=title, data=data)

        return self.async_show_form(
            step_id="pick",
            data_schema=_build_pick_schema(self._found, {}),
            errors=errors,
            description_placeholders={
                "host": self._host,
                "slaves": ", ".join(str(s) for s in self._found),
            },
        )

    # ------------------------------------------------------------------
    # 重新配置：仍然允许手工改任何一项
    # ------------------------------------------------------------------
    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}

        if user_input is not None:
            host = user_input[CONF_HOST]
            slave = user_input.get(CONF_SLAVE, entry.data[CONF_SLAVE])
            register_offset = user_input.get(
                CONF_REGISTER_OFFSET,
                entry.data.get(CONF_REGISTER_OFFSET, DEFAULT_REGISTER_OFFSET),
            )
            port = user_input.get(CONF_PORT, DEFAULT_PORT)

            ok = await self.hass.async_add_executor_job(
                self._try_connect, host, port, register_offset, slave
            )
            if not ok:
                errors["base"] = "cannot_connect"
            else:
                new_uid = f"{host}:{slave}"
                # 注意：这里不能用 _abort_if_unique_id_configured()。
                # 重新配置时如果不改 485 地址，unique_id 就是当前条目自己的，
                # 那个方法会把「自己」当成冲突而直接 abort，表现为
                # 「什么都没改，点提交却说该设备已添加」。
                existing = await self.async_set_unique_id(
                    new_uid, raise_on_progress=False
                )
                other = getattr(existing, "entry_id", None)
                if other is not None and other != entry.entry_id:
                    return self.async_abort(reason="already_configured")

                # 用 data= 整体替换而不是 data_updates=（后者要 2024.11 才有），
                # 保证 hacs.json 声明的 2024.4 起都能用。
                merged_data = {**dict(entry.data), **user_input}
                return self.async_update_reload_and_abort(
                    entry,
                    unique_id=new_uid,
                    data=merged_data,
                    title=user_input.get(CONF_NAME) or f"U8 {host} #{slave}",
                )

        merged = {**dict(entry.data), **(user_input or {})}
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_HOST, default=merged.get(CONF_HOST, "")): cv.string,
                    vol.Optional(
                        CONF_PORT, default=merged.get(CONF_PORT, DEFAULT_PORT)
                    ): cv.port,
                    vol.Optional(
                        CONF_SLAVE, default=merged.get(CONF_SLAVE, 1)
                    ): vol.All(vol.Coerce(int), vol.Range(min=1, max=247)),
                    vol.Optional(
                        CONF_NAME, default=merged.get(CONF_NAME, DEFAULT_NAME)
                    ): cv.string,
                    vol.Optional(
                        CONF_SCAN_INTERVAL,
                        default=merged.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
                    ): vol.All(vol.Coerce(int), vol.Range(min=5, max=3600)),
                    vol.Optional(
                        CONF_REGISTER_OFFSET,
                        default=merged.get(
                            CONF_REGISTER_OFFSET, DEFAULT_REGISTER_OFFSET
                        ),
                    ): vol.In(
                        {
                            0: "寄存器1 → 地址1 (1:1 映射，U8 面板实测)",
                            -1: "寄存器1 → 地址0 (部分网关)",
                        }
                    ),
                }
            ),
            errors=errors,
        )

    # ------------------------------------------------------------------
    # YAML 导入：保持原样，不做扫描
    # ------------------------------------------------------------------
    async def async_step_import(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        user_input = dict(user_input or {})
        host = user_input[CONF_HOST]
        slave = user_input.get(CONF_SLAVE, 1)
        await self.async_set_unique_id(f"{host}:{slave}")
        self._abort_if_unique_id_configured()
        title = user_input.get(CONF_NAME) or f"U8 {host} #{slave}"
        return self.async_create_entry(title=title, data=user_input)

    # ------------------------------------------------------------------
    # 辅助
    # ------------------------------------------------------------------
    async def _configured_slaves(self) -> set[int]:
        """当前集成里已经配置过的从站地址（仅同一 host 下的条目）。"""
        out: set[int] = set()
        for entry in self._async_current_entries():
            data = entry.data
            if data.get(CONF_HOST) != self._host:
                continue
            if data.get(CONF_PORT, DEFAULT_PORT) != self._port:
                continue
            slave = data.get(CONF_SLAVE)
            if isinstance(slave, int):
                out.add(slave)
        return out

    @staticmethod
    def _scan_bus(host: str, port: int) -> tuple[list[int], int, bool]:
        """扫描总线上有应答的从站地址，并判定寄存器映射。

        返回 (从站地址列表, 寄存器映射, 网关是否可连)。

        第三个返回值很重要：网关根本连不上（IP 写错、网线没插、端口不对）
        和「网关通了但总线上没有设备」是两种完全不同的故障，给用户的提示
        也必须不同，否则用户会一直去查 485 接线。

        映射判定：先扫出有应答的从站（只探测 REG1 是否存在），再对第一台
        有应答的设备按数据合理性打分选出正确的偏移（见 score_registers）。
        不能只凭「有应答」定映射 —— 塔石网关的地址 0 上有个哑寄存器也会应答，
        会把映射误判成 -1，导致整块数据错位一格。
        整个扫描复用同一条 TCP 连接（见 U8ModbusClient.probe_slave），
        避免串口服务器被短时间内的连接抖动打挂。
        """
        client = U8ModbusClient(host, port, timeout=1, retries=1)
        try:
            if not client.check_gateway():
                return [], DEFAULT_REGISTER_OFFSET, False

            found: list[int] = []
            # 探测地址同时试两套映射下 REG1 的位置（0 和 1），只要任一位置有应答
            # 就说明该从站存在；真正的映射由后面的数据打分决定。
            probe_addrs = [READ_START_REG + offset for offset in _OFFSET_CANDIDATES]
            for slave in range(SLAVE_SCAN_START, SLAVE_SCAN_END + 1):
                hit = any(
                    client.probe_slave(addr, slave, SLAVE_SCAN_TIMEOUT)
                    for addr in probe_addrs
                )
                if hit:
                    found.append(slave)
                elif getattr(client, "_probe_unreachable", False):
                    # 扫描途中网关掉线：立刻结束，别让用户等 16 次超时
                    _LOGGER.warning("扫描 %s:%s 时网关连接中断", host, port)
                    return [], DEFAULT_REGISTER_OFFSET, False

            if not found:
                return [], DEFAULT_REGISTER_OFFSET, True

            offset = detect_register_offset(client, found[0], _OFFSET_CANDIDATES)
            _LOGGER.info(
                "扫描 %s:%s 完成：从站 %s，寄存器映射 offset=%s",
                host,
                port,
                found,
                offset,
            )
            return found, offset, True
        finally:
            client.close()

    @staticmethod
    def _try_connect(
        host: str, port: int, register_offset: int, slave: int
    ) -> bool:
        """同步探测单个设备是否可读（reconfigure 用）。"""
        client = U8ModbusClient(host, port, timeout=1, retries=1)
        try:
            values = client.read_holding(READ_START_REG + register_offset, 1, slave)
            return bool(values)
        except Exception:  # noqa: BLE001
            return False
        finally:
            client.close()
