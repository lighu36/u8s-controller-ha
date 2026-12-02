"""U8 系列控制器 Modbus TCP 集成。

支持两种配置方式：
  1. configuration.yaml 中列出 devices（可一次性配置 8 台设备）；
  2. UI 配置流（设置 -> 设备与服务 -> 添加集成）逐台添加。
每台设备对应一个 config entry / coordinator，独立连接。
"""

from __future__ import annotations

import logging

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType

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
    PLATFORMS,
)
from .coordinator import U8Coordinator, U8ModbusClient

_LOGGER = logging.getLogger(__name__)

# YAML 配置：允许在 devices 列表下配置多台设备
DEVICE_SCHEMA = vol.Schema(
    {
        vol.Optional(CONF_NAME, default=DEFAULT_NAME): cv.string,
        vol.Required(CONF_HOST): cv.string,
        vol.Optional(CONF_PORT, default=DEFAULT_PORT): cv.port,
        vol.Optional(CONF_SLAVE, default=DEFAULT_SLAVE): vol.All(
            vol.Coerce(int), vol.Range(min=1, max=247)
        ),
        vol.Optional(CONF_SCAN_INTERVAL, default=DEFAULT_SCAN_INTERVAL): vol.All(
            vol.Coerce(int), vol.Range(min=5, max=3600)
        ),
        vol.Optional(
            CONF_REGISTER_OFFSET, default=DEFAULT_REGISTER_OFFSET
        ): vol.All(vol.Coerce(int), vol.In([-1, 0])),
    }
)

CONFIG_SCHEMA = vol.Schema(
    {
        DOMAIN: vol.Schema(
            {
                vol.Required("devices"): vol.All(cv.ensure_list, [DEVICE_SCHEMA]),
            }
        )
    },
    extra=vol.ALLOW_EXTRA,
)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """处理 YAML 配置：为每台设备创建一个 config entry。"""
    if DOMAIN not in config:
        return True

    devices = config[DOMAIN].get("devices", [])
    if not devices:
        return True

    hass.data.setdefault(DOMAIN, {})

    for device in devices:
        # 若已有相同 host/slave 的 entry 则跳过，避免重复添加
        existing = any(
            e.data.get(CONF_HOST) == device[CONF_HOST]
            and e.data.get(CONF_SLAVE) == device[CONF_SLAVE]
            for e in hass.config_entries.async_entries(DOMAIN)
        )
        if existing:
            continue
        hass.async_create_task(
            hass.config_entries.flow.async_init(
                DOMAIN,
                context={"source": "import"},
                data=dict(device),
            )
        )
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """从 config entry 建立连接并加载平台。"""
    hass.data.setdefault(DOMAIN, {})

    host = entry.data[CONF_HOST]
    port = entry.data.get(CONF_PORT, DEFAULT_PORT)
    slave = entry.data.get(CONF_SLAVE, DEFAULT_SLAVE)
    name = entry.data.get(CONF_NAME, DEFAULT_NAME)
    scan_interval = entry.data.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
    register_offset = entry.data.get(CONF_REGISTER_OFFSET, DEFAULT_REGISTER_OFFSET)

    client = U8ModbusClient(host, port, slave)
    coordinator = U8Coordinator(hass, client, name, scan_interval, register_offset)

    # 首次刷新，确认设备可达
    await coordinator.async_config_entry_first_refresh()

    hass.data[DOMAIN][entry.entry_id] = coordinator

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(async_reload_entry))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """卸载集成，关闭连接。"""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        coordinator: U8Coordinator | None = hass.data.get(DOMAIN, {}).pop(
            entry.entry_id, None
        )
        if coordinator is not None:
            await coordinator.async_close()
    return unloaded


async def async_reload_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """配置变更后重新加载。"""
    await hass.config_entries.async_reload(entry.entry_id)
