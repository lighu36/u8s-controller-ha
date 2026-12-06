"""校验寄存器映射：判断 address 0 对应 REG 0 还是 REG 1。

只读 FC03。
用法：python tests/verify_map.py [host] [slave]
"""

from __future__ import annotations

import sys

from pymodbus.client import ModbusTcpClient

HOST = sys.argv[1] if len(sys.argv) > 1 else "192.168.3.2"
SLAVE = int(sys.argv[2]) if len(sys.argv) > 2 else 1

NAMES = {
    1: "电源(0/1)",
    2: "模式(1~6)",
    3: "风速(0~5)",
    4: "设定温度(5~35)",
    5: "风机受控(0/1)",
    6: "控温带宽(1~6)",
    7: "二级制热带宽(0~6)",
    8: "掉电记忆(0/1)",
    9: "NC",
    10: "键盘锁(0/1)",
    11: "背光(高字节+亮度)",
    12: "外置传感器(10~25)",
    13: "露点提前量(5~50)",
    14: "防结露(0/1/2)",
    15: "湿度保护(50~90)",
    16: "风盘带宽(20~60)",
    17: "低温保护(0/3~10)",
    18: "大温差(30~60)",
    19: "继电器(bit)",
    20: "内温(×0.1)",
    21: "内湿(×0.1)",
    22: "外温(×0.1)",
    23: "露点温度(×0.1)",
    24: "出错标志(bit)",
}


def read(client: ModbusTcpClient, addr: int) -> list[int] | None:
    rr = client.read_holding_registers(addr, count=24, device_id=SLAVE)
    if rr.isError():
        print(f"  读地址 {addr} 失败: {rr}")
        return None
    return rr.registers


def show(title: str, base: int, regs: list[int]) -> None:
    print(f"\n=== {title}：地址 {base} 起 24 个 ===")
    print(f"  原始: {regs}")
    # 假设 base 处的值 = REG base
    for i, v in enumerate(regs):
        reg = base + i
        name = NAMES.get(reg, "?")
        print(f"  REG {reg:>2} {name:<18} = {v}")


def main() -> None:
    client = ModbusTcpClient(HOST, port=502, timeout=2, retries=0)
    if not client.connect():
        print(f"{HOST}:502 连不上")
        return
    try:
        a0 = read(client, 0)
        a1 = read(client, 1)
        if a0:
            show("假设 A：地址0=REG0（即 offset 0，1:1 映射）", 0, a0)
        if a1:
            show("假设 B：地址1=REG1", 1, a1)

        # 用「设定温度必须在 5~35」这条硬约束判定
        if a0 and a1:
            print("\n--- 判定 ---")
            # A: 地址0..23 = REG0..REG23 → 设定温度在 REG4 = a0[4]
            print(f"A: 温度设定={a0[4]} 电源={a0[1]} 模式={a0[2]} 风速={a0[3]}")
            print(f"B: 温度设定={a1[4]} 电源={a1[1]} 模式={a1[2]} 风速={a1[3]}")
            ok_a = 5 <= a0[4] <= 35 and a0[1] in (0, 1) and 1 <= a0[2] <= 6
            ok_b = 5 <= a1[4] <= 35 and a1[1] in (0, 1) and 1 <= a1[2] <= 6
            print(f"A 合理={ok_a}  B 合理={ok_b}")
            if ok_a and not ok_b:
                print(">>> 正确映射：offset = 0（地址 = 寄存器号）")
            elif ok_b and not ok_a:
                print(">>> 正确映射：offset = -1（地址 = 寄存器号 - 1）")
            elif ok_a and ok_b:
                print(">>> 两种都「看起来合理」，需再对比数值差异")
            else:
                print(">>> 两种都不合理，需人工核对面板数值")
    finally:
        client.close()


if __name__ == "__main__":
    main()
