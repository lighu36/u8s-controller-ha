"""pytest 公共配置：为纯逻辑测试提供最小化的 homeassistant 桩。

本仓库的测试不依赖完整 Home Assistant 运行时，只验证寄存器映射与
pymodbus 参数兼容层，因此在这里注入最小可用的模块桩。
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

    _mkmod("homeassistant.core", HomeAssistant=object)
    _mkmod("homeassistant.exceptions", HomeAssistantError=Exception)

    helpers = _mkmod("homeassistant.helpers")
    helpers.__path__ = []  # type: ignore[attr-defined]

    coordinator_mod = _mkmod("homeassistant.helpers.update_coordinator")

    class DataUpdateCoordinator:
        def __init__(self, *args: object, **kwargs: object) -> None:
            pass

        def __class_getitem__(cls, item: object) -> type:
            return cls

    class UpdateFailed(Exception):
        pass

    coordinator_mod.DataUpdateCoordinator = DataUpdateCoordinator
    coordinator_mod.UpdateFailed = UpdateFailed


def _install_package_proxy() -> None:
    """注册 u8s_controller 包代理，避免执行真实的 __init__.py（会拉起完整 HA）。"""
    if "u8s_controller" in sys.modules:
        return
    package = types.ModuleType("u8s_controller")
    package.__path__ = [str(COMPONENT_DIR)]  # type: ignore[attr-defined]
    sys.modules["u8s_controller"] = package


_install_homeassistant_stub()
_install_package_proxy()
