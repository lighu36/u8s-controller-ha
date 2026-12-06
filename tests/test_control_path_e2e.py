"""控制链路端到端：climate 服务调用 -> 真实 Modbus 写寄存器。

这是「无法控制」最直接的验证：不 mock 通讯层，用真实 pymodbus 打到假网关，
然后调 climate 实体的各个 async_set_* 方法，断言寄存器真的变了。

覆盖：
- 模式层（制热/制冷/通风）→ 写 REG_MODE 1/2/3 + 开机
- 预设层（制热/制冷/地暖/地暖+制热/地冷+制冷）→ 写 REG_MODE 1/2/4/5/6 + 开机
- 模式层「关」→ 只写电源 0
- 非本设备枚举（AUTO 等）→ 只上电，不动模式寄存器
- 调温 → 写温度寄存器
- 调风速 → 写风速寄存器
- 开关实体、数值实体、选择实体同样落到寄存器
"""

from __future__ import annotations

import asyncio

import pytest

from u8s_controller import const
from tests.test_real_modbus_e2e import FakeModbusGateway


def _addr(reg: int) -> int:
    """协议寄存器号 -> 测试网关地址（跟随默认映射）。"""
    return reg + const.DEFAULT_REGISTER_OFFSET


class _Hass:
    """最小 hass：只提供 executor 与 task 创建。"""

    def __init__(self) -> None:
        self.data: dict = {}

    async def async_add_executor_job(self, func, *args):
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(None, func, *args)

    def async_create_task(self, coro):
        return asyncio.ensure_future(coro)


class _Entry:
    entry_id = "e2e_entry"


@pytest.fixture()
def gw():
    g = FakeModbusGateway(slaves=(1,)).start()
    # 初始：关机、模式=地暖+制热、风速中速、目标 26℃
    g.set_reg(1, _addr(const.REG_POWER), 0)
    g.set_reg(1, _addr(const.REG_MODE), const.MODE_HEAT_FLOOR)
    g.set_reg(1, _addr(const.REG_FAN_SPEED), const.FAN_MEDIUM)
    g.set_reg(1, _addr(const.REG_TARGET_TEMP), 26)
    yield g
    g.stop()


def _make(gw):
    from u8s_controller.climate import U8Climate
    from u8s_controller.coordinator import U8Coordinator, U8ModbusClient

    client = U8ModbusClient("127.0.0.1", gw.port, timeout=2, retries=0)
    hass = _Hass()
    coord = U8Coordinator(hass, client, "测试", 1, 30, const.DEFAULT_REGISTER_OFFSET)
    entity = U8Climate(coord, _Entry())
    return entity, coord, client


def _run(coro):
    return asyncio.run(coro)


@pytest.mark.parametrize(
    "preset,expected_mode",
    [
        ("制热", const.MODE_HEAT),
        ("制冷", const.MODE_COOL),
        ("地暖", const.MODE_FLOOR_HEAT),
        ("地暖+制热", const.MODE_HEAT_FLOOR),
        ("地冷+制冷", const.MODE_COOL_FLOOR),
    ],
)
def test_preset_writes_mode_and_power(gw, preset, expected_mode) -> None:
    """选任一预设：模式寄存器=该模式，电源=1（自动开机）。"""
    entity, coord, client = _make(gw)
    try:
        _run(entity.async_set_preset_mode(preset))
    finally:
        client.close()
    assert gw.registers[(1, _addr(const.REG_MODE))] == expected_mode, f"{preset} 模式未写入"
    assert gw.registers[(1, _addr(const.REG_POWER))] == 1, f"{preset} 未开机"


def test_off_only_cuts_power_and_keeps_mode(gw) -> None:
    """关机只写电源 0，模式寄存器保持原值（下次开机回到原模式）。"""
    from homeassistant.components.climate import HVACMode

    entity, coord, client = _make(gw)
    gw.set_reg(1, _addr(const.REG_POWER), 1)
    try:
        _run(entity.async_set_hvac_mode(HVACMode.OFF))
    finally:
        client.close()
    assert gw.registers[(1, _addr(const.REG_POWER))] == 0
    assert gw.registers[(1, _addr(const.REG_MODE))] == const.MODE_HEAT_FLOOR, "关机不该改模式"


def test_hvac_mode_auto_only_powers_on(gw) -> None:
    """AUTO 不在本设备下拉里：只上电，模式寄存器保持原值。"""
    from homeassistant.components.climate import HVACMode

    entity, coord, client = _make(gw)
    try:
        _run(entity.async_set_hvac_mode(HVACMode.AUTO))
    finally:
        client.close()
    assert gw.registers[(1, _addr(const.REG_POWER))] == 1
    assert gw.registers[(1, _addr(const.REG_MODE))] == const.MODE_HEAT_FLOOR, "AUTO 不该改模式"


@pytest.mark.parametrize(
    "attr,expected_mode",
    [
        ("HEAT", const.MODE_HEAT),
        ("COOL", const.MODE_COOL),
    ],
)
def test_hvac_mode_heat_cool_write_mode_register(gw, attr, expected_mode) -> None:
    """HEAT/COOL 是模式层的正式成员：写对应 REG_MODE 并开机。"""
    from homeassistant.components.climate import HVACMode

    entity, coord, client = _make(gw)
    try:
        _run(entity.async_set_hvac_mode(getattr(HVACMode, attr)))
    finally:
        client.close()
    assert gw.registers[(1, _addr(const.REG_MODE))] == expected_mode
    assert gw.registers[(1, _addr(const.REG_POWER))] == 1


def test_fan_only_writes_mode_3_and_power(gw) -> None:
    """通风：模式=3，电源=1。"""
    from homeassistant.components.climate import HVACMode

    entity, coord, client = _make(gw)
    try:
        _run(entity.async_set_hvac_mode(HVACMode.FAN_ONLY))
    finally:
        client.close()
    assert gw.registers[(1, _addr(const.REG_MODE))] == const.MODE_FAN
    assert gw.registers[(1, _addr(const.REG_POWER))] == 1


def test_turn_on_writes_power(gw) -> None:
    """「开」只写电源 1，不动模式寄存器。"""
    entity, coord, client = _make(gw)
    try:
        _run(entity.async_turn_on())
    finally:
        client.close()
    assert gw.registers[(1, _addr(const.REG_POWER))] == 1
    assert gw.registers[(1, _addr(const.REG_MODE))] == const.MODE_HEAT_FLOOR


def test_set_temperature_writes_register(gw) -> None:
    """调温落到温度寄存器。"""
    entity, coord, client = _make(gw)
    try:
        _run(entity.async_set_temperature(temperature=29))
    finally:
        client.close()
    assert gw.registers[(1, _addr(const.REG_TARGET_TEMP))] == 29


def test_set_temperature_is_clamped(gw) -> None:
    """超出 5~35 的温度必须被钳制，不能把非法值写进设备。"""
    entity, coord, client = _make(gw)
    try:
        _run(entity.async_set_temperature(temperature=99))
        assert gw.registers[(1, _addr(const.REG_TARGET_TEMP))] == 35
        _run(entity.async_set_temperature(temperature=-10))
        assert gw.registers[(1, _addr(const.REG_TARGET_TEMP))] == 5
    finally:
        client.close()


def test_set_fan_mode_writes_register(gw) -> None:
    entity, coord, client = _make(gw)
    try:
        _run(entity.async_set_fan_mode("高速"))
    finally:
        client.close()
    assert gw.registers[(1, _addr(const.REG_FAN_SPEED))] == const.FAN_HIGH


def test_switch_entity_writes_register(gw) -> None:
    """switch 平台（键盘锁等）也要能真正写进设备。"""
    from u8s_controller.switch import SWITCHES, U8Switch

    entity, coord, client = _make(gw)
    desc = next(d for d in SWITCHES if d.key == "keypad_lock")
    sw = U8Switch(coord, _Entry(), desc)
    try:
        _run(sw.async_turn_on())
        assert gw.registers[(1, _addr(desc.reg))] == 1
        _run(sw.async_turn_off())
        assert gw.registers[(1, _addr(desc.reg))] == 0
    finally:
        client.close()


def test_number_entity_writes_register(gw) -> None:
    """number 平台（控温带宽）要按缩放系数换算后写入。"""
    from u8s_controller.number import NUMBERS, U8Number

    entity, coord, client = _make(gw)
    desc = next(d for d in NUMBERS if d.key == "control_band")
    num = U8Number(coord, _Entry(), desc)
    try:
        _run(num.async_set_native_value(2.0))
    finally:
        client.close()
    # scale=0.5 → 2.0 对应原始值 4
    assert gw.registers[(1, _addr(desc.reg))] == 4


def test_select_entity_writes_register(gw) -> None:
    """select 平台（防结露模式）要写入对应枚举值。"""
    from u8s_controller.select import SELECTS, U8Select

    entity, coord, client = _make(gw)
    desc = next(d for d in SELECTS if d.reg == const.REG_ANTI_CONDENSATION)
    sel = U8Select(coord, _Entry(), desc)
    label = desc.options[-1]
    try:
        _run(sel.async_select_option(label))
    finally:
        client.close()
    assert gw.registers[(1, _addr(desc.reg))] == desc.options_map[label]
