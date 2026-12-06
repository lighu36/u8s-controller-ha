"""配置流回归测试：扫描健壮性、重新配置唯一性、manifest 依赖边界。

这些 bug 都不是语法错误，而是在特定场景下才炸，所以必须用测试钉住：

1. 网关连不上和「总线上没设备」必须给出不同错误码；
2. 重新配置时不改 485 地址不能被判成「设备已添加」（会 abort 掉自己）；
3. 扫描要复用一条连接，不能给 16 个地址各建一条 TCP；
4. 扫描中途网关掉线要立刻停，不能让用户干等 16 次超时；
5. 选模式要「先写模式再开机」，否则会先按旧模式启动一下。
"""

from __future__ import annotations

import asyncio
import importlib
from typing import Any

from u8s_controller import const


def _flow():
    return importlib.import_module("u8s_controller.config_flow")


# ----------------------------------------------------------------------
# 网关可达性区分
# ----------------------------------------------------------------------
def test_scan_reports_gateway_ok_when_bus_silent(monkeypatch) -> None:
    flow = _flow()

    class _C:
        def __init__(self, *a, **kw) -> None:
            pass

        def check_gateway(self, timeout: float = 1.0) -> bool:
            return True

        def scan_slaves_shared(self, start, end, timeout, address=1) -> list[int]:
            return []

        def probe_slave(self, address: int, slave: int, timeout: float) -> bool:
            return False

        def close(self) -> None:
            pass

    monkeypatch.setattr(flow, "U8ModbusClient", _C)
    found, offset, gateway_ok = flow.U8ConfigFlow._scan_bus("h", 502)
    assert (found, offset, gateway_ok) == ([], const.DEFAULT_REGISTER_OFFSET, True)


def test_scan_stops_immediately_when_gateway_drops_midway(monkeypatch) -> None:
    """扫描途中网关掉线：必须立刻返回，而不是把 16 个地址都超时一遍。"""
    flow = _flow()
    calls: list[int] = []

    class _C:
        def __init__(self, *a, **kw) -> None:
            self._probe_unreachable = False

        def check_gateway(self, timeout: float = 1.0) -> bool:
            return True

        def scan_slaves_shared(self, start, end, timeout, address=1) -> list[int]:
            # 模拟扫描到一半网关掉线：返回空并标记不可达
            calls.append(start)
            self._probe_unreachable = True
            return []

        def probe_slave(self, address: int, slave: int, timeout: float) -> bool:
            calls.append(slave)
            return False

        def close(self) -> None:
            pass

    monkeypatch.setattr(flow, "U8ModbusClient", _C)
    found, _offset, gateway_ok = flow.U8ConfigFlow._scan_bus("h", 502)
    assert found == []
    assert gateway_ok is False
    # 扫描中途掉线时只调用一次扫描（不会把 16 个地址逐个超时一遍）
    assert calls == [const.SLAVE_SCAN_START]


def test_probe_connection_is_reused_within_one_scan(monkeypatch) -> None:
    """16 个地址必须共用一条探测连接，否则串口服务器会被建连抖动打挂。"""
    flow = _flow()
    created: list[object] = []

    class _C:
        def __init__(self, *a, **kw) -> None:
            created.append(self)
            self.probed = 0

        def check_gateway(self, timeout: float = 1.0) -> bool:
            return True

        def scan_slaves_shared(self, start, end, timeout, address=1) -> list[int]:
            self.probed += 1
            return []

        def probe_slave(self, address: int, slave: int, timeout: float) -> bool:
            self.probed += 1
            return False

        def close(self) -> None:
            pass

    monkeypatch.setattr(flow, "U8ModbusClient", _C)
    flow.U8ConfigFlow._scan_bus("h", 502)
    # 整个扫描只用一条客户端（不再按 offset 各建一条）
    assert len(created) == 1
    # 整轮扫描只调用一次（共享连接上裸帧扫描），不再逐地址各探两套映射
    assert created[0].probed == 1


# ----------------------------------------------------------------------
# 重新配置：不能把自己判成重复
# ----------------------------------------------------------------------
class _Entry:
    def __init__(self, entry_id: str = "me") -> None:
        self.entry_id = entry_id
        self.data: dict[str, Any] = {
            const.CONF_HOST: "192.168.3.10",
            const.CONF_PORT: 502,
            const.CONF_SLAVE: 3,
            const.CONF_NAME: "老名字",
            const.CONF_SCAN_INTERVAL: 30,
            const.CONF_REGISTER_OFFSET: -1,
        }
        self.unique_id = "192.168.3.10:3"


class _FakeHass:
    """最小 hass：把 executor 调用直接同步执行。"""

    async def async_add_executor_job(self, func, *args):
        return func(*args)


def _make_flow(entry: _Entry, existing_entry: object | None):
    flow = _flow().U8ConfigFlow()
    flow.hass = _FakeHass()
    flow._entries = []
    flow._get_reconfigure_entry = lambda: entry  # type: ignore[method-assign]
    flow._unique_id_entry = existing_entry  # type: ignore[attr-defined]
    return flow


def test_reconfigure_keeps_same_slave(monkeypatch) -> None:
    """不改 485 地址时，unique_id 指向自己，不能被当成「已添加」。"""
    flow_mod = _flow()
    entry = _Entry()
    flow = _make_flow(entry, existing_entry=entry)

    monkeypatch.setattr(
        flow_mod.U8ConfigFlow, "_try_connect", staticmethod(lambda *a: True)
    )
    result = asyncio.run(
        flow.async_step_reconfigure(
            {
                const.CONF_HOST: "192.168.3.10",
                const.CONF_PORT: 502,
                const.CONF_SLAVE: 3,
                const.CONF_NAME: "新名字",
                const.CONF_SCAN_INTERVAL: 60,
            }
        )
    )
    assert result["reason"] == "reconfigure_successful"
    assert result["data"][const.CONF_NAME] == "新名字"
    # 原有字段不能被抹掉
    assert result["data"][const.CONF_REGISTER_OFFSET] == -1


def test_reconfigure_aborts_when_slave_taken_by_other_entry(monkeypatch) -> None:
    flow_mod = _flow()
    entry = _Entry()
    other = _Entry(entry_id="someone-else")
    flow = _make_flow(entry, existing_entry=other)

    monkeypatch.setattr(
        flow_mod.U8ConfigFlow, "_try_connect", staticmethod(lambda *a: True)
    )
    result = asyncio.run(
        flow.async_step_reconfigure(
            {
                const.CONF_HOST: "192.168.3.10",
                const.CONF_PORT: 502,
                const.CONF_SLAVE: 3,
            }
        )
    )
    assert result["type"] == "abort"
    assert result["reason"] == "already_configured"


# ----------------------------------------------------------------------
# 选模式的写入顺序
# ----------------------------------------------------------------------
def _climate():
    return importlib.import_module("u8s_controller.climate")


class _FakeCoordinator:
    def __init__(self, data: dict[int, int]) -> None:
        self.data = data
        self.device_name = "测试"
        self.writes: list[tuple[int, int]] = []
        self.many: list[dict[int, int]] = []
        self.blocks: list[tuple[int, list[int]]] = []

    async def async_write(self, reg: int, value: int, refresh: bool = True) -> None:
        self.writes.append((reg, value))

    async def async_write_many(self, values: dict[int, int]) -> None:
        self.many.append(dict(values))

    async def async_write_block(
        self, start_reg: int, values: list[int], fallback=None
    ) -> None:
        self.blocks.append((start_reg, list(values)))
        self.many.append({start_reg + i: v for i, v in enumerate(values)})


class _FakeEntry:
    entry_id = "e"


def test_set_preset_writes_mode_and_power_in_one_frame() -> None:
    """电源与模式必须一次（FC16）写入，不要分两次往返。

    分两次写会多花一个 485 往返，用户点完要等更久；
    而且中间会出现「电源已开、模式还是旧的」的短暂错态。
    """
    coord = _FakeCoordinator({const.REG_POWER: 0, const.REG_MODE: const.MODE_HEAT})
    entity = _climate().U8Climate(coord, _FakeEntry())
    asyncio.run(entity.async_set_preset_mode("地冷+制冷"))
    # 一次合并写：[电源, 模式]，起始寄存器是 REG_POWER
    assert coord.blocks == [(const.REG_POWER, [1, const.MODE_COOL_FLOOR])]
    # 没有退化成逐个写
    assert coord.writes == []


def test_set_hvac_heat_writes_mode_and_power_in_one_frame() -> None:
    """模式层同理：一次写入电源 + 模式。"""
    from homeassistant.components.climate import HVACMode

    coord = _FakeCoordinator({const.REG_POWER: 0, const.REG_MODE: const.MODE_COOL})
    entity = _climate().U8Climate(coord, _FakeEntry())
    asyncio.run(entity.async_set_hvac_mode(HVACMode.HEAT))
    assert coord.blocks == [(const.REG_POWER, [1, const.MODE_HEAT])]
    assert coord.writes == []


# ----------------------------------------------------------------------
# manifest 依赖声明
# ----------------------------------------------------------------------
def test_manifest_does_not_depend_on_http_or_lovelace() -> None:
    """v1.11.0 起不再托管自定义卡片，也就不能再依赖 http / lovelace。

    这两个依赖一旦写进 manifest，用户没启用 lovelace（或用 YAML 模式）时
    整个集成会加载失败，代价远大于收益。
    """
    import json
    from pathlib import Path

    manifest = json.loads(
        (
            Path(__file__).resolve().parents[1]
            / "custom_components"
            / "u8s_controller"
            / "manifest.json"
        ).read_text("utf-8")
    )
    assert "http" not in manifest.get("dependencies", [])
    assert "lovelace" not in manifest.get("after_dependencies", [])
