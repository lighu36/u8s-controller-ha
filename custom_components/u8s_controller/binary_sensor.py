"""U8 控制器 binary_sensor 平台：继电器输出状态位与出错标志位。"""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import (
    DOMAIN,
    ERROR_BITS,
    MANUFACTURER,
    MODEL,
    REG_ERROR_FLAGS,
    REG_RELAY_STATUS,
    RELAY_BITS,
)
from .coordinator import U8Coordinator


@dataclass(frozen=True)
class U8BinarySensorDescription(BinarySensorEntityDescription):
    """位状态描述。"""

    reg: int = 0
    bit: int = 0


def _build_descriptions() -> list[U8BinarySensorDescription]:
    descs: list[U8BinarySensorDescription] = []
    for bit, label in RELAY_BITS.items():
        descs.append(
            U8BinarySensorDescription(
                key=f"relay_bit{bit}",
                name=f"继电器-{label}",
                reg=REG_RELAY_STATUS,
                bit=bit,
                device_class=BinarySensorDeviceClass.RUNNING,
            )
        )
    for bit, label in ERROR_BITS.items():
        descs.append(
            U8BinarySensorDescription(
                key=f"error_bit{bit}",
                name=f"故障-{label}",
                reg=REG_ERROR_FLAGS,
                bit=bit,
                device_class=BinarySensorDeviceClass.PROBLEM,
            )
        )
    return descs


DESCRIPTIONS = _build_descriptions()


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator: U8Coordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(
        U8BinarySensor(coordinator, entry, desc) for desc in DESCRIPTIONS
    )


class U8BinarySensor(CoordinatorEntity[U8Coordinator], BinarySensorEntity):
    """从单个寄存器位派生的二值传感器。"""

    _attr_has_entity_name = True
    entity_description: U8BinarySensorDescription

    def __init__(
        self,
        coordinator: U8Coordinator,
        entry: ConfigEntry,
        description: U8BinarySensorDescription,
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
        if raw is None:
            return None
        return bool((raw >> self.entity_description.bit) & 1)
