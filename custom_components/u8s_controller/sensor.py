"""U8 控制器 sensor 平台：温度、湿度、露点（均为 ×10 缩放的只读量）。"""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import PERCENTAGE, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import (
    DOMAIN,
    MANUFACTURER,
    MODEL,
    REG_DEW_POINT_TEMP,
    REG_INDOOR_HUMIDITY,
    REG_INDOOR_TEMP,
    REG_OUTDOOR_TEMP,
)
from .coordinator import U8Coordinator


@dataclass(frozen=True)
class U8SensorDescription(SensorEntityDescription):
    """U8 传感器描述，附加寄存器号。"""

    reg: int = 0
    scale: float = 1.0


SENSORS: tuple[U8SensorDescription, ...] = (
    U8SensorDescription(
        key="indoor_temp",
        name="内探温度",
        reg=REG_INDOOR_TEMP,
        scale=0.1,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
    ),
    U8SensorDescription(
        key="indoor_humidity",
        name="内置湿度",
        reg=REG_INDOOR_HUMIDITY,
        scale=0.1,
        native_unit_of_measurement=PERCENTAGE,
        device_class=SensorDeviceClass.HUMIDITY,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
    ),
    U8SensorDescription(
        key="outdoor_temp",
        name="外探温度",
        reg=REG_OUTDOOR_TEMP,
        scale=0.1,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
    ),
    U8SensorDescription(
        key="dew_point_temp",
        name="露点温度",
        reg=REG_DEW_POINT_TEMP,
        scale=0.1,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """从 config entry 建立 sensor 实体。"""
    coordinator: U8Coordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(U8Sensor(coordinator, entry, desc) for desc in SENSORS)


class U8Sensor(CoordinatorEntity[U8Coordinator], SensorEntity):
    """U8 只读传感器。"""

    _attr_has_entity_name = True
    entity_description: U8SensorDescription

    def __init__(
        self,
        coordinator: U8Coordinator,
        entry: ConfigEntry,
        description: U8SensorDescription,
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
    def native_value(self) -> float | None:
        raw = (self.coordinator.data or {}).get(self.entity_description.reg)
        if raw is None:
            return None
        return round(raw * self.entity_description.scale, 1)
