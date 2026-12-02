"""U8 控制器 select 平台：枚举型可配置参数。"""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.components.select import SelectEntity, SelectEntityDescription
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import (
    ANTI_COND_TO_VALUE,
    BACKLIGHT_STANDBY_TO_VALUE,
    DOMAIN,
    LOW_TEMP_PROTECT_TO_VALUE,
    MANUFACTURER,
    MODE_TO_VALUE,
    MODEL,
    REG_ANTI_CONDENSATION,
    REG_BACKLIGHT,
    REG_LOW_TEMP_PROTECT,
    REG_MODE,
)
from .coordinator import U8Coordinator


@dataclass(frozen=True)
class U8SelectDescription(SelectEntityDescription):
    """枚举参数描述。

    byte: 0=低字节, 1=高字节, None=整个寄存器（用于高低字节共用的寄存器）。
    """

    reg: int = 0
    options_map: dict[str, int] | None = None
    byte: int | None = None


SELECTS: tuple[U8SelectDescription, ...] = (
    U8SelectDescription(
        key="work_mode",
        name="工作模式",
        reg=REG_MODE,
        options=list(MODE_TO_VALUE.keys()),
        options_map=MODE_TO_VALUE,
    ),
    U8SelectDescription(
        key="anti_condensation",
        name="防结露保护模式",
        reg=REG_ANTI_CONDENSATION,
        options=list(ANTI_COND_TO_VALUE.keys()),
        options_map=ANTI_COND_TO_VALUE,
    ),
    U8SelectDescription(
        key="backlight_standby",
        name="待机背光状态",
        reg=REG_BACKLIGHT,
        byte=1,
        options=list(BACKLIGHT_STANDBY_TO_VALUE.keys()),
        options_map=BACKLIGHT_STANDBY_TO_VALUE,
    ),
    U8SelectDescription(
        key="low_temp_protect",
        name="低温保护",
        reg=REG_LOW_TEMP_PROTECT,
        options=list(LOW_TEMP_PROTECT_TO_VALUE.keys()),
        options_map=LOW_TEMP_PROTECT_TO_VALUE,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator: U8Coordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(U8Select(coordinator, entry, desc) for desc in SELECTS)


class U8Select(CoordinatorEntity[U8Coordinator], SelectEntity):
    """U8 枚举型可配置参数。"""

    _attr_has_entity_name = True
    entity_description: U8SelectDescription

    def __init__(
        self,
        coordinator: U8Coordinator,
        entry: ConfigEntry,
        description: U8SelectDescription,
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_name = description.name
        self._attr_unique_id = f"{entry.entry_id}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=coordinator.device_name,
            manufacturer=MANUFACTURER,
            model=MODEL,
        )

    def _raw(self) -> int | None:
        value = (self.coordinator.data or {}).get(self.entity_description.reg)
        if value is None:
            return None
        if self.entity_description.byte == 0:
            return value & 0xFF
        if self.entity_description.byte == 1:
            return (value >> 8) & 0xFF
        return value

    @property
    def current_option(self) -> str | None:
        raw = self._raw()
        options_map = self.entity_description.options_map or {}
        for label, value in options_map.items():
            if value == raw:
                return label
        return None

    async def async_select_option(self, option: str) -> None:
        options_map = self.entity_description.options_map or {}
        value = options_map.get(option)
        if value is None:
            return
        desc = self.entity_description
        if desc.byte is not None:
            # 高低字节共用寄存器：保留另一字节
            current = (self.coordinator.data or {}).get(desc.reg, 0) or 0
            if desc.byte == 0:
                combined = (current & 0xFF00) | (value & 0xFF)
            else:
                combined = ((value & 0xFF) << 8) | (current & 0xFF)
            await self.coordinator.async_write(desc.reg, combined)
        else:
            await self.coordinator.async_write(desc.reg, value)
