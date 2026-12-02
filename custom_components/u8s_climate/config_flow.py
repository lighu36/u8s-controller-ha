"""Config flow for U8S 地冷温控器."""

from __future__ import annotations

import logging
import re
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, OptionsFlow
from homeassistant.core import callback
from homeassistant.data_entry_flow import FlowResult

from .const import (
    DEFAULT_PORT,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_SLAVE_IDS,
    DOMAIN,
)
from .modbus_client import async_read_registers, create_client

_LOGGER = logging.getLogger(__name__)

STEP_USER_DATA_SCHEMA = vol.Schema(
    {
        vol.Required("host"): str,
        vol.Required("port", default=DEFAULT_PORT): int,
        vol.Required(
            "slave_ids", default=",".join(str(s) for s in DEFAULT_SLAVE_IDS)
        ): str,
        vol.Required("scan_interval", default=DEFAULT_SCAN_INTERVAL): int,
    }
)


def _parse_slave_ids(raw: str) -> list[int]:
    ids = [int(x) for x in re.split(r"[,\s]+", str(raw).strip()) if x]
    if not ids:
        raise ValueError("从站地址不能为空")
    if any(i < 1 or i > 247 for i in ids):
        raise ValueError("从站地址需在 1-247 之间")
    return sorted(set(ids))


class U8SConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for U8S."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                slave_ids = _parse_slave_ids(user_input["slave_ids"])
            except ValueError:
                errors["slave_ids"] = "invalid_slave_ids"
            else:
                await self.async_set_unique_id(
                    f"{user_input['host']}:{user_input['port']}"
                )
                self._abort_if_unique_id_configured()

                client = create_client(user_input["host"], user_input["port"])
                try:
                    if not await client.connect():
                        errors["base"] = "cannot_connect"
                    else:
                        # 试读第一台设备的开关机寄存器
                        await async_read_registers(client, 0, 1, slave_ids[0])
                except Exception:  # noqa: BLE001
                    _LOGGER.exception("连接测试失败")
                    errors["base"] = "cannot_connect"
                finally:
                    client.close()

                if not errors:
                    return self.async_create_entry(
                        title=f"U8S ({user_input['host']})",
                        data={
                            "host": user_input["host"],
                            "port": user_input["port"],
                            "slave_ids": slave_ids,
                            "scan_interval": user_input["scan_interval"],
                        },
                    )

        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(
                STEP_USER_DATA_SCHEMA, user_input
            ),
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry | None = None) -> OptionsFlow:
        return U8SOptionsFlow()


class U8SOptionsFlow(OptionsFlow):
    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        errors: dict[str, str] = {}
        current = {**self.config_entry.data, **self.config_entry.options}
        if user_input is not None:
            try:
                slave_ids = _parse_slave_ids(user_input["slave_ids"])
            except ValueError:
                errors["slave_ids"] = "invalid_slave_ids"
            else:
                return self.async_create_entry(
                    title="",
                    data={
                        "host": user_input["host"],
                        "port": user_input["port"],
                        "slave_ids": slave_ids,
                        "scan_interval": user_input["scan_interval"],
                    },
                )

        schema = vol.Schema(
            {
                vol.Required("host", default=current.get("host")): str,
                vol.Required("port", default=current.get("port", DEFAULT_PORT)): int,
                vol.Required(
                    "slave_ids",
                    default=",".join(str(s) for s in current.get("slave_ids", [])),
                ): str,
                vol.Required(
                    "scan_interval",
                    default=current.get("scan_interval", DEFAULT_SCAN_INTERVAL),
                ): vol.All(int, vol.Range(min=5, max=300)),
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema, errors=errors)
