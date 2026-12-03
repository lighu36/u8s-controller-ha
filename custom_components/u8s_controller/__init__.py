"""U8 系列控制器 Modbus TCP 集成。

支持两种配置方式：
  1. configuration.yaml 中列出 devices（可一次性配置多台设备）；
  2. UI 配置流（设置 -> 设备与服务 -> 添加集成）逐台添加。

每台控制器对应一个 config entry / coordinator；同一网关（host:port）下的多台
控制器共用一条 TCP 连接，通过各自的从站地址（slave / 485 地址）区分。
"""

from __future__ import annotations

import logging

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PORT, EVENT_HOMEASSISTANT_STOP
from homeassistant.core import Event, HomeAssistant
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
from .coordinator import U8ConnectionPool, U8Coordinator

_LOGGER = logging.getLogger(__name__)

POOL_KEY = "_pool"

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
                vol.Optional("devices", default=[]): vol.All(
                    cv.ensure_list, [DEVICE_SCHEMA]
                ),
            }
        )
    },
    extra=vol.ALLOW_EXTRA,
)


def _async_get_pool(hass: HomeAssistant) -> U8ConnectionPool:
    """获取（或创建）全局连接池，并注册 HA 停止时的清理。"""
    domain_data = hass.data.setdefault(DOMAIN, {})
    pool: U8ConnectionPool | None = domain_data.get(POOL_KEY)
    if pool is not None:
        return pool

    pool = U8ConnectionPool()
    domain_data[POOL_KEY] = pool
    _LOGGER.debug("初始化 U8 连接池")

    async def _async_close_pool(_event: Event) -> None:
        await pool.async_close_all(hass)

    hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, _async_close_pool)
    return pool


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """处理 YAML 配置：为每台设备创建一个 config entry。"""
    _async_get_pool(hass)

    if DOMAIN not in config:
        return True

    devices = config[DOMAIN].get("devices", [])
    if not devices:
        return True

    for device in devices:
        existing = next(
            (
                e
                for e in hass.config_entries.async_entries(DOMAIN)
                if e.data.get(CONF_HOST) == device[CONF_HOST]
                and e.data.get(CONF_SLAVE) == device[CONF_SLAVE]
            ),
            None,
        )

        if existing is not None:
            # YAML 内容有变化时同步到 config entry（会自动触发重载）
            new_data = dict(device)
            if dict(existing.data) != new_data:
                _LOGGER.info("YAML 配置变更，更新 %s", existing.title)
                hass.config_entries.async_update_entry(
                    existing,
                    data=new_data,
                    title=device.get(CONF_NAME) or f"U8 {device[CONF_HOST]}",
                )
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
    pool = _async_get_pool(hass)
    domain_data = hass.data[DOMAIN]

    host = entry.data[CONF_HOST]
    port = entry.data.get(CONF_PORT, DEFAULT_PORT)
    slave = entry.data.get(CONF_SLAVE, DEFAULT_SLAVE)
    name = entry.data.get(CONF_NAME, DEFAULT_NAME)
    scan_interval = entry.data.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
    register_offset = entry.data.get(CONF_REGISTER_OFFSET, DEFAULT_REGISTER_OFFSET)

    client = await pool.async_get(hass, host, port)
    coordinator = U8Coordinator(
        hass, client, name, slave, scan_interval, register_offset
    )

    # 首次刷新，确认设备可达；失败时归还连接引用
    try:
        await coordinator.async_config_entry_first_refresh()
    except Exception:
        await pool.async_release(hass, host, port)
        raise

    domain_data[entry.entry_id] = coordinator

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(async_reload_entry))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """卸载集成，释放共享连接引用。"""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        domain_data = hass.data.get(DOMAIN, {})
        domain_data.pop(entry.entry_id, None)
        pool: U8ConnectionPool | None = domain_data.get(POOL_KEY)
        if pool is not None:
            await pool.async_release(
                hass,
                entry.data[CONF_HOST],
                entry.data.get(CONF_PORT, DEFAULT_PORT),
            )
    return unloaded


async def async_reload_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """配置变更后重新加载。"""
    await hass.config_entries.async_reload(entry.entry_id)
