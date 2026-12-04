"""U8 控制器 climate 平台：开关机、基础冷暖模式、风速、温度设定。

6 种工作模式全部由本实体的 preset 表达（制热 / 制冷 / 通风 / 地暖 /
制热+地暖 / 制冷+地冷），hvac_mode 只表达 关 / 制热 / 制冷 / 送风 四个大类。
设置 preset 会同时写入工作模式寄存器并开机。
"""

from __future__ import annotations

from typing import Any

from homeassistant.components.climate import (
    ClimateEntity,
    ClimateEntityFeature,
    HVACMode,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import ATTR_TEMPERATURE, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import (
    DOMAIN,
    FAN_TO_VALUE,
    MANUFACTURER,
    MODE_COOL,
    MODE_COOL_FLOOR,
    MODE_FAN,
    MODE_FLOOR_HEAT,
    MODE_HEAT,
    MODE_HEAT_FLOOR,
    MODEL,
    REG_FAN_SPEED,
    REG_INDOOR_HUMIDITY,
    REG_INDOOR_TEMP,
    REG_MODE,
    REG_POWER,
    REG_TARGET_TEMP,
    MODE_TO_VALUE,
    VALUE_TO_FAN,
    VALUE_TO_MODE,
)
from .coordinator import U8Coordinator

# 设备工作模式 -> 标准 HVAC 模式
_MODE_TO_HVAC: dict[int, HVACMode] = {
    MODE_HEAT: HVACMode.HEAT,
    MODE_COOL: HVACMode.COOL,
    MODE_FAN: HVACMode.FAN_ONLY,
    MODE_FLOOR_HEAT: HVACMode.HEAT,
    MODE_HEAT_FLOOR: HVACMode.HEAT,
    MODE_COOL_FLOOR: HVACMode.COOL,
}



async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """从 config entry 建立 climate 实体。"""
    coordinator: U8Coordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([U8Climate(coordinator, entry)])


class U8Climate(CoordinatorEntity[U8Coordinator], ClimateEntity):
    """U8 温控器主实体。"""

    _attr_has_entity_name = True
    _attr_name = None
    _attr_native_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_min_temp = 5
    _attr_max_temp = 35
    _attr_target_temperature_step = 1
    _attr_hvac_modes = [
        HVACMode.OFF,
        HVACMode.HEAT,
        HVACMode.COOL,
        HVACMode.FAN_ONLY,
    ]
    _attr_fan_modes = list(FAN_TO_VALUE.keys())
    _attr_preset_modes = list(MODE_TO_VALUE.keys())
    _attr_supported_features = (
        ClimateEntityFeature.TARGET_TEMPERATURE
        | ClimateEntityFeature.FAN_MODE
        | ClimateEntityFeature.PRESET_MODE
        | ClimateEntityFeature.TURN_ON
        | ClimateEntityFeature.TURN_OFF
    )

    def __init__(self, coordinator: U8Coordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_climate"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=coordinator.device_name,
            manufacturer=MANUFACTURER,
            model=MODEL,
        )

    @property
    def _data(self) -> dict[int, int]:
        return self.coordinator.data or {}

    def _value(self, reg: int) -> int | None:
        return self._data.get(reg)

    @property
    def hvac_mode(self) -> HVACMode:
        power = self._value(REG_POWER)
        if power is None or power == 0:
            return HVACMode.OFF
        mode = self._value(REG_MODE)
        if mode is None:
            return HVACMode.HEAT
        return _MODE_TO_HVAC.get(mode, HVACMode.HEAT)

    @property
    def fan_mode(self) -> str | None:
        fan = self._value(REG_FAN_SPEED)
        if fan is None:
            return None
        return VALUE_TO_FAN.get(fan)

    @property
    def preset_mode(self) -> str | None:
        mode = self._value(REG_MODE)
        if mode is None:
            return None
        return VALUE_TO_MODE.get(mode)

    @property
    def native_current_temperature(self) -> float | None:
        raw = self._value(REG_INDOOR_TEMP)
        return None if raw is None else round(raw / 10, 1)

    @property
    def current_humidity(self) -> float | None:
        raw = self._value(REG_INDOOR_HUMIDITY)
        return None if raw is None else round(raw / 10, 1)

    @property
    def native_target_temperature(self) -> float | None:
        raw = self._value(REG_TARGET_TEMP)
        return None if raw is None else float(raw)

    async def async_set_temperature(self, **kwargs: Any) -> None:
        temp = kwargs.get(ATTR_TEMPERATURE)
        if temp is None:
            return
        # 服务调用可能绕过前端滑块，这里按设备支持范围钳制
        target = int(round(max(self.min_temp, min(self.max_temp, temp))))
        await self.coordinator.async_write(REG_TARGET_TEMP, target)

    async def async_set_preset_mode(self, preset_mode: str) -> None:
        value = MODE_TO_VALUE.get(preset_mode)
        if value is None:
            return
        # 选具体工作模式时一并开机
        await self.coordinator.async_write_many({REG_POWER: 1, REG_MODE: value})

    async def async_set_fan_mode(self, fan_mode: str) -> None:
        if fan_mode in FAN_TO_VALUE:
            await self.coordinator.async_write(REG_FAN_SPEED, FAN_TO_VALUE[fan_mode])

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        if hvac_mode == HVACMode.OFF:
            await self.coordinator.async_write(REG_POWER, 0)
            return

        target_mode = {
            HVACMode.HEAT: MODE_HEAT,
            HVACMode.COOL: MODE_COOL,
            HVACMode.FAN_ONLY: MODE_FAN,
        }.get(hvac_mode)
        if target_mode is None:
            return
        await self.coordinator.async_write_many(
            {REG_POWER: 1, REG_MODE: target_mode}
        )

    async def async_turn_on(self) -> None:
        await self.coordinator.async_write(REG_POWER, 1)

    async def async_turn_off(self) -> None:
        await self.coordinator.async_write(REG_POWER, 0)
