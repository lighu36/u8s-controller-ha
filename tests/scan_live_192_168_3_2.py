"""真机扫描（独立版，不依赖 homeassistant）：确认 host:502 上的 U8 从站地址。

只读 FC03，不写任何寄存器。
用法：python tests/scan_live_192_168_3_2.py [host]
"""

from __future__ import annotations

import sys
import time

from pymodbus.client import ModbusTcpClient

HOST = sys.argv[1] if len(sys.argv) > 1 else "192.168.3.2"
PORT = 502


def probe(client: ModbusTcpClient, addr: int, slave: int) -> bool:
    try:
        rr = client.read_holding_registers(addr, count=1, device_id=slave)
    except Exception:  # noqa: BLE001
        return False
    return not rr.isError()


def main() -> None:
    client = ModbusTcpClient(HOST, port=PORT, timeout=1, retries=0)
    if not client.connect():
        print(f"网关 {HOST}:{PORT} 连不上")
        return
    print(f"网关 {HOST}:{PORT} 已连接")

    try:
        for offset in (-1, 0):
            found = []
            t0 = time.time()
            for slave in range(1, 17):
                if probe(client, 1 + offset, slave):
                    found.append(slave)
            print(f"offset={offset} 用时 {time.time() - t0:.2f}s  found={found}")
            if found:
                print(f"==> 采用 offset={offset}, 从站={found}")
                for slave in found:
                    rr = client.read_holding_registers(
                        1 + offset, count=24, device_id=slave
                    )
                    if rr.isError():
                        print(f"  slave {slave} 读 24 寄存器失败: {rr}")
                        continue
                    v = rr.registers
                    print(f"  slave {slave}: {v}")
                    print(
                        f"    电源={v[0]} 模式={v[1]} 风速={v[2]} 设定温度={v[3]} "
                        f"内温={v[19] / 10:.1f} 内湿={v[20] / 10:.1f}"
                    )
                return
    finally:
        client.close()


if __name__ == "__main__":
    main()
