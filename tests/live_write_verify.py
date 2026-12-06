"""真机写入验证：把当前值原样写回，验证写通路（不改设备状态）。

安全说明：写入的值 = 设备当前读到的值，因此设备状态不会有任何变化，
只是确认 FC06 写寄存器在真机上真的能成功。

用法：python tests/live_write_verify.py [host]
"""

from __future__ import annotations

import sys

from pymodbus.client import ModbusTcpClient

HOST = sys.argv[1] if len(sys.argv) > 1 else "192.168.3.2"
PORT = 502
SLAVE = 1
OFFSET = 0  # 已由 live_verify.py 判定


def read(client: ModbusTcpClient, addr: int, count: int, slave: int):
    try:
        rr = client.read_holding_registers(addr, count=count, device_id=slave)
    except Exception:  # noqa: BLE001
        return None
    return None if rr.isError() else rr.registers


def write(client: ModbusTcpClient, addr: int, value: int, slave: int) -> bool:
    try:
        rr = client.write_register(addr, value, device_id=slave)
    except Exception as exc:  # noqa: BLE001
        print(f"    写入异常: {type(exc).__name__}: {exc}")
        return False
    return not rr.isError()


def main() -> None:
    client = ModbusTcpClient(HOST, port=PORT, timeout=3, retries=0)
    if not client.connect():
        print(f"✗ {HOST}:{PORT} 连不上")
        return
    print("✓ 网关已连接")

    try:
        before = read(client, 1 + OFFSET, 24, SLAVE)
        if before is None:
            print("✗ 读取失败")
            return
        print(f"  写入前: 电源={before[0]} 模式={before[1]} 风速={before[2]} 设定={before[3]}℃")

        # 逐个把「可写且当前有值」的寄存器原样写回
        targets = {
            1: before[0],   # 电源
            2: before[1],   # 模式
            3: before[2],   # 风速
            4: before[3],   # 设定温度
        }
        all_ok = True
        for reg, value in targets.items():
            ok = write(client, reg + OFFSET, value, SLAVE)
            print(f"  写 REG{reg} = {value} → {'✓ 成功' if ok else '✗ 失败'}")
            all_ok = all_ok and ok

        after = read(client, 1 + OFFSET, 24, SLAVE)
        print(f"  写入后: 电源={after[0]} 模式={after[1]} 风速={after[2]} 设定={after[3]}℃")
        unchanged = all(before[i] == after[i] for i in (0, 1, 2, 3))
        print(f"  设备状态未变: {'✓ 是' if unchanged else '✗ 否（注意！）'}")

        if all_ok and unchanged:
            print("\n✓ 写入通路正常，控制可用")
        else:
            print("\n✗ 写入通路有问题")
    finally:
        client.close()


if __name__ == "__main__":
    main()
