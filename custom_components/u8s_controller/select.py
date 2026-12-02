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
    MANUFACTURER,
    MODEL,
    REG_ANTI_CONDENSATION,
    REG_BACKLIGHT,
    VALUE_TO_ANTI_COND,
    VALUE_TO_BACKLIGHT_STANDBY,
)
from .coordinator import U8Coordinator


@dataclass(frozen=True)
class U8SelectDescription(SelectEntityDescription):
    """枚举参数描述。"""

    reg: int = 0
    options_map: dict = None  # type: ignore[assignment]


SELECTS: tuple[U8SelectDescription, ...] = (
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
        options=list(BACKLIGHT_STANDBY_TO_VALUE.keys()),
        options_map=BACKLIGHT_STANDBY_TO_VALUE,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator: U8Coordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(U8Select(coordinator, entry, desc) for desc in SELECTS)


class U8Select(CoordinatorEntity, SelectEntity):
    """U8 枚举型可配置参数。"""

    entity_description: U8SelectDescription

    def __init__(
        self,
        coordinator: U8Coordinator,
        entry: ConfigEntry,
        description: U8SelectDescription,
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_name = f"{coordinator.device_name} {description.name}"
        self._attr_unique_id = f"{entry.entry_id}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=coordinator.device_name,
            manufacturer=MANUFACTURER,
            model=MODEL,
        )

    @property
    def current_option(self) -> str | None:
        raw = (self.coordinator.data or {}).get(self.entity_description.reg)
        if raw is None:
            return None
        if self.entity_description.reg == REG_BACKLIGHT:
            raw = (raw >> 8) & 0xFF
            return VALUE_TO_BACKLIGHT_STANDBY.get(raw)
        return VALUE_TO_ANTI_COND.get(raw)

    async def async_select_option(self, option: str) -> None:
        value = self.entity_description.options_map.get(option)
        if value is None:
            return
        if self.entity_description.reg == REG_BACKLIGHT:
            current = (self.coordinator.data or {}).get(REG_BACKLIGHT, 0) or 0
            combined = ((value & 0xFF) << 8) | (current & 0xFF)
            await self.coordinator.async_write(REG_BACKLIGHT, combined)
        else:
            await self.coordinator.async_write(self.entity_description.reg, value)
