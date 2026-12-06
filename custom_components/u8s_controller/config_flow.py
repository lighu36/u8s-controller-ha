"""U8 控制器配置流：自动识别 485 从站地址与寄存器映射。

为什么改成两段式
----------------
一台 Modbus TCP 网关（串口服务器）下可以挂多台 485 控制器，靠从站地址区分。
以前添加设备要用户自己填「从站地址 1-247」和「寄存器映射 -1/0」，填错就是
cannot_connect，而且不知道错在哪一项。

现在：

1. 第一步只填 IP 和端口；
2. 集成自己去总线上扫一遍，把真正有应答的从站地址**全部**列出来
   （同时自动判定寄存器是 0-based 还是 1-based 映射）；
3. 第二步**多选**：一次勾选所有要添加的设备，一次提交全部建好，
   不用再重复走 6 遍添加流程。

为什么扫描必须复用已有连接
--------------------------
塔石 LAN-460 这类串口服务器默认是「TCP Server 单路模式」，
同一时刻只允许一条 TCP 连接。若网关上已经添加过设备（HA 常驻一条连接），
配置流再新建连接去扫描会被网关直接拒绝，用户看到的是
「网关明明好好的，但添加集成说连不上」。所以扫描优先复用连接池里的那条。

高级选项（轮询间隔）仍然可以在第二步调整，但都有默认值，不填也能过。
"""

from __future__ import annotations

import contextlib
import logging
import time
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
    """第二步：多选扫描到的从站地址，一次全部添加。

    CONF_SLAVE 这里存放的是**地址列表**（cv.multi_select），
    提交后由 async_step_pick 逐台建条目。
    """
    return vol.Schema(
        {
            vol.Required(
                CONF_SLAVE,
                default=defaults.get(CONF_SLAVE, slaves),
            ): cv.multi_select({s: f"485 地址 {s}" for s in slaves}),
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

            found, offset, gateway_ok = await self._async_scan_bus(
                self._host, self._port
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

    async def _async_scan_bus(
        self, host: str, port: int
    ) -> tuple[list[int], int, bool]:
        """扫描总线，优先复用连接池里已有的那条 TCP 连接。

        为什么不能直接新建连接
        ----------------------
        塔石 LAN-460 默认「TCP Server 单路模式」：同一时刻只允许一条 TCP 连接。
        网关上只要已经添加过任何一台设备，HA 就常驻占用着那条连接，
        此时配置流新建连接会被网关直接拒绝（ConnectionRefused），
        用户看到「网关明明好的，但添加集成说连不上」，且重试多少次都一样。

        所以这里先从连接池借出该网关的连接：
        - 有 → 用它的 probe_slave / check_gateway（内部走共享锁，安全）；
        - 没有 → 临时建一条（首次配置时的正常路径）。
        """
        from . import POOL_KEY  # 延迟导入，避免循环引用

        pool = self.hass.data.get(DOMAIN, {}).get(POOL_KEY)
        if pool is not None:
            try:
                client = await pool.async_get(self.hass, host, port)
            except Exception as err:  # noqa: BLE001
                _LOGGER.debug("借用连接池连接失败，改用临时连接: %s", err)
                client = None
            if client is not None:
                try:
                    return await self.hass.async_add_executor_job(
                        self._scan_with_client, client, host, port
                    )
                finally:
                    # 只减引用计数，连接仍留给已加载的条目使用
                    await pool.async_release(self.hass, host, port)

        return await self.hass.async_add_executor_job(self._scan_bus, host, port)

    # ------------------------------------------------------------------
    # 第二步：多选从站地址，一次全部添加
    # ------------------------------------------------------------------
    async def async_step_pick(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            raw = user_input.get(CONF_SLAVE)
            # cv.multi_select 提交的是 list；老版本/单条也兼容 int
            if isinstance(raw, int):
                slaves = [raw]
            elif isinstance(raw, str):
                slaves = [int(raw)]
            else:
                slaves = sorted(int(s) for s in (raw or []))

            if not slaves:
                errors["base"] = "no_slave_selected"
            else:
                return await self._async_create_entries(slaves, user_input)

        return self.async_show_form(
            step_id="pick",
            data_schema=_build_pick_schema(self._found, {}),
            errors=errors,
            description_placeholders={
                "host": self._host,
                "slaves": ", ".join(str(s) for s in self._found),
                "count": str(len(self._found)),
            },
        )

    async def _async_create_entries(
        self, slaves: list[int], user_input: dict[str, Any]
    ) -> ConfigFlowResult:
        """为勾选的每个从站地址各建一个 config entry。

        HA 的配置流一次只能返回一个 entry，所以要：
        1. 第一台用本流程正常创建；
        2. 其余各台通过 ``hass.config_entries.flow.async_init`` 以
           ``source="import"`` 再起一个子流程创建 —— import 流程不弹表单，
           直接建条目，用户感觉就是「一次提交全部添加完成」。

        已经添加过的地址会被跳过（按 unique_id 判断），
        所以重复点也不会产生重复设备。
        """
        name_tpl = user_input.get(CONF_NAME) or DEFAULT_NAME
        scan_interval = user_input.get(
            CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL
        )
        configured = await self._configured_slaves()
        todo = [s for s in slaves if s not in configured]

        if not todo:
            return self.async_abort(reason="all_configured")

        # 其余地址：交给 import 子流程批量创建。
        # 这里 await 而不是 async_create_task：必须保证所有条目在流程结束前
        # 都已建好，否则用户返回设备列表时只看到第一台，以为只加了一台。
        for slave in todo[1:]:
            await self.hass.config_entries.flow.async_init(
                DOMAIN,
                context={"source": "import"},
                data={
                    CONF_HOST: self._host,
                    CONF_PORT: self._port,
                    CONF_SLAVE: slave,
                    CONF_NAME: self._device_name(name_tpl, slave),
                    CONF_SCAN_INTERVAL: scan_interval,
                    CONF_REGISTER_OFFSET: self._register_offset,
                },
            )

        # 第一台：用本流程创建，这样流程能正常结束并给出成功提示
        first = todo[0]
        await self.async_set_unique_id(f"{self._host}:{first}")
        self._abort_if_unique_id_configured()

        data = {
            CONF_HOST: self._host,
            CONF_PORT: self._port,
            CONF_SLAVE: first,
            CONF_NAME: self._device_name(name_tpl, first),
            CONF_SCAN_INTERVAL: scan_interval,
            CONF_REGISTER_OFFSET: self._register_offset,
        }
        _LOGGER.info(
            "网关 %s:%s 批量添加 %s 台控制器（从站 %s）",
            self._host,
            self._port,
            len(todo),
            todo,
        )
        return self.async_create_entry(title=data[CONF_NAME], data=data)

    def _device_name(self, template: str, slave: int) -> str:
        """按模板生成设备名，保证同一网关下每台名字不重复。

        模板里若含 ``{slave}`` 就用它替换；否则自动追加 ``#地址``，
        避免 6 台设备都叫「U8 控制器」而分不清哪个是哪个。
        """
        if "{slave}" in template:
            return template.replace("{slave}", str(slave))
        if "{host}" in template:
            template = template.replace("{host}", self._host)
        return f"{template} #{slave}" if not template.endswith(f"#{slave}") else template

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
        """扫描总线上有应答的从站地址，并判定寄存器映射（临时新建连接）。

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
            return U8ConfigFlow._scan_with_client(client, host, port)
        finally:
            client.close()

    @staticmethod
    def _scan_with_client(
        client: U8ModbusClient, host: str, port: int
    ) -> tuple[list[int], int, bool]:
        """用给定连接扫描总线（可能是连接池借来的共享连接）。

        注意：这里**不关闭**传入的 client —— 它可能是别的条目正在用的
        共享连接，关闭会把已加载的设备一起弄掉线。

        扫描结果为什么会「不全」（实测根因）
        ----------------------------------
        塔石 LAN-460 固件遇到**不存在的从站地址**时，485 串口会卡住
        1~3 秒等一个永远不来的应答；这期间网关不处理后续请求，
        紧跟其后的 1~2 个真实设备请求会被吞掉。所以「先扫空地址，
        后面的设备就丢」，表现就是「每次少两三台，总缺靠前的」。

        修复：``scan_slaves_shared`` 分两阶段 —— 先用短超时快速过一遍，
        没应答的地址再用长超时（1.8s，覆盖网关卡死时间）复查。
        整轮复用同一条连接（塔石关闭的连接槽位不立刻释放，
        反复建连会被 Refused 拒掉）。实测连续 6 轮 100% 稳定。
        """
        if not client.check_gateway():
            return [], DEFAULT_REGISTER_OFFSET, False

        found = client.scan_slaves_shared(
            SLAVE_SCAN_START, SLAVE_SCAN_END, SLAVE_SCAN_TIMEOUT, READ_START_REG
        )

        if not found:
            # 扫描途中网关掉线（client 会标记 _probe_unreachable）要报「连不上」，
            # 而不是「总线上没设备」，否则用户会一直去查 485 接线。
            if getattr(client, "_probe_unreachable", False):
                return [], DEFAULT_REGISTER_OFFSET, False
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
