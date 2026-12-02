"""U8 控制器 climate 平台：开关机、工作模式、风速、温度设定。"""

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
    CONF_NAME,
    DOMAIN,
    FAN_TO_VALUE,
    HVAC_TO_MODE,
    MANUFACTURER,
    MODE_TO_HVAC,
    MODE_TO_VALUE,
    MODEL,
    REG_FAN_SPEED,
    REG_INDOOR_HUMIDITY,
    REG_INDOOR_TEMP,
    REG_MODE,
    REG_POWER,
    REG_TARGET_TEMP,
    VALUE_TO_FAN,
    VALUE_TO_MODE,
)
from .coordinator import U8Coordinator

PRESET_HEAT = "制热"
PRESET_COOL = "制冷"


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """从 config entry 建立 climate 实体。"""
    coordinator: U8Coordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([U8Climate(coordinator, entry)])


class U8Climate(CoordinatorEntity, ClimateEntity):
    """U8 温控器主实体。"""

    _attr_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_min_temp = 5
    _attr_max_temp = 35
    _attr_target_temperature_step = 1
    _attr_hvac_modes = [HVACMode.OFF, HVACMode.HEAT, HVACMode.COOL, HVACMode.FAN_ONLY]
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
        self._attr_name = coordinator.device_name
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
        return HVACMode(MODE_TO_HVAC.get(mode, "heat"))

    @property
    def preset_mode(self) -> str | None:
        mode = self._value(REG_MODE)
        if mode is None:
            return None
        return VALUE_TO_MODE.get(mode)

    @property
    def fan_mode(self) -> str | None:
        fan = self._value(REG_FAN_SPEED)
        if fan is None:
            return None
        return VALUE_TO_FAN.get(fan)

    @property
    def current_temperature(self) -> float | None:
        raw = self._value(REG_INDOOR_TEMP)
        return None if raw is None else round(raw / 10, 1)

    @property
    def current_humidity(self) -> float | None:
        raw = self._value(REG_INDOOR_HUMIDITY)
        return None if raw is None else round(raw / 10, 1)

    @property
    def target_temperature(self) -> float | None:
        raw = self._value(REG_TARGET_TEMP)
        return None if raw is None else float(raw)

    async def async_set_temperature(self, **kwargs: Any) -> None:
        temp = kwargs.get(ATTR_TEMPERATURE)
        if temp is None:
            return
        await self.coordinator.async_write(REG_TARGET_TEMP, int(round(temp)))

    async def async_set_fan_mode(self, fan_mode: str) -> None:
        if fan_mode in FAN_TO_VALUE:
            await self.coordinator.async_write(REG_FAN_SPEED, FAN_TO_VALUE[fan_mode])

    async def async_set_preset_mode(self, preset_mode: str) -> None:
        if preset_mode in MODE_TO_VALUE:
            await self.coordinator.async_write(REG_MODE, MODE_TO_VALUE[preset_mode])

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        if hvac_mode == HVACMode.OFF:
            await self.coordinator.async_write(REG_POWER, 0)
            return
        # 开机，并按 hvac 模式选择对应工作模式
        await self.coordinator.async_write(REG_POWER, 1)
        mode = HVAC_TO_MODE.get(hvac_mode.value)
        if mode is not None:
            await self.coordinator.async_write(REG_MODE, mode)

    async def async_turn_on(self) -> None:
        await self.coordinator.async_write(REG_POWER, 1)

    async def async_turn_off(self) -> None:
        await self.coordinator.async_write(REG_POWER, 0)
