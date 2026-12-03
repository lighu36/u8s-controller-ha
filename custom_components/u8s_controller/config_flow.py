"""U8 控制器配置流：支持 UI 添加与 YAML 导入。"""

from __future__ import annotations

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
    DEFAULT_SLAVE,
    DOMAIN,
    READ_START_REG,
)
from .coordinator import U8ModbusClient


def _build_schema(defaults: dict[str, Any]) -> vol.Schema:
    """构建配置表单。"""
    return vol.Schema(
        {
            vol.Optional(CONF_NAME, default=defaults.get(CONF_NAME, DEFAULT_NAME)): cv.string,
            vol.Required(CONF_HOST, default=defaults.get(CONF_HOST, "")): cv.string,
            vol.Optional(
                CONF_PORT, default=defaults.get(CONF_PORT, DEFAULT_PORT)
            ): cv.port,
            vol.Optional(
                CONF_SLAVE, default=defaults.get(CONF_SLAVE, DEFAULT_SLAVE)
            ): vol.All(vol.Coerce(int), vol.Range(min=1, max=247)),
            vol.Optional(
                CONF_SCAN_INTERVAL,
                default=defaults.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
            ): vol.All(vol.Coerce(int), vol.Range(min=5, max=3600)),
            vol.Optional(
                CONF_REGISTER_OFFSET,
                default=defaults.get(CONF_REGISTER_OFFSET, DEFAULT_REGISTER_OFFSET),
            ): vol.In(
                {
                    -1: "寄存器1 → 地址0 (常见)",
                    0: "寄存器1 → 地址1 (1:1 映射)",
                }
            ),
        }
    )


class U8ConfigFlow(ConfigFlow, domain=DOMAIN):
    """U8 控制器配置流。"""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """用户从 UI 添加设备。"""
        errors: dict[str, str] = {}
        if user_input is not None:
            host = user_input[CONF_HOST]
            slave = user_input.get(CONF_SLAVE, DEFAULT_SLAVE)
            register_offset = user_input.get(
                CONF_REGISTER_OFFSET, DEFAULT_REGISTER_OFFSET
            )

            # 连通性校验（按用户选择的寄存器映射探测，避免 1:1 映射被误判）
            client = U8ModbusClient(
                host,
                user_input.get(CONF_PORT, DEFAULT_PORT),
            )
            ok = await self.hass.async_add_executor_job(
                self._try_connect, client, register_offset, slave
            )
            await self.hass.async_add_executor_job(client.close)
            if not ok:
                errors["base"] = "cannot_connect"
            else:
                await self.async_set_unique_id(f"{host}:{slave}")
                self._abort_if_unique_id_configured()
                title = user_input.get(CONF_NAME) or f"U8 {host}"
                return self.async_create_entry(title=title, data=user_input)

        return self.async_show_form(
            step_id="user", data_schema=_build_schema(user_input or {}), errors=errors
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """重新配置已有设备（IP / 端口 / 485 地址 / 轮询间隔等）。"""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}

        if user_input is not None:
            host = user_input[CONF_HOST]
            slave = user_input.get(CONF_SLAVE, DEFAULT_SLAVE)
            register_offset = user_input.get(
                CONF_REGISTER_OFFSET, DEFAULT_REGISTER_OFFSET
            )

            client = U8ModbusClient(
                host,
                user_input.get(CONF_PORT, DEFAULT_PORT),
            )
            ok = await self.hass.async_add_executor_job(
                self._try_connect, client, register_offset, slave
            )
            await self.hass.async_add_executor_job(client.close)

            if not ok:
                errors["base"] = "cannot_connect"
            else:
                await self.async_set_unique_id(f"{host}:{slave}")
                self._abort_if_unique_id_configured(updates=user_input)
                return self.async_update_reload_and_abort(
                    entry,
                    data_updates=user_input,
                    title=user_input.get(CONF_NAME) or f"U8 {host}",
                )

        return self.async_show_form(
            step_id="reconfigure",
            data_schema=_build_schema({**dict(entry.data), **(user_input or {})}),
            errors=errors,
        )

    async def async_step_import(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """从 YAML 导入设备。"""
        user_input = user_input or {}
        host = user_input[CONF_HOST]
        slave = user_input.get(CONF_SLAVE, DEFAULT_SLAVE)
        await self.async_set_unique_id(f"{host}:{slave}")
        self._abort_if_unique_id_configured()
        title = user_input.get(CONF_NAME) or f"U8 {host}"
        return self.async_create_entry(title=title, data=dict(user_input))

    @staticmethod
    def _try_connect(
        client: U8ModbusClient, register_offset: int, slave: int
    ) -> bool:
        """同步探测设备是否可读（地址遵循 register_offset）。"""
        try:
            values = client.read_holding(READ_START_REG + register_offset, 1, slave)
            return bool(values)
        except Exception:  # noqa: BLE001
            return False
