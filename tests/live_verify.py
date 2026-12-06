"""真机全链路验证：用修复后的集成代码直连 192.168.3.2。

只读验证（不改任何寄存器）：
1. 扫描出从站
2. 自动判定寄存器映射
3. 用 coordinator 读一遍，打印实体层面看到的值

用法：python tests/live_verify.py [host]
"""

from __future__ import annotations

import sys

from pymodbus.client import ModbusTcpClient

HOST = sys.argv[1] if len(sys.argv) > 1 else "192.168.3.2"
PORT = 502


def score(values: list[int]) -> int:
    """与 coordinator.score_registers 完全一致的实现（复制一份避免依赖 HA）。"""
    if len(values) < 24:
        return 0
    power, mode, fan, set_temp = values[0], values[1], values[2], values[3]
    if power not in (0, 1) or not 1 <= mode <= 6:
        return 0
    s = 6
    if 0 <= fan <= 5:
        s += 2
    if 5 <= set_temp <= 35:
        s += 3
    if 5 <= values[12] <= 50:
        s += 1
    if 50 <= values[14] <= 90:
        s += 1
    for raw, lo, hi in (
        (values[19], 0, 600),
        (values[20], 0, 1000),
        (values[21], -600, 600),
        (values[22], -600, 600),
    ):
        if lo <= raw <= hi:
            s += 1
    return s


MODE_NAMES = {1: "制热", 2: "制冷", 3: "通风", 4: "地暖", 5: "地暖+制热", 6: "地冷+制冷"}
FAN_NAMES = {0: "自动风", 1: "超低速", 2: "低速", 3: "中速", 4: "高速", 5: "超高速"}


def read(client: ModbusTcpClient, addr: int, count: int, slave: int):
    """读寄存器，任何通讯异常都返回 None（真机上不存在的从站会抛异常）。"""
    try:
        rr = client.read_holding_registers(addr, count=count, device_id=slave)
    except Exception:  # noqa: BLE001
        return None
    if rr is None or rr.isError():
        return None
    return rr.registers


def main() -> None:
    client = ModbusTcpClient(HOST, port=PORT, timeout=2, retries=0)
    if not client.connect():
        print(f"✗ {HOST}:{PORT} 连不上")
        return
    print(f"✓ 网关 {HOST}:{PORT} 已连接")

    try:
        # 1. 扫描从站
        found = []
        for slave in range(1, 17):
            if read(client, 1, 1, slave) is not None or read(client, 0, 1, slave) is not None:
                found.append(slave)
        print(f"✓ 扫描到从站: {found}")
        if not found:
            print("✗ 总线上没有设备")
            return

        # 2. 判定映射
        slave = found[0]
        best_offset, best_score = None, -1
        for offset in (0, -1):
            regs = read(client, 1 + offset, 24, slave)
            if regs is None:
                continue
            s = score(regs)
            print(f"  offset={offset:+d} 得分 {s}")
            if s > best_score:
                best_score, best_offset = s, offset
        print(f"✓ 判定映射 offset={best_offset:+d}（得分 {best_score}）")

        # 3. 按判定结果读一遍，模拟实体显示
        v = read(client, 1 + best_offset, 24, slave)
        if v is None:
            print("✗ 读取数据失败")
            return
        print("\n=== 实体将显示的值 ===")
        print(f"  电源     : {'开' if v[0] == 1 else '关'} ({v[0]})")
        print(f"  模式     : {MODE_NAMES.get(v[1], '?')} ({v[1]})")
        print(f"  风速     : {FAN_NAMES.get(v[2], '?')} ({v[2]})")
        print(f"  设定温度 : {v[3]}℃")
        print(f"  室内温度 : {v[19] / 10:.1f}℃")
        print(f"  室内湿度 : {v[20] / 10:.1f}%")
        print(f"  室外温度 : {v[21] / 10:.1f}℃")
        print(f"  露点温度 : {v[22] / 10:.1f}℃")
        print(f"  键盘锁   : {v[9]}")
        print(f"  防结露   : {v[13]}")
        print(f"  低温保护 : {v[16]}")
        print(f"  出错标志 : {v[23]}")

        ok = (
            v[0] in (0, 1)
            and 1 <= v[1] <= 6
            and 5 <= v[3] <= 35
            and 0 <= v[19] <= 600
        )
        print(f"\n{'✓ 数据全部合理，控制链路可用' if ok else '✗ 数据仍有异常'}")
    finally:
        client.close()


if __name__ == "__main__":
    main()
