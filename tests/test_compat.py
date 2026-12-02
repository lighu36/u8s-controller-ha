"""pymodbus 参数兼容层测试（使用不同签名的假客户端，不依赖真实 pymodbus）。"""

from __future__ import annotations

import threading

import pytest

from u8s_controller import coordinator


class FakeResult:
    def __init__(self, registers: list[int] | None = None) -> None:
        self.registers = registers or []

    def isError(self) -> bool:  # noqa: N802 - pymodbus 风格命名
        return False


class ErrorResult:
    def isError(self) -> bool:  # noqa: N802
        return True


class _BaseClient:
    def __init__(self) -> None:
        self.calls: list[tuple] = []

    def connect(self) -> bool:
        return True

    def close(self) -> None:
        pass


class ClientModern(_BaseClient):
    """模拟 pymodbus 3.16：device_id + keyword-only count。"""

    def read_holding_registers(self, address, *, count=1, device_id=1):
        self.calls.append(("read", address, count, device_id))
        return FakeResult([1] * count)

    def write_register(self, address, value, *, device_id=1):
        self.calls.append(("write", address, value, device_id))
        return FakeResult()


class ClientLegacy(_BaseClient):
    """模拟 pymodbus 3.6~3.15：slave + keyword-only count。"""

    def read_holding_registers(self, address, *, count=1, slave=1):
        self.calls.append(("read", address, count, slave))
        return FakeResult([1] * count)

    def write_register(self, address, value, *, slave=1):
        self.calls.append(("write", address, value, slave))
        return FakeResult()


def _build(fake: _BaseClient) -> coordinator.U8ModbusClient:
    client = coordinator.U8ModbusClient.__new__(coordinator.U8ModbusClient)
    client._host = "127.0.0.1"
    client._port = 502
    client._timeout = 5
    client._client = fake
    client._lock = threading.Lock()
    client._slave_param = client._detect_slave_param()
    return client


def test_detect_device_id_on_modern_pymodbus() -> None:
    client = _build(ClientModern())
    assert client._slave_param == "device_id"


def test_detect_slave_on_legacy_pymodbus() -> None:
    client = _build(ClientLegacy())
    assert client._slave_param == "slave"


@pytest.mark.parametrize("fake_factory", [ClientModern, ClientLegacy])
def test_read_uses_keyword_count_and_slave(fake_factory) -> None:
    fake = fake_factory()
    client = _build(fake)
    values = client.read_holding(0, 24, 9)

    assert len(values) == 24
    call = fake.calls[0]
    assert call[0] == "read"
    assert call[1] == 0
    assert call[2] == 24  # count 必须作为关键字传入
    assert call[3] == 9  # 从站地址正确落到 device_id / slave


@pytest.mark.parametrize("fake_factory", [ClientModern, ClientLegacy])
def test_write_masks_to_16_bits(fake_factory) -> None:
    fake = fake_factory()
    client = _build(fake)
    client.write_register(5, 0x1FFFF, 3)

    call = fake.calls[0]
    assert call[0] == "write"
    assert call[1] == 5
    assert call[2] == 0xFFFF
    assert call[3] == 3


@pytest.mark.parametrize("fake_factory", [ClientModern, ClientLegacy])
def test_slave_is_per_call(fake_factory) -> None:
    """同一连接被多台设备共用时，从站地址必须按调用传入。"""
    fake = fake_factory()
    client = _build(fake)
    client.read_holding(0, 1, 1)
    client.read_holding(0, 1, 7)
    assert fake.calls[0][3] == 1
    assert fake.calls[1][3] == 7


def test_error_response_raises_connection_error() -> None:
    fake = ClientModern()
    fake.read_holding_registers = lambda *a, **kw: ErrorResult()
    client = _build(fake)
    with pytest.raises(ConnectionError):
        client.read_holding(0, 1, 1)


def test_none_response_raises_connection_error() -> None:
    fake = ClientModern()
    fake.read_holding_registers = lambda *a, **kw: None
    client = _build(fake)
    with pytest.raises(ConnectionError):
        client.read_holding(0, 1, 1)
