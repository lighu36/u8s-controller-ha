"""pytest 公共配置：为纯逻辑测试提供最小化的 homeassistant 桩。

本仓库的测试不依赖完整 Home Assistant 运行时，只验证寄存器映射、实体读写
行为与配置流扫描逻辑，因此在这里注入最小可用的模块桩。

桩只实现被测试代码真正用到的接口；如果某个模块新增了对 HA 的依赖，
这里会直接报 ImportError，提醒补桩 —— 比悄悄跳过测试更安全。
"""

from __future__ import annotations

import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COMPONENT_DIR = ROOT / "custom_components" / "u8s_controller"


def _mkmod(name: str, **attrs: object) -> types.ModuleType:
    module = types.ModuleType(name)
    module.__dict__.update(attrs)
    sys.modules[name] = module
    return module


def _install_homeassistant_stub() -> None:
    if "homeassistant" in sys.modules:
        return

    ha = _mkmod("homeassistant")
    ha.__path__ = []  # type: ignore[attr-defined]

    # ---- core / exceptions ----
    _mkmod("homeassistant.core", HomeAssistant=object, callback=lambda f: f)
    _mkmod("homeassistant.exceptions", HomeAssistantError=Exception)

    # ---- const ----
    _mkmod(
        "homeassistant.const",
        CONF_HOST="host",
        CONF_PORT="port",
        ATTR_TEMPERATURE="temperature",
        UnitOfTemperature=type("UnitOfTemperature", (), {"CELSIUS": "°C"}),
        EVENT_HOMEASSISTANT_STOP="homeassistant_stop",
        EVENT_HOMEASSISTANT_STARTED="homeassistant_started",
        PERCENTAGE="%",
    )

    # ---- config_entries ----
    class ConfigFlow:
        VERSION = 1

        def __init_subclass__(cls, *, domain: str | None = None, **kwargs: object) -> None:
            super().__init_subclass__(**kwargs)
            if domain is not None:
                cls.domain = domain

        def __init__(self) -> None:
            self._entries: list[object] = []

        def _async_current_entries(self) -> list[object]:
            return self._entries

        async def async_set_unique_id(
            self, unique_id: str, *, raise_on_progress: bool = True
        ):
            self.unique_id = unique_id
            return self._unique_id_entry

        _unique_id_entry = None

        def async_abort(self, *, reason: str, **kwargs):
            return {"type": "abort", "reason": reason, **kwargs}

        def _abort_if_unique_id_configured(self, updates=None) -> None:
            return None

        def _get_reconfigure_entry(self):
            raise RuntimeError("stub: 未在测试中使用")

        def async_update_reload_and_abort(self, entry, **kwargs):
            return {"type": "abort", "reason": "reconfigure_successful", **kwargs}

        def async_create_entry(self, *, title: str, data: dict):
            return {"type": "create_entry", "title": title, "data": data}

        def async_show_form(self, **kwargs):
            return {"type": "form", **kwargs}

    _mkmod(
        "homeassistant.config_entries",
        ConfigFlow=ConfigFlow,
        ConfigFlowResult=dict,
        ConfigEntry=object,
    )

    # ---- helpers ----
    helpers = _mkmod("homeassistant.helpers")
    helpers.__path__ = []  # type: ignore[attr-defined]

    def _cv_string(value):
        return str(value)

    def _cv_multi_select(options):
        """cv.multi_select 的最小实现：只接受 options 里的键，返回 list。"""
        allowed = set(options)

        def _validator(value):
            if isinstance(value, (list, tuple, set)):
                picked = list(value)
            else:
                picked = [value]
            for item in picked:
                if item not in allowed:
                    raise vol.Invalid(f"{item} is not a valid option")
            return picked

        return _validator

    config_validation = _mkmod(
        "homeassistant.helpers.config_validation",
        string=_cv_string,
        ensure_list=lambda v: v if isinstance(v, list) else [v],
        multi_select=_cv_multi_select,
    )

    coordinator_mod = _mkmod("homeassistant.helpers.update_coordinator")

    class DataUpdateCoordinator:
        def __init__(self, *args: object, **kwargs: object) -> None:
            # 真实 HA 的签名是 (hass, logger, *, name, update_interval=...)，
            # hass 是第一个位置参数，所以这里要能接位置参数。
            self.data = None
            self.hass = args[0] if args else kwargs.get("hass")
            # 记录乐观更新与校对刷新，供测试断言
            self.updated_data_calls: list = []
            self.refresh_calls = 0

        def __class_getitem__(cls, item: object) -> type:
            return cls

        def async_set_updated_data(self, data) -> None:
            """乐观更新入口：真实 HA 会同时更新 data 并通知监听者。"""
            self.data = data
            self.updated_data_calls.append(data)

        async def async_refresh(self) -> None:
            self.refresh_calls += 1
            return None

        async def async_request_refresh(self) -> None:
            return None

    class CoordinatorEntity:
        def __init__(self, coordinator) -> None:
            self.coordinator = coordinator

        def __class_getitem__(cls, item: object) -> type:
            return cls

    class UpdateFailed(Exception):
        pass

    coordinator_mod.DataUpdateCoordinator = DataUpdateCoordinator
    coordinator_mod.CoordinatorEntity = CoordinatorEntity
    coordinator_mod.UpdateFailed = UpdateFailed

    _mkmod(
        "homeassistant.helpers.device_registry",
        DeviceInfo=lambda **kwargs: dict(kwargs),
    )
    _mkmod(
        "homeassistant.helpers.entity_platform",
        AddEntitiesCallback=object,
    )
    _mkmod("homeassistant.helpers.typing", ConfigType=dict)

    # ---- components.climate ----
    climate_mod = _mkmod("homeassistant.components.climate")

    class HVACMode:
        OFF = "off"
        HEAT = "heat"
        COOL = "cool"
        FAN_ONLY = "fan_only"
        AUTO = "auto"

    class HVACAction:
        OFF = "off"
        HEATING = "heating"
        COOLING = "cooling"
        FAN = "fan"
        IDLE = "idle"
        DRYING = "drying"

    class ClimateEntityFeature:
        TARGET_TEMPERATURE = 1
        FAN_MODE = 2
        PRESET_MODE = 4
        TURN_ON = 8
        TURN_OFF = 16

    class ClimateEntity:
        # 真实 HA 的 ClimateEntity 用 _attr_min_temp/_attr_max_temp 暴露
        # min_temp/max_temp 属性；实体的 async_set_temperature 会读它们做钳制，
        # 桩里必须有，否则测试会误报 AttributeError。
        _attr_min_temp = 7
        _attr_max_temp = 35
        _attr_target_temperature_step = 0.1

        @property
        def min_temp(self):
            return self._attr_min_temp

        @property
        def max_temp(self):
            return self._attr_max_temp

    climate_mod.HVACMode = HVACMode
    climate_mod.HVACAction = HVACAction
    climate_mod.ClimateEntityFeature = ClimateEntityFeature
    climate_mod.ClimateEntity = ClimateEntity

    # ---- components.select ----
    select_mod = _mkmod("homeassistant.components.select")

    # 真实 HA 里 SelectEntityDescription 是 dataclass；子类会以 frozen dataclass
    # 继承它，因此这里必须同样是 dataclass，且所有字段都有默认值。
    from dataclasses import dataclass, field

    @dataclass(frozen=True, kw_only=True)
    class SelectEntityDescription:
        key: str = ""
        name: str = ""
        options: list[str] = field(default_factory=list)
        icon: str | None = None
        translation_key: str | None = None
        entity_registry_enabled_default: bool = True
        entity_registry_visible_default: bool = True

    class SelectEntity:
        pass

    select_mod.SelectEntity = SelectEntity
    select_mod.SelectEntityDescription = SelectEntityDescription

    # ---- components.number ----
    number_mod = _mkmod("homeassistant.components.number")

    @dataclass(frozen=True, kw_only=True)
    class NumberEntityDescription:
        key: str = ""
        name: str = ""
        icon: str | None = None
        translation_key: str | None = None
        device_class: object = None
        native_unit_of_measurement: object = None
        native_min_value: float = 0
        native_max_value: float = 100
        native_step: float = 1
        native_value: float | None = None
        mode: str | None = None
        entity_registry_enabled_default: bool = True
        entity_registry_visible_default: bool = True

    class NumberEntity:
        pass

    number_mod.NumberEntity = NumberEntity
    number_mod.NumberEntityDescription = NumberEntityDescription

    # ---- components.switch ----
    switch_mod = _mkmod("homeassistant.components.switch")

    @dataclass(frozen=True, kw_only=True)
    class SwitchEntityDescription:
        key: str = ""
        name: str = ""
        icon: str | None = None
        translation_key: str | None = None
        device_class: object = None
        entity_registry_enabled_default: bool = True
        entity_registry_visible_default: bool = True

    class SwitchEntity:
        pass

    switch_mod.SwitchEntity = SwitchEntity
    switch_mod.SwitchEntityDescription = SwitchEntityDescription

    # ---- components 命名空间 ----
    components = _mkmod("homeassistant.components")
    components.__path__ = []  # type: ignore[attr-defined]


def _install_package_proxy() -> None:
    """注册 u8s_controller 包代理，避免执行真实的 __init__.py（会拉起完整 HA）。"""
    if "u8s_controller" in sys.modules:
        return
    package = types.ModuleType("u8s_controller")
    package.__path__ = [str(COMPONENT_DIR)]  # type: ignore[attr-defined]
    sys.modules["u8s_controller"] = package


_install_homeassistant_stub()
_install_package_proxy()
