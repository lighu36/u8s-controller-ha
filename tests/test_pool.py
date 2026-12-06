"""连接池测试：同一网关下多台设备必须复用同一条 TCP 连接。"""

from __future__ import annotations

import asyncio

from u8s_controller import coordinator


class FakeHass:
    """只提供 async_add_executor_job 的最小 hass 桩。"""

    async def async_add_executor_job(self, func, *args):
        return func(*args)


def _run(coro):
    return asyncio.run(coro)


def test_same_host_reuses_one_connection() -> None:
    async def scenario() -> None:
        pool = coordinator.U8ConnectionPool()
        hass = FakeHass()

        c1 = await pool.async_get(hass, "192.168.1.100", 502)
        c2 = await pool.async_get(hass, "192.168.1.100", 502)
        assert c1 is c2, "同一网关必须复用同一条连接"

        # 释放一个引用后，另一个持有者仍然拿到同一条连接
        await pool.async_release(hass, "192.168.1.100", 502)
        c3 = await pool.async_get(hass, "192.168.1.100", 502)
        assert c3 is c1

        await pool.async_release(hass, "192.168.1.100", 502)
        await pool.async_release(hass, "192.168.1.100", 502)
        assert pool._clients == {}, "引用计数归零后应关闭并移除连接"

    _run(scenario())


def test_different_hosts_get_separate_connections() -> None:
    async def scenario() -> None:
        pool = coordinator.U8ConnectionPool()
        hass = FakeHass()

        c1 = await pool.async_get(hass, "192.168.1.100", 502)
        c2 = await pool.async_get(hass, "192.168.1.101", 502)
        assert c1 is not c2

        await pool.async_close_all(hass)
        assert pool._clients == {}

    _run(scenario())


def test_release_unknown_key_is_noop() -> None:
    async def scenario() -> None:
        pool = coordinator.U8ConnectionPool()
        await pool.async_release(FakeHass(), "10.0.0.1", 502)
        assert pool._clients == {}

    _run(scenario())


# ----------------------------------------------------------------------
# 单台设备掉线不能拖垮多台设备共用的连接
# ----------------------------------------------------------------------
def test_slave_no_response_does_not_close_shared_connection() -> None:
    """某台从站无应答时必须保留共享连接。

    真机场景：6 台设备共用一条 TCP 连接，其中 2 台 485 掉线。
    旧代码在每次读失败后都 close()，等于每 5 秒就把连接拆掉重建，
    正在通讯的另外 4 台跟着一起不可用。
    """
    client = coordinator.U8ModbusClient("127.0.0.1", 502)
    client._client = object()  # 占位，避免真的建连接
    closed: list[bool] = []

    original_close = client.close

    def _spy_close() -> None:
        closed.append(True)
        original_close()

    client.close = _spy_close  # type: ignore[method-assign]
    client._connect = lambda: None  # type: ignore[method-assign]
    client._drain_socket = lambda: None  # type: ignore[method-assign]

    # 模拟 pymodbus 的「无应答」异常
    class _NoResponse(Exception):
        pass

    _NoResponse.__name__ = "ModbusIOException"

    def _action():
        raise _NoResponse("No response received after 1 retries")

    import pytest

    with pytest.raises(coordinator.SlaveNoResponse):
        client._run(_action, "读取", slave=3)

    assert closed == [], "从站无应答时绝不能关闭多台设备共用的连接"


def test_transport_error_still_reconnects() -> None:
    """真正的传输层故障仍要关连接重来一次（不能因为上面的改动而漏掉）。"""
    client = coordinator.U8ModbusClient("127.0.0.1", 502)
    client._client = object()
    attempts: list[int] = []

    client._connect = lambda: None  # type: ignore[method-assign]
    client._drain_socket = lambda: None  # type: ignore[method-assign]

    def _action():
        attempts.append(1)
        raise RuntimeError("socket broken")

    import pytest

    with pytest.raises(ConnectionError):
        client._run(_action, "读取", slave=1)

    assert len(attempts) == 2, "传输层故障应重试一次（关连接后重建）"


def test_offline_slave_backs_off_instead_of_blocking_every_round() -> None:
    """掉线设备要退避，不能每轮都等满一个超时拖慢其它设备。"""
    coord = coordinator.U8Coordinator.__new__(coordinator.U8Coordinator)
    coord.device_name = "离线机"
    coord.slave = 3
    coord._fail_count = 0
    coord._skip_rounds = 0
    coord.register_offset = 0
    coord.data = {}

    calls: list[int] = []

    class _Client:
        def read_holding(self, address, count, slave):
            calls.append(slave)
            raise ConnectionError("no response")

    coord.client = _Client()

    class _H:
        async def async_add_executor_job(self, func, *args):
            return func(*args)

    coord.hass = _H()

    async def scenario():
        # 连续失败 6 轮（用 Exception 兜底：桩里的 UpdateFailed 可能与运行时不是同一个类）
        for _ in range(6):
            try:
                await coord._async_update_data()
            except Exception:
                pass
        return coord

    asyncio.run(scenario())

    # 前 2 次失败不跳过，之后开始退避，后续轮次被跳过 → 实际读次数远小于 6
    assert len(calls) < 6, f"应当退避，实际读了 {len(calls)} 次"
    # 被跳过的轮次不计入失败次数（只有真读失败才计），这是刻意的：
    # 退避期间不该把计数越堆越大，否则恢复阈值会失真
    assert coord._fail_count == len(calls)
    assert coord._skip_rounds > 0 or coord._fail_count >= 3


def test_backoff_resets_after_success() -> None:
    """恢复后必须立刻回到每轮都读。"""
    coord = coordinator.U8Coordinator.__new__(coordinator.U8Coordinator)
    coord.device_name = "恢复机"
    coord.slave = 1
    coord._fail_count = 5
    coord._skip_rounds = 4
    coord.register_offset = 0
    coord.data = {}

    class _Client:
        def read_holding(self, address, count, slave):
            return [1, 1, 0, 27] + [0] * 20

    coord.client = _Client()

    class _H:
        async def async_add_executor_job(self, func, *args):
            return func(*args)

    coord.hass = _H()

    async def scenario():
        # 先跳过退避轮次
        for _ in range(4):
            try:
                await coord._async_update_data()
            except Exception:
                pass
        assert coord._skip_rounds == 0
        # 退避结束后成功读一次
        data = await coord._async_update_data()
        return data

    data = asyncio.run(scenario())
    assert data[coordinator.READ_START_REG] == 1
    assert coord._fail_count == 0
    assert coord._skip_rounds == 0
