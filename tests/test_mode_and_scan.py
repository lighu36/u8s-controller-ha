"""工作模式（climate preset）与 485 地址自动识别的测试。

覆盖核心不变量：
1. 模式 / 预设两层分工 —— hvac_mode 只负责「关 / 开 / 通风」，
   冷暖模式只由 preset 写入，两者不互相覆盖；
2. 扫描时能正确区分「有设备应答」与「无设备应答」，并自动判定寄存器映射。
"""

from __future__ import annotations

import asyncio

import pytest

from u8s_controller import const


# ----------------------------------------------------------------------
# 常量层面：preset 选项
# ----------------------------------------------------------------------
def test_preset_options_are_the_five_modes() -> None:
    """预设放全部冷暖模式，顺序按用户指定；「关 / 开 / 通风」不在这里。"""
    assert const.MODE_PRESET_OPTIONS == [
        "制热",
        "制冷",
        "地暖",
        "地暖+制热",
        "地冷+制冷",
    ]


def test_preset_options_are_unique() -> None:
    assert len(set(const.MODE_PRESET_OPTIONS)) == len(const.MODE_PRESET_OPTIONS)


def test_preset_options_all_map_to_registers() -> None:
    """每个预设都必须能映射到模式寄存器取值，否则选了没反应。"""
    for label in const.MODE_PRESET_OPTIONS:
        assert label in const.MODE_TO_VALUE


def test_hvac_labels_are_off_heat_cool_fan() -> None:
    """模式层四项，顺序按用户指定：关、制热、制冷、通风。"""
    assert const.HVAC_LABELS == ["关", "制热", "制冷", "通风"]


def test_mode_and_preset_overlap_only_on_heat_cool() -> None:
    """B2 方案：模式层与预设层只在「制热 / 制冷」上重叠。

    这两项写的是同一个寄存器值（1/2），不会冲突；重叠是为了让
    官方 thermostat 卡片的模式下拉文案准确（heat→制热、cool→制冷）。
    其余地板三种只能在预设里选。
    """
    overlap = set(const.HVAC_LABELS) & set(const.MODE_PRESET_OPTIONS)
    assert overlap == {"制热", "制冷"}


def test_preset_layer_covers_register_values_except_fan() -> None:
    """预设负责 REG_MODE 1/2/4/5/6（除通风 3 之外的全部）。"""
    values = {const.MODE_TO_VALUE[label] for label in const.MODE_PRESET_OPTIONS}
    assert values == {
        const.MODE_HEAT,
        const.MODE_COOL,
        const.MODE_FLOOR_HEAT,
        const.MODE_HEAT_FLOOR,
        const.MODE_COOL_FLOOR,
    }
    assert const.MODE_FAN not in values


def test_preset_covers_every_register_value_but_fan() -> None:
    """设备 6 种模式里，除通风外的 5 种都必须能从预设选到。"""
    all_values = set(const.MODE_TO_VALUE.values())
    preset_values = {const.MODE_TO_VALUE[label] for label in const.MODE_PRESET_OPTIONS}
    assert all_values - preset_values == {const.MODE_FAN}


def test_hvac_modes_are_standard_enum_only() -> None:
    """hvac_mode 只能用标准枚举值。

    HA 的 set_hvac_mode 服务用 Coerce(HVACMode) 校验，塞自定义中文值会直接报错，
    前端表现为「卡片不能控制」—— 这条测试就是防止再次踩坑。
    """
    climate = _load_climate()
    allowed = {"off", "heat", "cool", "auto", "dry", "fan_only", "heat_cool"}
    for mode in climate.U8Climate._attr_hvac_modes:
        assert str(mode) in allowed, f"非标准 hvac_mode: {mode}"


def test_scan_range_is_sane() -> None:
    assert const.SLAVE_SCAN_START >= 1
    assert const.SLAVE_SCAN_END <= 247
    assert const.SLAVE_SCAN_START < const.SLAVE_SCAN_END
    # 快速阶段必须够短，否则 16 个地址逐个超时会拖很久
    assert 0 < const.SLAVE_SCAN_FAST_TIMEOUT <= 0.5
    # 复查阶段必须长到覆盖网关卡死时间（空地址会卡 1~3 秒）
    assert const.SLAVE_SCAN_TIMEOUT >= 1.0
    # 相邻探测之间要有小间隔，避免网关串口缓冲被打爆
    assert 0 <= const.SLAVE_SCAN_GAP < 0.5


# ----------------------------------------------------------------------
# climate：hvac_mode 只管开关，preset 管模式
# ----------------------------------------------------------------------
def _load_climate():
    import importlib

    return importlib.import_module("u8s_controller.climate")


class _FakeCoordinator:
    """最小 coordinator：记录写入，data 由测试注入。"""

    def __init__(self, data: dict[int, int]) -> None:
        self.data = data
        self.device_name = "测试设备"
        self.writes: list[tuple[int, int]] = []
        self.many_writes: list[dict[int, int]] = []
        self.block_writes: list[tuple[int, list[int]]] = []

    async def async_write(self, reg: int, value: int, refresh: bool = True) -> None:
        self.writes.append((reg, value))

    async def async_write_many(self, values: dict[int, int]) -> None:
        self.many_writes.append(dict(values))

    async def async_write_block(
        self, start_reg: int, values: list[int], fallback=None
    ) -> None:
        """记录合并写；同时把 many_writes 也记一份，便于断言寄存器落点。"""
        self.block_writes.append((start_reg, list(values)))
        self.many_writes.append({start_reg + i: v for i, v in enumerate(values)})


class _FakeEntry:
    entry_id = "test_entry"


def _make_climate(data: dict[int, int]):
    climate = _load_climate()
    return climate.U8Climate(_FakeCoordinator(data), _FakeEntry())


def test_climate_hvac_modes_are_off_heat_cool_fan() -> None:
    """模式下拉就是「关 / 制热 / 制冷 / 通风」四项。"""
    climate = _load_climate()
    assert climate.U8Climate._attr_hvac_modes == [
        climate.HVACMode.OFF,
        climate.HVACMode.HEAT,
        climate.HVACMode.COOL,
        climate.HVACMode.FAN_ONLY,
    ]


def test_climate_exposes_preset_feature() -> None:
    climate = _load_climate()
    features = climate.U8Climate._attr_supported_features
    assert features & climate.ClimateEntityFeature.PRESET_MODE


def test_climate_preset_modes_match_const() -> None:
    climate = _load_climate()
    assert climate.U8Climate._attr_preset_modes == const.MODE_PRESET_OPTIONS


def test_climate_hvac_action_mapping_covers_all_modes() -> None:
    """每个工作模式都要有对应的 action，否则图标会停在 idle。"""
    climate = _load_climate()
    assert set(climate._MODE_TO_ACTION) == set(const.MODE_TO_VALUE.values())


def test_hvac_mode_off_when_power_zero() -> None:
    climate = _load_climate()
    entity = _make_climate({const.REG_POWER: 0, const.REG_MODE: const.MODE_HEAT_FLOOR})
    assert entity.hvac_mode == climate.HVACMode.OFF


def test_hvac_mode_follows_heat_cool_direction() -> None:
    """模式层按冷热归属：1/4/5 → 制热，2/6 → 制冷，3 → 通风。"""
    climate = _load_climate()
    expected = {
        const.MODE_HEAT: climate.HVACMode.HEAT,
        const.MODE_COOL: climate.HVACMode.COOL,
        const.MODE_FAN: climate.HVACMode.FAN_ONLY,
        const.MODE_FLOOR_HEAT: climate.HVACMode.HEAT,
        const.MODE_HEAT_FLOOR: climate.HVACMode.HEAT,
        const.MODE_COOL_FLOOR: climate.HVACMode.COOL,
    }
    for mode, want in expected.items():
        entity = _make_climate({const.REG_POWER: 1, const.REG_MODE: mode})
        assert entity.hvac_mode == want, f"模式 {mode} 应上报 {want}"


def test_hvac_mode_fan_only_when_mode_is_fan() -> None:
    """模式寄存器是通风时，「模式」显示为通风。"""
    climate = _load_climate()
    entity = _make_climate({const.REG_POWER: 1, const.REG_MODE: const.MODE_FAN})
    assert entity.hvac_mode == climate.HVACMode.FAN_ONLY


def test_preset_mode_reflects_register() -> None:
    entity = _make_climate({const.REG_POWER: 1, const.REG_MODE: const.MODE_COOL_FLOOR})
    assert entity.preset_mode == "地冷+制冷"


def test_preset_mode_floor_heat() -> None:
    entity = _make_climate({const.REG_POWER: 1, const.REG_MODE: const.MODE_FLOOR_HEAT})
    assert entity.preset_mode == "地暖"


def test_preset_mode_heat_floor() -> None:
    entity = _make_climate({const.REG_POWER: 1, const.REG_MODE: const.MODE_HEAT_FLOOR})
    assert entity.preset_mode == "地暖+制热"


def test_preset_mode_none_when_power_zero() -> None:
    """关机时没有「当前预设」：返回 None，下拉留空。"""
    entity = _make_climate({const.REG_POWER: 0, const.REG_MODE: const.MODE_HEAT_FLOOR})
    assert entity.preset_mode is None


def test_preset_mode_reflects_base_modes() -> None:
    """制热/制冷现在也是预设，必须正确回显。"""
    entity = _make_climate({const.REG_POWER: 1, const.REG_MODE: const.MODE_HEAT})
    assert entity.preset_mode == "制热"
    entity = _make_climate({const.REG_POWER: 1, const.REG_MODE: const.MODE_COOL})
    assert entity.preset_mode == "制冷"


def test_preset_mode_none_for_fan() -> None:
    """通风属于模式层，不属于预设，返回 None。"""
    entity = _make_climate({const.REG_POWER: 1, const.REG_MODE: const.MODE_FAN})
    assert entity.preset_mode is None


def test_preset_mode_none_without_data() -> None:
    entity = _make_climate({})
    assert entity.preset_mode is None


def test_set_preset_writes_power_and_mode_together() -> None:
    """选预设必须一并开机，且只走 async_write_many（一次刷新）。"""
    entity = _make_climate({const.REG_POWER: 0, const.REG_MODE: const.MODE_HEAT})
    asyncio.run(entity.async_set_preset_mode("地暖+制热"))
    coordinator = entity.coordinator
    assert coordinator.many_writes == [
        {const.REG_POWER: 1, const.REG_MODE: const.MODE_HEAT_FLOOR}
    ]
    assert coordinator.writes == []


def test_set_preset_rejects_off_and_fan_labels() -> None:
    """「关 / 通风」不是预设，传进来必须被忽略。"""
    for label in (const.HVAC_LABEL_OFF, const.HVAC_LABEL_FAN):
        entity = _make_climate({const.REG_POWER: 1, const.REG_MODE: const.MODE_COOL_FLOOR})
        asyncio.run(entity.async_set_preset_mode(label))
        coordinator = entity.coordinator
        assert coordinator.writes == []
        assert coordinator.many_writes == []


def test_set_preset_ignores_unknown_value() -> None:
    entity = _make_climate({const.REG_POWER: 1, const.REG_MODE: const.MODE_HEAT})
    asyncio.run(entity.async_set_preset_mode("不存在的模式"))
    coordinator = entity.coordinator
    assert coordinator.writes == []
    assert coordinator.many_writes == []


def test_set_hvac_mode_off_never_touches_mode_register() -> None:
    """关机只写电源。这是「点制热丢地暖」问题的根因，必须守住。"""
    climate = _load_climate()
    entity = _make_climate({const.REG_POWER: 1, const.REG_MODE: const.MODE_HEAT_FLOOR})
    asyncio.run(entity.async_set_hvac_mode(climate.HVACMode.OFF))
    coordinator = entity.coordinator
    assert coordinator.writes == [(const.REG_POWER, 0)]
    assert coordinator.many_writes == []


def test_set_hvac_mode_auto_only_writes_power() -> None:
    """「开」只写电源，不碰模式寄存器。"""
    climate = _load_climate()
    entity = _make_climate({const.REG_POWER: 0, const.REG_MODE: const.MODE_COOL_FLOOR})
    asyncio.run(entity.async_set_hvac_mode(climate.HVACMode.AUTO))
    coordinator = entity.coordinator
    assert coordinator.writes == [(const.REG_POWER, 1)]
    assert coordinator.many_writes == []


def test_set_hvac_mode_heat_still_accepted() -> None:
    """HEAT 不在下拉里，但自动化/语音可能直接调，不能报错，按预设处理。"""
    climate = _load_climate()
    entity = _make_climate({const.REG_POWER: 0, const.REG_MODE: const.MODE_COOL_FLOOR})
    asyncio.run(entity.async_set_hvac_mode(climate.HVACMode.HEAT))
    coordinator = entity.coordinator
    assert coordinator.many_writes == [
        {const.REG_MODE: const.MODE_HEAT, const.REG_POWER: 1}
    ]


def test_set_hvac_mode_fan_writes_mode_then_power() -> None:
    """选通风要真的切到送风：先写模式 3 再开机。"""
    climate = _load_climate()
    entity = _make_climate({const.REG_POWER: 1, const.REG_MODE: const.MODE_HEAT_FLOOR})
    asyncio.run(entity.async_set_hvac_mode(climate.HVACMode.FAN_ONLY))
    coordinator = entity.coordinator
    assert coordinator.many_writes == [
        {const.REG_MODE: const.MODE_FAN, const.REG_POWER: 1}
    ]
    assert coordinator.writes == []


def test_off_then_on_preserves_floor_mode() -> None:
    """关 → 开 不改模式寄存器，地板回路得以保留。"""
    climate = _load_climate()
    data = {const.REG_POWER: 1, const.REG_MODE: const.MODE_HEAT_FLOOR}
    entity = _make_climate(data)
    asyncio.run(entity.async_set_hvac_mode(climate.HVACMode.OFF))
    asyncio.run(entity.async_turn_on())
    coordinator = entity.coordinator
    assert coordinator.writes == [(const.REG_POWER, 0), (const.REG_POWER, 1)]
    assert all(reg != const.REG_MODE for reg, _ in coordinator.writes)
    assert coordinator.many_writes == []


# ----------------------------------------------------------------------
# select：不得再有工作模式实体
# ----------------------------------------------------------------------
def _load_select():
    import importlib

    return importlib.import_module("u8s_controller.select")


def test_select_has_no_work_mode_entity() -> None:
    select = _load_select()
    assert not hasattr(select, "U8WorkModeSelect")
    assert not hasattr(select, "MODE_SELECT_KEY")


def test_no_select_targets_mode_register() -> None:
    """模式寄存器只能由 climate preset 写，其余 select 不得指向它。"""
    select = _load_select()
    for desc in select.SELECTS:
        assert desc.reg != const.REG_MODE, f"{desc.key} 不应写模式寄存器"


def test_select_entity_count() -> None:
    select = _load_select()
    assert len(select.SELECTS) == 3


# ----------------------------------------------------------------------
# config_flow：扫描逻辑
# ----------------------------------------------------------------------
def _load_config_flow():
    import importlib

    return importlib.import_module("u8s_controller.config_flow")


def test_scan_bus_returns_empty_when_nothing_answers(monkeypatch) -> None:
    flow = _load_config_flow()

    class _SilentClient:
        def __init__(self, *args, **kwargs) -> None:
            pass

        def check_gateway(self, timeout: float = 1.0) -> bool:
            return True

        def scan_slaves_shared(self, start, end, timeout, address=1) -> list[int]:
            return []

        def probe_slave(self, address: int, slave: int, timeout: float) -> bool:
            return False

        def close(self) -> None:
            pass

    monkeypatch.setattr(flow, "U8ModbusClient", _SilentClient)
    found, offset, gateway_ok = flow.U8ConfigFlow._scan_bus("10.0.0.1", 502)
    assert found == []
    # 扫不到设备时回落默认映射
    assert offset == const.DEFAULT_REGISTER_OFFSET
    # 网关是通的，只是总线上没设备
    assert gateway_ok is True


def test_scan_bus_reports_gateway_unreachable(monkeypatch) -> None:
    """网关连不上时必须与「总线上没设备」区分，否则用户会去查 485 接线。"""
    flow = _load_config_flow()

    class _DeadClient:
        def __init__(self, *args, **kwargs) -> None:
            pass

        def check_gateway(self, timeout: float = 1.0) -> bool:
            return False

        def scan_slaves_shared(self, start, end, timeout, address=1) -> list[int]:
            raise AssertionError("网关都连不上时不该再去扫描从站")

        def probe_slave(self, address: int, slave: int, timeout: float) -> bool:
            raise AssertionError("网关都连不上时不该再去探从站")

        def close(self) -> None:
            pass

    monkeypatch.setattr(flow, "U8ModbusClient", _DeadClient)
    found, offset, gateway_ok = flow.U8ConfigFlow._scan_bus("10.0.0.9", 502)
    assert found == []
    assert gateway_ok is False


def test_scan_bus_probes_both_mappings_then_scores(monkeypatch) -> None:
    """扫描只扫一轮地址，映射由数据打分决定（不再靠「有应答」定映射）。

    真机教训：塔石网关地址 0 上有哑寄存器，offset=-1 也会「有应答」，
    若按应答定映射就会锁错，整块数据错位一格。
    """
    flow = _load_config_flow()
    probed_addrs: list[int] = []
    scored: list[int] = []

    class _Client:
        def __init__(self, *args, **kwargs) -> None:
            pass

        def check_gateway(self, timeout: float = 1.0) -> bool:
            return True

        def scan_slaves_shared(self, start, end, timeout, address=1) -> list[int]:
            probed_addrs.append(address)
            # 从站 1、3 存在
            return [1, 3]

        def read_holding(self, address: int, count: int, slave: int) -> list[int]:
            scored.append(address)
            # 只有 offset=0（地址 1 起）读到的是合理数据
            if address == const.READ_START_REG + 0:
                return [1, 1, 0, 27, 1, 2, 5, 1, 0, 0, 266, 20, 10, 0, 60, 20, 0, 30, 162, 211, 669, 200, 147, 0]
            return [24, 1, 1, 0, 27, 1, 2, 5, 1, 0, 0, 266, 20, 10, 0, 60, 20, 0, 30, 162, 211, 669, 200, 147]

        def close(self) -> None:
            pass

    monkeypatch.setattr(flow, "U8ModbusClient", _Client)
    found, offset, gateway_ok = flow.U8ConfigFlow._scan_bus("10.0.0.2", 502)
    assert found == [1, 3]
    assert offset == 0, "打分必须把映射纠正为 0"
    assert gateway_ok is True
    # 扫描只跑一轮（共享连接上裸帧扫描，不再逐地址各探两套映射）
    assert len(probed_addrs) == 1
    # 打分只对第一台有应答的设备做，两套映射各读一次
    assert len(scored) == 2


def test_scan_bus_keeps_minus_one_when_data_matches(monkeypatch) -> None:
    """若设备确实是 0-based（地址 0 就是 REG1），应保留 -1。"""
    flow = _load_config_flow()

    class _Client:
        def __init__(self, *args, **kwargs) -> None:
            pass

        def check_gateway(self, timeout: float = 1.0) -> bool:
            return True

        def scan_slaves_shared(self, start, end, timeout, address=1) -> list[int]:
            return [5]

        def probe_slave(self, address: int, slave: int, timeout: float) -> bool:
            return slave == 5

        def read_holding(self, address: int, count: int, slave: int) -> list[int]:
            if address == const.READ_START_REG - 1:
                return [1, 1, 0, 27, 1, 2, 5, 1, 0, 0, 266, 20, 10, 0, 60, 20, 0, 30, 162, 211, 669, 200, 147, 0]
            raise ConnectionError("no data")

        def close(self) -> None:
            pass

    monkeypatch.setattr(flow, "U8ModbusClient", _Client)
    found, offset, gateway_ok = flow.U8ConfigFlow._scan_bus("10.0.0.3", 502)
    assert found == [5]
    assert offset == -1
    assert gateway_ok is True


def test_pick_schema_limits_choices_to_scanned_slaves() -> None:
    """第二步是多选：勾选的地址必须都在扫描结果里，默认全选。"""
    flow = _load_config_flow()
    schema = flow._build_pick_schema([2, 5, 9], {})
    # 用扫描结果之外的值应当被拒绝
    with pytest.raises(Exception):
        schema({const.CONF_SLAVE: [7]})
    valid = schema({const.CONF_SLAVE: [5]})
    assert valid[const.CONF_SLAVE] == [5]
    # 多选：可以一次选多个
    multi = schema({const.CONF_SLAVE: [2, 5, 9]})
    assert multi[const.CONF_SLAVE] == [2, 5, 9]
    # 默认值是扫描到的全部地址，用户不点也能一次全加
    defaulted = schema({})
    assert defaulted[const.CONF_SLAVE] == [2, 5, 9]
    # 名称和轮询间隔都有默认值，不填也能过
    assert const.CONF_NAME in valid
    assert const.CONF_SCAN_INTERVAL in valid


def test_pick_creates_one_entry_per_selected_slave() -> None:
    """勾选 N 台必须一次建出 N 个条目（第一台走本流程，其余走 import 子流程）。"""
    import asyncio

    flow_mod = _load_config_flow()

    created_entries: list[dict] = []
    spawned: list[dict] = []

    class _Flow(flow_mod.U8ConfigFlow):
        def async_create_entry(self, *, title, data):  # noqa: D102
            created_entries.append(data)
            return {"type": "create_entry", "title": title, "data": data}

        def async_show_form(self, **kwargs):  # pragma: no cover
            return {"type": "form", **kwargs}

        def async_abort(self, *, reason):  # pragma: no cover
            return {"type": "abort", "reason": reason}

        async def async_set_unique_id(self, uid, raise_on_progress=True):
            return None

        def _abort_if_unique_id_configured(self):
            return None

    class _FlowManager:
        async def async_init(self, domain, context=None, data=None):
            spawned.append(dict(data or {}))
            return {"type": "create_entry"}

    class _Hass:
        config_entries = type("CE", (), {})()
        def async_create_task(self, coro):
            try:
                coro.close()
            except Exception:
                pass

    hass = _Hass()
    hass.config_entries.flow = _FlowManager()

    flow = _Flow()
    flow.hass = hass
    flow._host = "192.168.3.2"
    flow._port = 502
    flow._register_offset = 0

    async def _no_configured():
        return set()

    flow._configured_slaves = _no_configured  # type: ignore[method-assign]

    result = asyncio.run(
        flow.async_step_pick(
            {
                const.CONF_SLAVE: [1, 2, 3, 4],
                const.CONF_NAME: "U8 控制器",
                const.CONF_SCAN_INTERVAL: 5,
            }
        )
    )

    assert result["type"] == "create_entry"
    # 第一台走本流程
    assert created_entries[0][const.CONF_SLAVE] == 1
    # 其余 3 台走 import 子流程
    assert sorted(d[const.CONF_SLAVE] for d in spawned) == [2, 3, 4]
    # 设备名必须自动带上地址后缀，否则 4 台同名分不清
    assert created_entries[0][const.CONF_NAME] == "U8 控制器 #1"
    assert all(f"#{d[const.CONF_SLAVE]}" in d[const.CONF_NAME] for d in spawned)


def test_pick_skips_already_configured_slaves() -> None:
    """已添加过的地址不能再建条目（重复点不会产生重复设备）。"""
    import asyncio

    flow_mod = _load_config_flow()
    created: list[dict] = []

    class _Flow(flow_mod.U8ConfigFlow):
        def async_create_entry(self, *, title, data):
            created.append(data)
            return {"type": "create_entry", "title": title, "data": data}

        def async_show_form(self, **kwargs):  # pragma: no cover
            return {"type": "form", **kwargs}

        def async_abort(self, *, reason):
            return {"type": "abort", "reason": reason}

        async def async_set_unique_id(self, uid, raise_on_progress=True):
            return None

        def _abort_if_unique_id_configured(self):
            return None

    class _Hass:
        def async_create_task(self, coro):
            try:
                coro.close()
            except Exception:
                pass

    flow = _Flow()
    flow.hass = _Hass()
    flow._host = "h"
    flow._port = 502
    flow._register_offset = 0

    async def _configured():
        return {1, 2}

    flow._configured_slaves = _configured  # type: ignore[method-assign]

    # 只勾了已经添加过的 → 直接 abort
    result = asyncio.run(flow.async_step_pick({const.CONF_SLAVE: [1, 2]}))
    assert result["type"] == "abort"
    assert result["reason"] == "all_configured"
    assert created == []
