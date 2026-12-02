"""U8 控制器 number 平台：带缩放系数的数值型可配置参数。"""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.components.number import NumberEntity, NumberEntityDescription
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
    REG_BACKLIGHT,
    REG_BIG_TEMP_DIFF,
    REG_CONTROL_BAND,
    REG_DEW_POINT_ADVANCE,
    REG_EXT_SENSOR,
    REG_FAN_COIL_BAND,
    REG_HUMIDITY_PROTECT,
    REG_LOW_TEMP_PROTECT,
    REG_SECOND_HEAT_BAND,
)
from .coordinator import U8Coordinator


@dataclass(frozen=True)
class U8NumberDescription(NumberEntityDescription):
    """数值参数描述。

    scale: 显示值与寄存器原始值的比例（显示值 = 原始值 × scale）。
    byte:  对于高低字节共用的寄存器，指定操作的字节（0=低字节, 1=高字节）；
           为 None 表示整个寄存器。
    """

    reg: int = 0
    scale: float = 1.0
    byte: int | None = None


NUMBERS: tuple[U8NumberDescription, ...] = (
    U8NumberDescription(
        key="control_band",
        name="控温带宽",
        reg=REG_CONTROL_BAND,
        scale=0.5,
        native_min_value=0.5,
        native_max_value=3.0,
        native_step=0.5,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
    ),
    U8NumberDescription(
        key="second_heat_band",
        name="二级制热温控带宽",
        reg=REG_SECOND_HEAT_BAND,
        scale=1.0,
        native_min_value=0,
        native_max_value=6,
        native_step=1,
    ),
    U8NumberDescription(
        key="ext_sensor",
        name="外置传感器默认温度",
        reg=REG_EXT_SENSOR,
        scale=1.0,
        native_min_value=10,
        native_max_value=25,
        native_step=1,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
    ),
    U8NumberDescription(
        key="dew_point_advance",
        name="露点保护提前量",
        reg=REG_DEW_POINT_ADVANCE,
        scale=0.1,
        native_min_value=0.5,
        native_max_value=5.0,
        native_step=0.1,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
    ),
    U8NumberDescription(
        key="humidity_protect",
        name="湿度控制保护设定",
        reg=REG_HUMIDITY_PROTECT,
        scale=1.0,
        native_min_value=50,
        native_max_value=90,
        native_step=1,
        native_unit_of_measurement=PERCENTAGE,
    ),
    U8NumberDescription(
        key="fan_coil_band",
        name="风盘带宽",
        reg=REG_FAN_COIL_BAND,
        scale=0.1,
        native_min_value=2.0,
        native_max_value=6.0,
        native_step=0.1,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
    ),
    U8NumberDescription(
        key="low_temp_protect",
        name="低温保护",
        reg=REG_LOW_TEMP_PROTECT,
        scale=1.0,
        native_min_value=0,
        native_max_value=10,
        native_step=1,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
    ),
    U8NumberDescription(
        key="big_temp_diff",
        name="大温差同时启动",
        reg=REG_BIG_TEMP_DIFF,
        scale=0.1,
        native_min_value=3.0,
        native_max_value=6.0,
        native_step=0.1,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
    ),
    U8NumberDescription(
        key="backlight_brightness",
        name="待机背光亮度",
        reg=REG_BACKLIGHT,
        scale=1.0,
        byte=0,  # 低字节 0~100
        native_min_value=0,
        native_max_value=100,
        native_step=1,
        native_unit_of_measurement=PERCENTAGE,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator: U8Coordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(U8Number(coordinator, entry, desc) for desc in NUMBERS)


class U8Number(CoordinatorEntity, NumberEntity):
    """U8 数值型可配置参数。"""

    entity_description: U8NumberDescription

    def __init__(
        self,
        coordinator: U8Coordinator,
        entry: ConfigEntry,
        description: U8NumberDescription,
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
    def native_value(self) -> float | None:
        raw = self._raw()
        if raw is None:
            return None
        return round(raw * self.entity_description.scale, 2)

    async def async_set_native_value(self, value: float) -> None:
        raw = int(round(value / self.entity_description.scale))
        desc = self.entity_description
        if desc.byte is not None:
            # 组合字节：保留另一字节
            current = (self.coordinator.data or {}).get(desc.reg, 0) or 0
            if desc.byte == 0:
                combined = (current & 0xFF00) | (raw & 0xFF)
            else:
                combined = ((raw & 0xFF) << 8) | (current & 0xFF)
            await self.coordinator.async_write(desc.reg, combined)
        else:
            await self.coordinator.async_write(desc.reg, raw)
