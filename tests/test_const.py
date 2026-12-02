"""寄存器常量与枚举映射的一致性测试。"""

from __future__ import annotations

from u8s_controller import const


def test_register_range_is_contiguous() -> None:
    assert const.READ_START_REG == 1
    assert const.READ_END_REG == 24
    # 一次读取 24 个寄存器，必须能覆盖到全部只读寄存器
    assert const.READ_END_REG - const.READ_START_REG + 1 == 24


def test_all_registers_within_read_range() -> None:
    regs = [
        value
        for name, value in vars(const).items()
        if name.startswith("REG_") and isinstance(value, int)
    ]
    assert regs, "未找到任何 REG_ 常量"
    for reg in regs:
        assert const.READ_START_REG <= reg <= const.READ_END_REG, f"寄存器 {reg} 越界"


def test_mode_mapping_is_bijective() -> None:
    assert len(const.MODE_TO_VALUE) == 6
    assert set(const.MODE_TO_VALUE.values()) == {1, 2, 3, 4, 5, 6}
    for label, value in const.MODE_TO_VALUE.items():
        assert const.VALUE_TO_MODE[value] == label


def test_fan_mapping_is_bijective() -> None:
    assert len(const.FAN_TO_VALUE) == 6
    assert set(const.FAN_TO_VALUE.values()) == set(range(6))
    for label, value in const.FAN_TO_VALUE.items():
        assert const.VALUE_TO_FAN[value] == label


def test_low_temp_protect_options() -> None:
    """协议为 0=禁用 / 3~10℃，1~2 必须不在可选项里。"""
    values = set(const.LOW_TEMP_PROTECT_TO_VALUE.values())
    assert values == {0, 3, 4, 5, 6, 7, 8, 9, 10}
    assert 1 not in values
    assert 2 not in values


def test_anti_condensation_and_backlight_options() -> None:
    assert set(const.ANTI_COND_TO_VALUE.values()) == {0, 1, 2}
    assert set(const.BACKLIGHT_STANDBY_TO_VALUE.values()) == {0, 1, 2}


def test_bit_definitions() -> None:
    assert sorted(const.RELAY_BITS) == list(range(8))
    assert sorted(const.ERROR_BITS) == [0, 1, 2]
