"""寄存器映射自动判定（offset）回归测试。

真机证据（192.168.3.2 从站 1，塔石网关）：

  读地址 1 起 24 个（offset=0，即 地址 = 寄存器号）
    [1,1,0,27,1,2,5,1,0,0,266,20,10,0,60,20,0,30,162,211,669,200,147,0]
    → 电源=1 模式=1(制热) 风速=0(自动) 设定=27℃ 内温=21.1 内湿=66.9 全部合理

  读地址 0 起 24 个（offset=-1，即 地址 = 寄存器号 - 1）
    [24,1,1,0,27,1,2,5,1,0,0,266,20,10,0,60,20,0,30,162,211,669,200,147]
    → 电源位读到 24、设定温度读到 1℃ —— 整体错位一格

关键点：地址 0 上那个 24 是未使用的哑寄存器，它「有应答」但数据完全不合理，
所以不能靠「有没有应答」判断映射，必须靠数据合理性。
"""

from __future__ import annotations

from u8s_controller.coordinator import (
    detect_register_offset,
    resolve_register_offset,
    score_registers,
)

# 正确映射（REG1..REG24）
REAL_CORRECT = [
    1, 1, 0, 27, 1, 2, 5, 1, 0, 0, 266, 20, 10, 0, 60, 20, 0, 30, 162, 211, 669, 200, 147, 0,
]
# 错位一格（地址 0 起，含哑寄存器）
REAL_SHIFTED = [
    24, 1, 1, 0, 27, 1, 2, 5, 1, 0, 0, 266, 20, 10, 0, 60, 20, 0, 30, 162, 211, 669, 200, 147,
]


class _FakeClient:
    """按地址返回预置寄存器块的假客户端。"""

    def __init__(self, blocks: dict[int, list[int]]) -> None:
        self.blocks = blocks
        self.calls: list[int] = []

    def read_holding(self, address: int, count: int, slave: int) -> list[int]:
        self.calls.append(address)
        if address not in self.blocks:
            raise ConnectionError(f"no block at {address}")
        return self.blocks[address]


def test_score_prefers_correct_mapping_on_real_data() -> None:
    """真机数据：正确映射得分高，错位映射被硬门槛判 0。"""
    good = score_registers(REAL_CORRECT)
    bad = score_registers(REAL_SHIFTED)
    assert good > bad
    assert good >= 8
    # 电源位 = 24，硬门槛直接判死
    assert bad == 0


def test_detect_offset_picks_zero_on_real_data() -> None:
    """候选顺序是 (-1, 0)，但打分必须纠正为 0。"""
    client = _FakeClient({0: REAL_SHIFTED, 1: REAL_CORRECT})
    assert detect_register_offset(client, 1) == 0


def test_detect_offset_keeps_minus_one_for_legacy_device() -> None:
    """真正 0-based 的老设备：地址 0 就是 REG1，此时应保留 -1。"""
    client = _FakeClient({0: REAL_CORRECT})
    assert detect_register_offset(client, 1) == -1


def test_resolve_corrects_wrong_configured_offset() -> None:
    """配置里存了错的 -1（读到地址 0 的哑寄存器），应自动纠正为 0。"""
    client = _FakeClient({0: REAL_SHIFTED, 1: REAL_CORRECT})
    assert resolve_register_offset(client, 1, -1) == 0


def test_resolve_keeps_correct_configured_offset() -> None:
    """配置本来就对（0）时不应改动。"""
    client = _FakeClient({0: REAL_SHIFTED, 1: REAL_CORRECT})
    assert resolve_register_offset(client, 1, 0) == 0


def test_resolve_returns_configured_when_unreachable() -> None:
    """读不到数据时不要乱改配置，交给上层报连不上。"""
    client = _FakeClient({})
    assert resolve_register_offset(client, 1, 0) == 0


def test_score_rejects_short_data() -> None:
    assert score_registers([1, 1]) == 0


def test_score_rejects_invalid_power() -> None:
    """电源位不是 0/1 就说明错位。"""
    bad = list(REAL_CORRECT)
    bad[0] = 24
    assert score_registers(bad) == 0


def test_score_rejects_invalid_mode() -> None:
    """模式不在 1~6 也说明错位。"""
    bad = list(REAL_CORRECT)
    bad[1] = 0
    assert score_registers(bad) == 0
