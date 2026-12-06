"""端到端验证：真实 pymodbus 客户端 + 假 Modbus TCP 网关。

目的：确认 U8ModbusClient / U8Coordinator 的读写链路在真实 pymodbus 3.16
下能正常工作，而不是只有 mock 里能过。

假网关实现 FC03（读保持寄存器）和 FC06（写单寄存器），
寄存器表按 (slave, address) 存，模拟真实 485 网关的多从站行为。
"""

from __future__ import annotations

import socket
import struct
import threading
import time

import pytest

from u8s_controller import const


def _addr(reg: int) -> int:
    """协议寄存器号 -> 测试网关里应使用的 Modbus 地址。

    跟着 const.DEFAULT_REGISTER_OFFSET 走，这样改默认映射时测试不用跟着改。
    """
    return reg + const.DEFAULT_REGISTER_OFFSET


class FakeModbusGateway:
    """最小的 Modbus TCP 从站模拟器。"""

    def __init__(self, slaves=(1,)) -> None:
        self.slaves = set(slaves)
        # (slave, address) -> value
        self.registers: dict[tuple[int, int], int] = {}
        self.writes: list[tuple[int, int, int]] = []
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind(("127.0.0.1", 0))
        self._sock.listen(8)
        self.port = self._sock.getsockname()[1]
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._serve, daemon=True)

    def start(self) -> "FakeModbusGateway":
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        try:
            self._sock.close()
        except OSError:
            pass

    def set_reg(self, slave: int, address: int, value: int) -> None:
        self.registers[(slave, address)] = value

    def _serve(self) -> None:
        while not self._stop.is_set():
            try:
                conn, _ = self._sock.accept()
            except OSError:
                return
            threading.Thread(target=self._handle, args=(conn,), daemon=True).start()

    def _handle(self, conn: socket.socket) -> None:
        with conn:
            while not self._stop.is_set():
                try:
                    head = conn.recv(7)
                except OSError:
                    return
                if len(head) < 7:
                    return
                tid, pid, length, uid = struct.unpack(">HHHB", head)
                body = b""
                while len(body) < length - 1:
                    chunk = conn.recv(length - 1 - len(body))
                    if not chunk:
                        return
                    body += chunk
                if uid not in self.slaves:
                    # 从站不存在：真实网关通常直接不响应
                    continue
                resp = self._respond(tid, pid, uid, body)
                if resp is not None:
                    try:
                        conn.sendall(resp)
                    except OSError:
                        return

    def _respond(self, tid: int, pid: int, uid: int, body: bytes) -> bytes | None:
        if not body:
            return None
        fc = body[0]
        if fc == 3:  # 读保持寄存器
            addr, count = struct.unpack(">HH", body[1:5])
            values = []
            for i in range(count):
                values.append(self.registers.get((uid, addr + i), 0))
            payload = struct.pack(">B", 3) + struct.pack(">B", count * 2)
            for v in values:
                payload += struct.pack(">H", v & 0xFFFF)
            return struct.pack(">HHHB", tid, pid, len(payload) + 1, uid) + payload
        if fc == 6:  # 写单寄存器
            addr, value = struct.unpack(">HH", body[1:5])
            self.registers[(uid, addr)] = value
            self.writes.append((uid, addr, value))
            payload = struct.pack(">BHH", 6, addr, value)
            return struct.pack(">HHHB", tid, pid, len(payload) + 1, uid) + payload
        # 不支持的功能码 -> 异常响应
        payload = struct.pack(">BB", fc | 0x80, 0x01)
        return struct.pack(">HHHB", tid, pid, len(payload) + 1, uid) + payload


@pytest.fixture()
def gateway():
    gw = FakeModbusGateway(slaves=(1,)).start()
    # 预置一份典型数据：开机、地暖+制热、中速、目标 28℃、室内 21.3℃、湿度 55.2%
    gw.set_reg(1, _addr(const.REG_POWER), 1)
    gw.set_reg(1, _addr(const.REG_MODE), const.MODE_HEAT_FLOOR)
    gw.set_reg(1, _addr(const.REG_FAN_SPEED), const.FAN_MEDIUM)
    gw.set_reg(1, _addr(const.REG_TARGET_TEMP), 28)
    gw.set_reg(1, _addr(const.REG_INDOOR_TEMP), 213)
    gw.set_reg(1, _addr(const.REG_INDOOR_HUMIDITY), 552)
    time.sleep(0.05)
    yield gw
    gw.stop()


def _client(port: int):
    from u8s_controller.coordinator import U8ModbusClient

    return U8ModbusClient("127.0.0.1", port, timeout=2, retries=0)


def test_real_read_returns_all_24_registers(gateway) -> None:
    """真实 pymodbus 下读取 1~24 寄存器必须一次成功。"""
    client = _client(gateway.port)
    try:
        values = client.read_holding(
            const.READ_START_REG + const.DEFAULT_REGISTER_OFFSET,
            const.READ_END_REG - const.READ_START_REG + 1,
            1,
        )
    finally:
        client.close()
    assert len(values) == 24
    assert values[const.REG_MODE - 1] == const.MODE_HEAT_FLOOR
    assert values[const.REG_TARGET_TEMP - 1] == 28
    assert values[const.REG_INDOOR_TEMP - 1] == 213


def test_real_write_single_register(gateway) -> None:
    """写单寄存器必须真的落到网关寄存器表上。"""
    client = _client(gateway.port)
    try:
        client.write_register(_addr(const.REG_POWER), 0, 1)
        client.write_register(_addr(const.REG_MODE), const.MODE_COOL, 1)
    finally:
        client.close()
    assert gateway.registers[(1, _addr(const.REG_POWER))] == 0
    assert gateway.registers[(1, _addr(const.REG_MODE))] == const.MODE_COOL
    assert len(gateway.writes) == 2


def test_real_read_after_write_sees_new_value(gateway) -> None:
    """写完立刻读，必须读到新值（卡片依赖这一点）。"""
    client = _client(gateway.port)
    try:
        client.write_register(_addr(const.REG_TARGET_TEMP), 30, 1)
        values = client.read_holding(
            const.READ_START_REG + const.DEFAULT_REGISTER_OFFSET,
            const.READ_END_REG - const.READ_START_REG + 1,
            1,
        )
    finally:
        client.close()
    assert values[const.REG_TARGET_TEMP - 1] == 30


def test_real_scan_finds_slave(gateway) -> None:
    """扫描必须能找到真正存在的从站。"""
    client = _client(gateway.port)
    try:
        assert client.check_gateway() is True
        assert client.probe_slave(
            const.READ_START_REG + const.DEFAULT_REGISTER_OFFSET, 1, 1.0
        )
        # 不存在的从站不应答
        assert not client.probe_slave(
            const.READ_START_REG + const.DEFAULT_REGISTER_OFFSET, 9, 0.5
        )
    finally:
        client.close()


def test_real_coordinator_roundtrip(gateway) -> None:
    """用真实 coordinator（假 hass）跑一次轮询 + 一次写入。"""
    import asyncio

    from u8s_controller.coordinator import U8Coordinator

    class _Hass:
        async def async_add_executor_job(self, func, *args):
            loop = asyncio.get_running_loop()
            return await loop.run_in_executor(None, func, *args)

        async def async_create_task(self, coro):
            return asyncio.ensure_future(coro)

    client = _client(gateway.port)
    coord = U8Coordinator(_Hass(), client, "测试", 1, 30, const.DEFAULT_REGISTER_OFFSET)
    try:
        data = asyncio.run(coord._async_update_data())
        assert data[const.REG_POWER] == 1
        assert data[const.REG_MODE] == const.MODE_HEAT_FLOOR
        assert data[const.REG_TARGET_TEMP] == 28

        asyncio.run(coord.async_write(const.REG_MODE, const.MODE_COOL, refresh=False))
        assert gateway.registers[(1, _addr(const.REG_MODE))] == const.MODE_COOL
    finally:
        client.close()
