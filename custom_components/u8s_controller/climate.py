"""U8 控制器 climate 平台：开关机、工作模式、风速、温度设定。

设计约束（为什么长这样）
------------------------
设备只有一个工作模式寄存器 REG_MODE(2)，6 个取值：
制热 / 制冷 / 通风 / 地暖 / 地暖+制热 / 地冷+制冷。

本集成不带自定义卡片，直接用 HA 官方 thermostat 卡片。官方卡片的
「模式」文案由前端本地化表写死，只能显示标准枚举对应的中文，
所以模式层必须是标准枚举（B2 方案）：

- ``hvac_mode``：**关 / 制热 / 制冷 / 通风**（OFF / HEAT / COOL / FAN_ONLY）
  - 关     → 只写电源 0，保留模式寄存器（下次开机回到原模式）
  - 制热   → 写 REG_MODE 1 + 开机
  - 制冷   → 写 REG_MODE 2 + 开机
  - 通风   → 写 REG_MODE 3 + 开机
- ``preset_mode``：**制热 / 制冷 / 地暖 / 地暖+制热 / 地冷+制冷**
  - 选任一预设 = 写对应 REG_MODE（1/2/4/5/6）+ 开机

制热/制冷在两层各有一个入口，写的是同一个寄存器值（1/2），不冲突。
地暖 / 地暖+制热 / 地冷+制冷 只能从预设进入 —— 它们没有对应的标准枚举。

设备处于 4/5/6 时，``hvac_mode`` 按冷热归属上报（4、5 → HEAT，6 → COOL），
于是「模式」显示冷热方向、「预设」显示具体回路。

为什么不把中文塞进 hvac_modes
-----------------------------
``climate.set_hvac_mode`` 用 ``Coerce(HVACMode)`` 校验，只接受标准枚举
（off/heat/cool/heat_cool/auto/dry/fan_only）。中文塞进去点一下就会因
枚举转换失败而报错，前端表现为「卡片点了没反应」。
而 preset_mode 的校验只是 ``cv.string``，任意中文都合法。
"""

from __future__ import annotations

from typing import Any

from homeassistant.components.climate import (
    ClimateEntity,
    ClimateEntityFeature,
    HVACAction,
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
    HVAC_LABEL_COOL,
    HVAC_LABEL_FAN,
    HVAC_LABEL_HEAT,
    MANUFACTURER,
    MODE_COOL,
    MODE_COOL_FLOOR,
    MODE_FAN,
    MODE_FLOOR_HEAT,
    MODE_HEAT,
    MODE_HEAT_FLOOR,
    MODE_PRESET_OPTIONS,
    MODE_TO_HVAC_LABEL,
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

# 设备工作模式 -> 当前动作（只影响图标与文案，不参与控制）
_MODE_TO_ACTION: dict[int, HVACAction] = {
    MODE_HEAT: HVACAction.HEATING,
    MODE_HEAT_FLOOR: HVACAction.HEATING,
    MODE_FLOOR_HEAT: HVACAction.HEATING,
    MODE_COOL: HVACAction.COOLING,
    MODE_COOL_FLOOR: HVACAction.COOLING,
    MODE_FAN: HVACAction.FAN,
}

# 「模式」下拉里的中文 -> 要写进 REG_MODE 的值。
# 关不在这里：关机只写电源。
_HVAC_LABEL_TO_VALUE: dict[str, int] = {
    HVAC_LABEL_HEAT: MODE_HEAT,
    HVAC_LABEL_COOL: MODE_COOL,
    HVAC_LABEL_FAN: MODE_FAN,
}


async def _write_mode_and_power(coordinator: U8Coordinator, mode: int) -> None:
    """一次写入「电源=1 + 工作模式」两个相邻寄存器。

    为什么合并成一帧
    ----------------
    REG_POWER(1) 与 REG_MODE(2) 相邻。以前用两次 FC06 顺序写，
    每写一次都是一个完整的请求-响应往返，485 上加起来 150ms 以上，
    用户点完要等一下才看到变化。

    现在用 FC16 把 [1, mode] 打包成一帧发出：
    - 只花一个往返，响应快一倍；
    - 电源和模式在同一帧生效，不会出现「先按旧模式启动一下」的中间态。
    """
    await coordinator.async_write_block(
        REG_POWER,
        [1, mode],
        fallback={REG_MODE: mode, REG_POWER: 1},
    )


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """从 config entry 建立 climate 实体。"""
    coordinator: U8Coordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([U8Climate(coordinator, entry)])


class U8Climate(CoordinatorEntity[U8Coordinator], ClimateEntity):
    """U8 温控器主实体：开关 + 工作模式 + 预设 + 风速 + 温度。"""

    _attr_has_entity_name = True
    _attr_name = None
    _attr_native_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_min_temp = 5
    _attr_max_temp = 35
    _attr_target_temperature_step = 1
    # 模式：关 / 制热 / 制冷 / 通风（只用标准枚举，官方卡片才能正常翻译）
    _attr_hvac_modes = [
        HVACMode.OFF,
        HVACMode.HEAT,
        HVACMode.COOL,
        HVACMode.FAN_ONLY,
    ]
    _attr_fan_modes = list(FAN_TO_VALUE.keys())
    # 预设：制热 / 制冷 / 地暖 / 地暖+制热 / 地冷+制冷
    _attr_preset_modes = list(MODE_PRESET_OPTIONS)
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
        """关 / 制热 / 制冷 / 通风。

        地板三种模式（4/5/6）没有独立的 hvac_mode，按冷热方向归属：
        地暖(4)、地暖+制热(5) → HEAT；地冷+制冷(6) → COOL。
        具体是哪种地板回路由 preset_mode 表达。
        """
        power = self._value(REG_POWER)
        if power is None or power == 0:
            return HVACMode.OFF
        mode = self._value(REG_MODE)
        if mode is None:
            return HVACMode.HEAT
        label = MODE_TO_HVAC_LABEL.get(mode)
        if label == HVAC_LABEL_COOL:
            return HVACMode.COOL
        if label == HVAC_LABEL_FAN:
            return HVACMode.FAN_ONLY
        return HVACMode.HEAT

    @property
    def hvac_action(self) -> HVACAction | None:
        if self.hvac_mode == HVACMode.OFF:
            return HVACAction.OFF
        mode = self._value(REG_MODE)
        if mode is None:
            return None
        return _MODE_TO_ACTION.get(mode, HVACAction.IDLE)

    @property
    def fan_mode(self) -> str | None:
        fan = self._value(REG_FAN_SPEED)
        if fan is None:
            return None
        return VALUE_TO_FAN.get(fan)

    @property
    def preset_mode(self) -> str | None:
        """当前预设（具体是哪种冷热模式）。

        REG_MODE 1/2/4/5/6 都有对应预设；关机、通风返回 None，
        这样「预设」下拉在这些状态下显示为空。
        注意：制热/制冷在模式和预设里都会显示，写的是同一个寄存器值。
        """
        power = self._value(REG_POWER)
        if power is None or power == 0:
            return None
        mode = self._value(REG_MODE)
        if mode is None:
            return None
        label = VALUE_TO_MODE.get(mode)
        return label if label in MODE_PRESET_OPTIONS else None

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

    async def async_set_fan_mode(self, fan_mode: str) -> None:
        if fan_mode in FAN_TO_VALUE:
            await self.coordinator.async_write(REG_FAN_SPEED, FAN_TO_VALUE[fan_mode])

    async def async_set_preset_mode(self, preset_mode: str) -> None:
        """切换预设：选任一预设即写模式并开机（写 REG_MODE 1/2/4/5/6）。"""
        value = MODE_TO_VALUE.get(preset_mode)
        if value is None or preset_mode not in MODE_PRESET_OPTIONS:
            return
        await _write_mode_and_power(self.coordinator, value)

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        """关 / 制热 / 制冷 / 通风。

        - 关  ：只写电源 0，保留模式寄存器（下次开机回到原模式）
        - 其余：写对应的 REG_MODE（1/2/3）再开机

        AUTO / HEAT_COOL / DRY 不在本设备的下拉里，但如果自动化或语音助手
        直接调，按「保持当前模式上电」处理，不报错也不乱改模式。
        """
        if hvac_mode == HVACMode.OFF:
            await self.coordinator.async_write(REG_POWER, 0)
            return

        label = {
            HVACMode.HEAT: HVAC_LABEL_HEAT,
            HVACMode.COOL: HVAC_LABEL_COOL,
            HVACMode.FAN_ONLY: HVAC_LABEL_FAN,
        }.get(hvac_mode)
        if label is None:
            # 非本设备的枚举值：只上电，不动模式寄存器
            await self.coordinator.async_write(REG_POWER, 1)
            return

        value = _HVAC_LABEL_TO_VALUE.get(label)
        if value is None:
            return
        await _write_mode_and_power(self.coordinator, value)

    async def async_turn_on(self) -> None:
        await self.coordinator.async_write(REG_POWER, 1)

    async def async_turn_off(self) -> None:
        await self.coordinator.async_write(REG_POWER, 0)
