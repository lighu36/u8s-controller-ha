"""Climate platform for U8S 地冷温控器."""

from __future__ import annotations

import logging
from typing import Any

from homeassistant.components.climate import (
    ClimateEntity,
    ClimateEntityFeature,
    HVACMode,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import ATTR_TEMPERATURE, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import (
    DOMAIN,
    ERROR_BITS,
    FAN_TO_REG,
    MODE_COOL,
    MODE_COOL_FLOOR,
    MODE_FAN,
    MODE_FLOOR_HEAT,
    MODE_HEAT,
    MODE_HEAT_FLOOR,
    MODE_TO_NAME,
    PRESET_COOL_FLOOR,
    PRESET_FLOOR_HEAT,
    PRESET_HEAT_FLOOR,
    PRESET_NONE,
    PRESETS,
    REG_FAN,
    REG_MODE,
    REG_POWER,
    REG_TEMP,
    REG_TO_FAN,
    RELAY_BITS,
)
from .coordinator import U8SCoordinator

_LOGGER = logging.getLogger(__name__)

MODE_TO_HVAC = {
    1: HVACMode.HEAT,
    2: HVACMode.COOL,
    3: HVACMode.FAN_ONLY,
    4: HVACMode.HEAT,
    5: HVACMode.HEAT,
    6: HVACMode.COOL,
}
MODE_TO_PRESET = {
    1: PRESET_NONE,
    2: PRESET_NONE,
    3: PRESET_NONE,
    4: PRESET_FLOOR_HEAT,
    5: PRESET_HEAT_FLOOR,
    6: PRESET_COOL_FLOOR,
}
PRESET_TO_MODE_HEAT = {
    PRESET_NONE: MODE_HEAT,
    PRESET_FLOOR_HEAT: MODE_FLOOR_HEAT,
    PRESET_HEAT_FLOOR: MODE_HEAT_FLOOR,
}
PRESET_TO_MODE_COOL = {
    PRESET_NONE: MODE_COOL,
    PRESET_COOL_FLOOR: MODE_COOL_FLOOR,
}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: U8SCoordinator = hass.data[DOMAIN][entry.entry_id]
    names: dict[int, str] = entry.options.get("names", entry.data.get("names", {}))
    async_add_entities(
        [
            U8SClimate(coordinator, slave, names.get(str(slave), f"U8S 设备 {slave}"))
            for slave in coordinator.slave_ids
        ]
    )


class U8SClimate(CoordinatorEntity[U8SCoordinator], ClimateEntity):
    """One U8S 地冷温控器 device."""

    _attr_has_entity_name = True
    _attr_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_target_temperature_step = 1
    _attr_min_temp = 5
    _attr_max_temp = 35
    _attr_hvac_modes = [
        HVACMode.OFF,
        HVACMode.HEAT,
        HVACMode.COOL,
        HVACMode.FAN_ONLY,
    ]
    _attr_fan_modes = list(FAN_TO_REG.keys())
    _attr_preset_modes = PRESETS
    _attr_supported_features = (
        ClimateEntityFeature.TARGET_TEMPERATURE
        | ClimateEntityFeature.FAN_MODE
        | ClimateEntityFeature.PRESET_MODE
    )

    def __init__(self, coordinator: U8SCoordinator, slave: int, name: str) -> None:
        super().__init__(coordinator)
        self._slave = slave
        self._attr_name = None
        self._attr_unique_id = f"u8s_{slave}_climate"
        self._attr_device_info = {
            "identifiers": {(DOMAIN, f"u8s_{slave}")},
            "name": name,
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
    def current_temperature(self) -> float | None:
        d = self._data
        return d["in_temp"] if d else None

    @property
    def current_humidity(self) -> float | None:
        d = self._data
        return d["in_hum"] if d else None

    @property
    def target_temperature(self) -> float | None:
        d = self._data
        return d["target_temp"] if d else None

    @property
    def hvac_mode(self) -> HVACMode:
        d = self._data
        if not d or d["power"] == 0:
            return HVACMode.OFF
        return MODE_TO_HVAC.get(d["mode"], HVACMode.HEAT)

    @property
    def preset_mode(self) -> str:
        d = self._data
        if not d:
            return PRESET_NONE
        return MODE_TO_PRESET.get(d["mode"], PRESET_NONE)

    @property
    def fan_mode(self) -> str | None:
        d = self._data
        if not d:
            return None
        return REG_TO_FAN.get(d["fan"])

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        d = self._data
        if not d:
            return {}
        attrs: dict[str, Any] = {
            "工作模式": MODE_TO_NAME.get(d["mode"], d["mode"]),
            "外探温度": d["out_temp"],
            "露点温度": d["dew_temp"],
            "故障码": d["error"],
        }
        for bit, key, label in RELAY_BITS:
            attrs[f"继电器_{label}"] = bool(d["relay"] & (1 << bit))
        errors = [label for bit, label in ERROR_BITS if d["error"] & (1 << bit)]
        attrs["故障"] = errors if errors else "正常"
        return attrs

    async def async_set_temperature(self, **kwargs: Any) -> None:
        temp = kwargs.get(ATTR_TEMPERATURE)
        if temp is None:
            return
        temp = max(5, min(35, int(round(temp))))
        await self.coordinator.async_write_register(self._slave, REG_TEMP, temp)

    async def async_set_fan_mode(self, fan_mode: str) -> None:
        if fan_mode not in FAN_TO_REG:
            return
        await self.coordinator.async_write_register(
            self._slave, REG_FAN, FAN_TO_REG[fan_mode]
        )

    async def async_set_preset_mode(self, preset_mode: str) -> None:
        if preset_mode == PRESET_FLOOR_HEAT:
            mode = MODE_FLOOR_HEAT
        elif preset_mode == PRESET_HEAT_FLOOR:
            mode = MODE_HEAT_FLOOR
        elif preset_mode == PRESET_COOL_FLOOR:
            mode = MODE_COOL_FLOOR
        else:  # none -> 依据当前冷热方向
            current = self.hvac_mode
            mode = MODE_COOL if current == HVACMode.COOL else MODE_HEAT
        await self.coordinator.async_write_register(self._slave, REG_MODE, mode)
        await self.coordinator.async_write_register(self._slave, REG_POWER, 1)

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        if hvac_mode == HVACMode.OFF:
            await self.coordinator.async_write_register(self._slave, REG_POWER, 0)
            return

        current_preset = self.preset_mode
        if hvac_mode == HVACMode.HEAT:
            mode = PRESET_TO_MODE_HEAT.get(current_preset, MODE_HEAT)
        elif hvac_mode == HVACMode.COOL:
            mode = PRESET_TO_MODE_COOL.get(current_preset, MODE_COOL)
        elif hvac_mode == HVACMode.FAN_ONLY:
            mode = MODE_FAN
        else:
            return

        await self.coordinator.async_write_register(self._slave, REG_MODE, mode)
        await self.coordinator.async_write_register(self._slave, REG_POWER, 1)

    async def async_turn_on(self) -> None:
        await self.coordinator.async_write_register(self._slave, REG_POWER, 1)

    async def async_turn_off(self) -> None:
        await self.coordinator.async_write_register(self._slave, REG_POWER, 0)
