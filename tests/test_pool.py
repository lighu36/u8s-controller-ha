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
