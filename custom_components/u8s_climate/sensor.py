"""Sensor platform for U8S 地冷温控器."""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import PERCENTAGE, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import U8SCoordinator


@dataclass(frozen=True)
class SensorDef:
    key: str
    name: str
    device_class: SensorDeviceClass | None
    unit: str | None
    state_class: SensorStateClass | None


SENSORS: list[SensorDef] = [
    SensorDef("in_temp", "室内温度", SensorDeviceClass.TEMPERATURE, UnitOfTemperature.CELSIUS, SensorStateClass.MEASUREMENT),
    SensorDef("in_hum", "室内湿度", SensorDeviceClass.HUMIDITY, PERCENTAGE, SensorStateClass.MEASUREMENT),
    SensorDef("out_temp", "外探温度", SensorDeviceClass.TEMPERATURE, UnitOfTemperature.CELSIUS, SensorStateClass.MEASUREMENT),
    SensorDef("dew_temp", "露点温度", SensorDeviceClass.TEMPERATURE, UnitOfTemperature.CELSIUS, SensorStateClass.MEASUREMENT),
]


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: U8SCoordinator = hass.data[DOMAIN][entry.entry_id]
    names: dict[int, str] = entry.options.get("names", entry.data.get("names", {}))
    entities = []
    for slave in coordinator.slave_ids:
        dev_name = names.get(str(slave), f"U8S 设备 {slave}")
        for sdef in SENSORS:
            entities.append(U8SSensor(coordinator, slave, dev_name, sdef))
    async_add_entities(entities)


class U8SSensor(CoordinatorEntity[U8SCoordinator], SensorEntity):
    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: U8SCoordinator,
        slave: int,
        device_name: str,
        sdef: SensorDef,
    ) -> None:
        super().__init__(coordinator)
        self._slave = slave
        self._sdef = sdef
        self._attr_name = sdef.name
        self._attr_unique_id = f"u8s_{slave}_{sdef.key}"
        self._attr_device_class = sdef.device_class
        self._attr_native_unit_of_measurement = sdef.unit
        self._attr_state_class = sdef.state_class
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
    def native_value(self) -> float | None:
        d = self._data
        if not d:
            return None
        return d.get(self._sdef.key)
