"""对真实安装的 pymodbus 做签名探测校验（未安装时自动跳过）。"""

from __future__ import annotations

import inspect

import pytest

pymodbus = pytest.importorskip("pymodbus")

from u8s_controller import coordinator  # noqa: E402


def test_detected_param_exists_in_real_signature() -> None:
    client = coordinator.U8ModbusClient("127.0.0.1", 502, 3)
    try:
        params = inspect.signature(client._client.read_holding_registers).parameters
        assert client._slave_param in params
        assert "count" in params
    finally:
        client.close()


def test_real_pymodbus_version_reported() -> None:
    # 仅用于在 CI 日志中确认实际测试的版本
    assert isinstance(pymodbus.__version__, str)
    assert pymodbus.__version__.split(".")[0] == "3"
