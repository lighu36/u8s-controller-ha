"""U8 控制器 switch 平台：0/1 型可配置开关。"""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.components.switch import SwitchEntity, SwitchEntityDescription
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import (
    DOMAIN,
    MANUFACTURER,
    MODEL,
    REG_FAN_CONTROLLED,
    REG_KEYPAD_LOCK,
    REG_POWER_LOSS_MEMORY,
)
from .coordinator import U8Coordinator


@dataclass(frozen=True)
class U8SwitchDescription(SwitchEntityDescription):
    """开关描述。"""

    reg: int = 0


SWITCHES: tuple[U8SwitchDescription, ...] = (
    U8SwitchDescription(
        key="fan_controlled",
        name="风机受控",
        reg=REG_FAN_CONTROLLED,
    ),
    U8SwitchDescription(
        key="power_loss_memory",
        name="掉电记忆",
        reg=REG_POWER_LOSS_MEMORY,
    ),
    U8SwitchDescription(
        key="keypad_lock",
        name="键盘锁",
        reg=REG_KEYPAD_LOCK,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator: U8Coordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(U8Switch(coordinator, entry, desc) for desc in SWITCHES)


class U8Switch(CoordinatorEntity[U8Coordinator], SwitchEntity):
    """U8 0/1 型开关。"""

    _attr_has_entity_name = True
    entity_description: U8SwitchDescription

    def __init__(
        self,
        coordinator: U8Coordinator,
        entry: ConfigEntry,
        description: U8SwitchDescription,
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

    @property
    def is_on(self) -> bool | None:
        raw = (self.coordinator.data or {}).get(self.entity_description.reg)
        return None if raw is None else bool(raw)

    async def async_turn_on(self, **kwargs) -> None:
        await self.coordinator.async_write(self.entity_description.reg, 1)

    async def async_turn_off(self, **kwargs) -> None:
        await self.coordinator.async_write(self.entity_description.reg, 0)
