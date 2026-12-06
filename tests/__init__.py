"""U8 控制器集成的测试包。

存在这个文件（而不是让 pytest 用 rootdir 自动插入 sys.path）是为了让
``tests/`` 成为一个真正的包，测试之间可以互相 import：

    from tests.test_real_modbus_e2e import FakeModbusGateway

如果没有它，pytest 会把 ``tests/`` 目录本身插到 ``sys.path`` 前面，
``tests`` 这个包名就不可见；本地用 ``python -m pytest``（会把 cwd 也加进去）
碰巧能过，但 CI 里直接调 ``pytest`` 就会报
``ModuleNotFoundError: No module named 'tests'``。
"""
