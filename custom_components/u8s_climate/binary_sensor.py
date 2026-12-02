"""Binary sensor platform for U8S 地冷温控器."""

from __future__ import annotations

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, ERROR_BITS
from .coordinator import U8SCoordinator


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: U8SCoordinator = hass.data[DOMAIN][entry.entry_id]
    names: dict[int, str] = entry.options.get("names", entry.data.get("names", {}))
    async_add_entities(
        [
            U8SProblemSensor(
                coordinator, slave, names.get(str(slave), f"U8S 设备 {slave}")
            )
            for slave in coordinator.slave_ids
        ]
    )


class U8SProblemSensor(CoordinatorEntity[U8SCoordinator], BinarySensorEntity):
    _attr_has_entity_name = True
    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    def __init__(
        self, coordinator: U8SCoordinator, slave: int, device_name: str
    ) -> None:
        super().__init__(coordinator)
        self._slave = slave
        self._attr_name = "故障"
        self._attr_unique_id = f"u8s_{slave}_problem"
        self._attr_device_info = {
            "identifiers": {(DOMAIN, f"u8s_{slave}")},
            "name": device_name,
            "manufacturer": "U8S",
            "model": "U8Swifi-HDYH1/U8S-DP",
        }

    @property
    def _data(self) -> dict | None:
        if not self.coordinator.data:
            return None
        return self.coordinator.data.get(self._slave)

    @property
    def available(self) -> bool:
        return super().available and self._data is not None

    @property
    def is_on(self) -> bool | None:
        d = self._data
        if not d:
            return None
        return d["error"] != 0

    @property
    def extra_state_attributes(self) -> dict:
        d = self._data
        if not d:
            return {}
        errors = [label for bit, label in ERROR_BITS if d["error"] & (1 << bit)]
        return {"故障码": d["error"], "故障项": errors if errors else ["正常"]}
