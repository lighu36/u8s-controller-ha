"""完整加载集成所有模块，捕获导入期错误。

为什么需要这个
--------------
"无法控制"最常见的根因不是逻辑写错，而是某个平台模块在 import 阶段就抛异常，
HA 只会记一条 "Platform u8s_controller.climate not found" 然后该平台所有实体
全部消失 —— 用户看到的就是"完全不能控制"。

``py_compile`` 只检查语法，不执行 import，抓不到这类问题。
这里用比单测更完整的 homeassistant 桩，把 6 个平台模块全部 import 一遍。
"""

from __future__ import annotations

import importlib
import sys
import types
from dataclasses import dataclass, field
from pathlib import Path

import pytest

COMPONENT_DIR = Path(__file__).resolve().parents[1] / "custom_components" / "u8s_controller"


def _mkmod(name: str, **attrs):
    mod = sys.modules.get(name)
    if mod is None:
        mod = types.ModuleType(name)
        sys.modules[name] = mod
    for k, v in attrs.items():
        setattr(mod, k, v)
    return mod


@pytest.fixture(scope="module")
def full_ha_stub():
    """装一套足够让所有平台模块 import 成功的 homeassistant 桩。"""
    # ---- homeassistant 基础 ----
    _mkmod("homeassistant")
    _mkmod("homeassistant.core", HomeAssistant=object, Event=object, callback=lambda f: f)
    _mkmod(
        "homeassistant.const",
        CONF_HOST="host",
        CONF_PORT="port",
        ATTR_TEMPERATURE="temperature",
        PERCENTAGE="%",
        EVENT_HOMEASSISTANT_STARTED="homeassistant_started",
        EVENT_HOMEASSISTANT_STOP="homeassistant_stop",
    )
    _mkmod("homeassistant.exceptions", HomeAssistantError=type("HomeAssistantError", (Exception,), {}))

    class _UnitOfTemperature:
        CELSIUS = "°C"

    _mkmod("homeassistant.const").UnitOfTemperature = _UnitOfTemperature

    # ---- config_entries ----
    class _ConfigEntry:
        entry_id = "x"
        data: dict = {}
        title = "t"

    class _ConfigFlow:
        def __init_subclass__(cls, *, domain=None, **kw):
            super().__init_subclass__(**kw)

        def __init__(self, *a, **kw):
            self.hass = None

    _mkmod(
        "homeassistant.config_entries",
        ConfigEntry=_ConfigEntry,
        ConfigFlow=_ConfigFlow,
        ConfigFlowResult=dict,
        OptionsFlow=object,
    )

    # ---- helpers ----
    _mkmod("homeassistant.helpers")
    _mkmod(
        "homeassistant.helpers.config_validation",
        string=str,
        port=int,
        ensure_list=lambda x: x if isinstance(x, list) else [x],
    )
    _mkmod("homeassistant.helpers.typing", ConfigType=dict)
    _mkmod(
        "homeassistant.helpers.device_registry",
        DeviceInfo=lambda **kw: dict(kw),
    )
    _mkmod("homeassistant.helpers.entity_platform", AddEntitiesCallback=object)
    _mkmod("homeassistant.helpers.entity", Entity=object)

    class _DUC:
        def __init__(self, *a, **kw):
            self.data = None
            self.hass = a[0] if a else None

        def __class_getitem__(cls, item):
            return cls

        def async_set_updated_data(self, data):
            self.data = data

        async def async_refresh(self):
            return None

        async def async_request_refresh(self):
            return None

        async def async_config_entry_first_refresh(self):
            return None

    class _CE:
        def __init__(self, coordinator=None):
            self.coordinator = coordinator

        def __class_getitem__(cls, item):
            return cls

    class _UF(Exception):
        pass

    _mkmod(
        "homeassistant.helpers.update_coordinator",
        DataUpdateCoordinator=_DUC,
        CoordinatorEntity=_CE,
        UpdateFailed=_UF,
    )
    _mkmod("homeassistant.loader", async_get_integration=lambda *a, **kw: None)

    # ---- components ----
    _mkmod("homeassistant.components")
    sys.modules["homeassistant.components"].__path__ = []

    class _HVACMode:
        OFF = "off"
        HEAT = "heat"
        COOL = "cool"
        HEAT_COOL = "heat_cool"
        AUTO = "auto"
        DRY = "dry"
        FAN_ONLY = "fan_only"

    class _HVACAction:
        OFF = "off"
        HEATING = "heating"
        COOLING = "cooling"
        FAN = "fan"
        IDLE = "idle"
        DRYING = "drying"
        PREHEATING = "preheating"
        DEFROSTING = "defrosting"

    class _Feature:
        TARGET_TEMPERATURE = 1
        TARGET_TEMPERATURE_RANGE = 2
        TARGET_HUMIDITY = 4
        FAN_MODE = 8
        PRESET_MODE = 16
        SWING_MODE = 32
        SWING_HORIZONTAL_MODE = 64
        AUX_HEAT = 128
        TURN_ON = 256
        TURN_OFF = 512

    class _ClimateEntity:
        _attr_has_entity_name = False
        _attr_name = None
        _attr_min_temp = 7
        _attr_max_temp = 35
        _attr_target_temperature_step = 0.1
        _attr_temperature_unit = "°C"
        _attr_native_temperature_unit = "°C"
        _attr_hvac_modes: list = []
        _attr_fan_modes: list = []
        _attr_preset_modes: list = []
        _attr_supported_features = 0

        def __init__(self, *a, **kw):
            pass

        @property
        def min_temp(self):
            return self._attr_min_temp

        @property
        def max_temp(self):
            return self._attr_max_temp

        @property
        def precision(self):
            return 1.0

    _mkmod(
        "homeassistant.components.climate",
        ClimateEntity=_ClimateEntity,
        ClimateEntityFeature=_Feature,
        HVACMode=_HVACMode,
        HVACAction=_HVACAction,
    )

    class _SelectEntity:
        _attr_options: list = []
        _attr_current_option = None
        _attr_has_entity_name = False
        _attr_name = None

        def __init__(self, *a, **kw):
            pass

    @dataclass(frozen=True)
    class _SelectEntityDescription:
        # HA 的这些 Description 都是 dataclass，子类用 @dataclass 继承字段。
        # 桩必须是 dataclass，否则子类声明的 key/name/reg 等字段无法继承，
        # 会误报 "__init__() got an unexpected keyword argument"。
        key: str = ""
        name: str | None = None
        translation_key: str | None = None
        icon: str | None = None
        device_class: object = None
        state_class: object = None
        native_unit_of_measurement: object = None
        native_min_value: float = 0
        native_max_value: float = 100
        native_step: float = 1
        suggested_display_precision: int | None = None
        options: list = field(default_factory=list)

    _mkmod(
        "homeassistant.components.select",
        SelectEntity=_SelectEntity,
        SelectEntityDescription=_SelectEntityDescription,
    )

    class _NumberEntity:
        _attr_native_value = None
        _attr_has_entity_name = False
        _attr_name = None

        def __init__(self, *a, **kw):
            pass

    @dataclass(frozen=True)
    class _NumberEntityDescription:
        # HA 的这些 Description 都是 dataclass，子类用 @dataclass 继承字段。
        # 桩必须是 dataclass，否则子类声明的 key/name/reg 等字段无法继承，
        # 会误报 "__init__() got an unexpected keyword argument"。
        key: str = ""
        name: str | None = None
        translation_key: str | None = None
        icon: str | None = None
        device_class: object = None
        state_class: object = None
        native_unit_of_measurement: object = None
        native_min_value: float = 0
        native_max_value: float = 100
        native_step: float = 1
        suggested_display_precision: int | None = None
        options: list = field(default_factory=list)

    _mkmod(
        "homeassistant.components.number",
        NumberEntity=_NumberEntity,
        NumberEntityDescription=_NumberEntityDescription,
    )

    class _SwitchEntity:
        _attr_is_on = False
        _attr_has_entity_name = False
        _attr_name = None

        def __init__(self, *a, **kw):
            pass

    @dataclass(frozen=True)
    class _SwitchEntityDescription:
        # HA 的这些 Description 都是 dataclass，子类用 @dataclass 继承字段。
        # 桩必须是 dataclass，否则子类声明的 key/name/reg 等字段无法继承，
        # 会误报 "__init__() got an unexpected keyword argument"。
        key: str = ""
        name: str | None = None
        translation_key: str | None = None
        icon: str | None = None
        device_class: object = None
        state_class: object = None
        native_unit_of_measurement: object = None
        native_min_value: float = 0
        native_max_value: float = 100
        native_step: float = 1
        suggested_display_precision: int | None = None
        options: list = field(default_factory=list)

    _mkmod(
        "homeassistant.components.switch",
        SwitchEntity=_SwitchEntity,
        SwitchEntityDescription=_SwitchEntityDescription,
    )

    class _SensorEntity:
        _attr_has_entity_name = False
        _attr_name = None

        def __init__(self, *a, **kw):
            pass

    @dataclass(frozen=True)
    class _SensorEntityDescription:
        # HA 的这些 Description 都是 dataclass，子类用 @dataclass 继承字段。
        # 桩必须是 dataclass，否则子类声明的 key/name/reg 等字段无法继承，
        # 会误报 "__init__() got an unexpected keyword argument"。
        key: str = ""
        name: str | None = None
        translation_key: str | None = None
        icon: str | None = None
        device_class: object = None
        state_class: object = None
        native_unit_of_measurement: object = None
        native_min_value: float = 0
        native_max_value: float = 100
        native_step: float = 1
        suggested_display_precision: int | None = None
        options: list = field(default_factory=list)

    class _SensorDeviceClass:
        TEMPERATURE = "temperature"
        HUMIDITY = "humidity"
        POWER = "power"
        VOLTAGE = "voltage"
        CURRENT = "current"
        ENERGY = "energy"
        SIGNAL_STRENGTH = "signal_strength"

    class _SensorStateClass:
        MEASUREMENT = "measurement"
        TOTAL = "total"
        TOTAL_INCREASING = "total_increasing"

    _mkmod(
        "homeassistant.components.sensor",
        SensorEntity=_SensorEntity,
        SensorEntityDescription=_SensorEntityDescription,
        SensorDeviceClass=_SensorDeviceClass,
        SensorStateClass=_SensorStateClass,
    )

    class _BinarySensorEntity:
        _attr_has_entity_name = False
        _attr_name = None

        def __init__(self, *a, **kw):
            pass

    @dataclass(frozen=True)
    class _BinarySensorEntityDescription:
        # HA 的这些 Description 都是 dataclass，子类用 @dataclass 继承字段。
        # 桩必须是 dataclass，否则子类声明的 key/name/reg 等字段无法继承，
        # 会误报 "__init__() got an unexpected keyword argument"。
        key: str = ""
        name: str | None = None
        translation_key: str | None = None
        icon: str | None = None
        device_class: object = None
        state_class: object = None
        native_unit_of_measurement: object = None
        native_min_value: float = 0
        native_max_value: float = 100
        native_step: float = 1
        suggested_display_precision: int | None = None
        options: list = field(default_factory=list)

    class _BinarySensorDeviceClass:
        RUNNING = "running"
        PROBLEM = "problem"
        DOOR = "door"
        WINDOW = "window"
        HEAT = "heat"
        COLD = "cold"
        POWER = "power"
        CONNECTIVITY = "connectivity"
        MOISTURE = "moisture"
        OCCUPANCY = "occupancy"
        OPENING = "opening"
        TAMPER = "tamper"
        UPDATE = "update"

    _mkmod(
        "homeassistant.components.binary_sensor",
        BinarySensorEntity=_BinarySensorEntity,
        BinarySensorEntityDescription=_BinarySensorEntityDescription,
        BinarySensorDeviceClass=_BinarySensorDeviceClass,
    )

    _mkmod(
        "homeassistant.components.http",
        StaticPathConfig=lambda url, path, cache: (url, path, cache),
    )

    yield


@pytest.mark.parametrize(
    "module",
    [
        "u8s_controller.const",
        "u8s_controller.coordinator",
        "u8s_controller.climate",
        "u8s_controller.select",
        "u8s_controller.switch",
        "u8s_controller.sensor",
        "u8s_controller.binary_sensor",
        "u8s_controller.number",
        "u8s_controller.config_flow",
    ],
)
def test_platform_module_imports(full_ha_stub, module) -> None:
    """每个平台模块都必须能干净地 import —— 否则该平台实体全部消失。"""
    sys.modules.pop(module, None)
    mod = importlib.import_module(module)
    assert mod is not None


def test_entity_classes_expose_required_attrs(full_ha_stub) -> None:
    """实体类必须把 HA 必需的属性都声明出来，缺一个平台就加载失败。"""
    sys.modules.pop("u8s_controller.climate", None)
    climate = importlib.import_module("u8s_controller.climate")

    cls = climate.U8Climate
    # HA 会用这些属性构建实体的 capability
    assert cls._attr_hvac_modes, "hvac_modes 不能为空"
    assert cls._attr_preset_modes, "preset_modes 不能为空"
    assert cls._attr_fan_modes, "fan_modes 不能为空"
    assert cls._attr_supported_features, "supported_features 不能为 0"
    assert cls._attr_min_temp < cls._attr_max_temp


def test_preset_labels_match_const_and_climate(full_ha_stub) -> None:
    """const、climate 两处的模式名必须完全一致，否则官方卡片选不中。

    v1.11.0 起不再有自定义卡片，校验对象改为 climate 实体的
    hvac_modes / preset_modes 属性。
    """
    sys.modules.pop("u8s_controller.const", None)
    const = importlib.import_module("u8s_controller.const")
    sys.modules.pop("u8s_controller.climate", None)
    climate = importlib.import_module("u8s_controller.climate")

    # 预设文案必须与 const 完全一致（含顺序）
    assert climate.U8Climate._attr_preset_modes == list(const.MODE_PRESET_OPTIONS)

    # 每个预设必须同时出现在 MODE_UI_OPTIONS 和 MODE_TO_VALUE 里
    for preset in const.MODE_PRESET_OPTIONS:
        assert preset in const.MODE_UI_OPTIONS
        assert preset in const.MODE_TO_VALUE

    # 关 / 通风 不能出现在预设里（它们属于 hvac 那一层）
    for label in (const.HVAC_LABEL_OFF, const.HVAC_LABEL_FAN):
        assert label not in const.MODE_PRESET_OPTIONS
