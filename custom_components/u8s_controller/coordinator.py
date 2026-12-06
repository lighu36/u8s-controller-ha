"""U8 控制器 Modbus TCP 通讯协调器。

一台 Modbus TCP 网关（串口服务器）下可以挂多台 485 控制器，通过从站地址区分。
因此本模块把「连接」与「设备」拆开：

- U8ModbusClient  : 一条 TCP 连接，可被同一网关下的多台设备共用；
- U8ConnectionPool: 按 (host, port) 复用连接并做引用计数；
- U8Coordinator   : 每台控制器一个，持有共享连接 + 自己的从站地址。

读取数据通过 DataUpdateCoordinator 定时轮询，写入在 executor 中同步执行，
避免阻塞 Home Assistant 事件循环。
"""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import logging
import threading
import time
from datetime import timedelta
from collections.abc import Callable
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import (
    READ_END_REG,
    READ_START_REG,
    SLAVE_SCAN_FAST_TIMEOUT,
    SLAVE_SCAN_GAP,
    SLAVE_SCAN_PASSES,
)

_LOGGER = logging.getLogger(__name__)

# 判定寄存器映射时可尝试的偏移，顺序即优先级（同分时取靠前的）
#   0  = 地址 = 寄存器号（实测柯耐弗 U8 面板 + 塔石网关）
#  -1  = 地址 = 寄存器号 - 1（部分老网关固件）
OFFSET_CANDIDATES = (0, -1)

# 写入后多久做一次真实读取校对（秒）。
# 太短会读到设备还没刷新的旧值、把乐观更新覆盖掉；太长用户会看到状态「跳回去」。
# U8 面板收到写指令后需要一点时间刷新自身状态，0.5 秒足够稳定，用户基本察觉不到。
_VERIFY_DELAY = 0.5

# pymodbus 的「连续无应答就断开连接」阈值。
# 默认是 retries+3（retries=1 时为 4），含义是连续 5 次收不到任何响应就
# 主动 close 掉 socket。这个默认值在**多台设备共用一条 TCP 连接**的场景下是灾难：
# 总线上只要有一两台设备掉线（485 线松、面板断电），它们每轮轮询都会各产生
# 一次「无应答」，两次轮询就把计数耗尽，pymodbus 直接把**所有设备共用**的
# 那条连接关掉，正在正常通讯的设备也跟着全部变成不可用，
# 表现为「4 台好的也时好时坏」。
# 因此这里把阈值抬到足够大，让连接只在**真的**传输层故障时才重建。
_MAX_NO_RESPONSES = 1000


class SlaveNoResponse(ConnectionError):
    """某个从站无应答（网关和连接本身是好的）。

    单独定义这个异常，是为了让上层能把「这台设备离线」和
    「网关/网络不通」区分开：前者只影响这一台，绝不能因此关闭
    多台设备共用的 TCP 连接。
    """


def score_registers(values: list[int]) -> int:
    """按协议取值范围给一块寄存器数据打分，用来判断映射是否正确。

    为什么不能只看「有没有应答」
    ----------------------------
    以前判定寄存器映射（1-based / 0-based）的办法是：往某个地址读一个寄存器，
    有应答就认为这个映射是对的。这个思路在塔石网关 + U8 面板上直接失效：
    地址 0 上确实存在一个未使用的哑寄存器（读出来是 24），于是 offset=-1
    也被判定为「有应答」，集成锁定 -1，之后读到的 24 个寄存器整体错位一格 ——
    电源位读到 24、设定温度读到 1℃，界面全乱，写寄存器也写错地址。

    正确做法是看**数据本身合不合理**：电源只能是 0/1、模式只能是 1~6、
    设定温度必须在 5~35℃、室内温度/湿度在合理区间。错位一格的数据几乎必然
    违反这些约束，因此可以据此区分两种映射。

    返回值越高越可信，0 表示完全不像一台 U8。
    """
    if len(values) < 24:
        return 0

    # values[i] 对应协议寄存器号 READ_START_REG + i（即 REG1 起）
    power = values[0]
    mode = values[1]
    fan = values[2]
    set_temp = values[3]
    dew_advance = values[12]
    hum_protect = values[14]
    indoor_temp = values[19]
    indoor_hum = values[20]
    outdoor_temp = values[21]
    dew_temp = values[22]

    # 硬门槛：电源只可能是 0/1、模式只可能是 1~6。
    # 任何一台真实的 U8 都满足，错位一格的数据几乎必然违反其中至少一条。
    # 命中就直接判 0 分，避免「凑巧有几项落在区间里」把错误映射抬上去。
    if power not in (0, 1) or not 1 <= mode <= 6:
        return 0

    score = 6  # 已过硬门槛
    if 0 <= fan <= 5:
        score += 2
    if 5 <= set_temp <= 35:
        score += 3
    elif set_temp == 0:
        # 出厂/复位后温度设定可能还是 0，不算错，只是不加分
        pass
    else:
        score -= 2
    if 5 <= dew_advance <= 50:
        score += 1
    if 50 <= hum_protect <= 90:
        score += 1
    # 测量类寄存器 ×0.1，允许 0（传感器未接时上报 0）
    for raw, lo, hi in (
        (indoor_temp, 0, 600),
        (indoor_hum, 0, 1000),
        (outdoor_temp, -600, 600),
        (dew_temp, -600, 600),
    ):
        if lo <= raw <= hi:
            score += 1
    return score


def detect_register_offset(
    client: U8ModbusClient, slave: int, candidates: tuple[int, ...] = OFFSET_CANDIDATES
) -> int:
    """自动判定这台设备用的是哪种寄存器映射，返回最佳偏移。

    对每个候选偏移读一整块 1~24 号寄存器，用 score_registers 打分，取最高分。
    分数相同时按 candidates 的顺序取第一个（默认 -1，兼容老设备）。
    全部读失败时返回 candidates[0]，让上层走正常的「连不上」流程。
    """
    count = READ_END_REG - READ_START_REG + 1
    best_offset = candidates[0]
    best_score = -1

    for offset in candidates:
        try:
            values = client.read_holding(READ_START_REG + offset, count, slave)
        except Exception as err:  # noqa: BLE001 - 读不到就当这个映射不成立
            _LOGGER.debug("offset=%s 读取失败: %s", offset, err)
            continue
        score = score_registers(values)
        _LOGGER.debug("offset=%s 数据合理性得分 %s", offset, score)
        if score > best_score:
            best_score = score
            best_offset = offset

    if best_score > 0:
        _LOGGER.debug(
            "从站 %s 寄存器映射判定为 offset=%s（得分 %s）", slave, best_offset, best_score
        )
    return best_offset


# 数据合理性得分低于此值就认为「配置的偏移读出来的不是一台 U8」
_SCORE_ACCEPT = 8


def resolve_register_offset(client: U8ModbusClient, slave: int, configured: int) -> int:
    """校验配置里的寄存器偏移，读出来不像 U8 就换成另一个偏移。

    为什么要在启动时再校验一次
    --------------------------
    老版本配置流会把偏移误存成 -1（地址 0 的哑寄存器也会应答），
    用户升级集成后配置里仍然是错的 -1。如果只修配置流，已有条目还是坏的，
    用户必须删掉重加才行。这里在每次加载时用数据打分复核一遍，
    配置错误就自动纠正，用户不需要做任何操作。
    """
    count = READ_END_REG - READ_START_REG + 1
    try:
        values = client.read_holding(READ_START_REG + configured, count, slave)
    except Exception as err:  # noqa: BLE001 - 读不到就交给上层报「连不上」
        _LOGGER.debug("校验偏移时读取失败: %s", err)
        return configured

    score = score_registers(values)
    if score >= _SCORE_ACCEPT:
        return configured

    for candidate in OFFSET_CANDIDATES:
        if candidate == configured:
            continue
        try:
            values = client.read_holding(READ_START_REG + candidate, count, slave)
        except Exception:  # noqa: BLE001
            continue
        candidate_score = score_registers(values)
        if candidate_score > score:
            _LOGGER.warning(
                "从站 %s 配置的寄存器映射 %s 读出的数据不合理（得分 %s），"
                "已自动改用 %s（得分 %s）。建议在集成「重新配置」里保存正确的映射。",
                slave,
                configured,
                score,
                candidate,
                candidate_score,
            )
            return candidate
    return configured


class U8ModbusClient:
    """一条 Modbus TCP 连接，可被多台从站设备共用。

    pymodbus 各版本之间从站参数名变过多次，这里做运行时探测以保持兼容：

    ============  ==================  ==========================
    版本           从站参数            说明
    ============  ==================  ==========================
    2.x            unit               旧接口
    3.6 ~ 3.15     slave              3.8 起 count 变为 keyword-only
    3.16+          device_id          slave 参数已移除
    ============  ==================  ==========================

    由于 3.8 起 ``count`` 为 keyword-only，本模块所有调用一律使用关键字传参。

    一条连接会被同一网关下的多个 coordinator 并发使用（各自在 executor 线程中），
    而 pymodbus 的同步客户端不是线程安全的，因此所有读写都用一把锁串行化。
    """

    # 类级默认值：便于测试用 __new__ 构造时也能安全访问（close/_close_probe）
    _probe_client: Any = None
    _probe_timeout: float | None = None
    _probe_unreachable = False
    # 同样给 _retries 一个默认值：close() 之后重连会走 _init_client，
    # 若实例是测试用 __new__ 造出来的，没有这个默认值会 AttributeError。
    _retries = 1
    _timeout = 3

    def __init__(self, host: str, port: int, timeout: float = 3, retries: int = 1) -> None:
        self._host = host
        self._port = port
        self._timeout = timeout
        self._retries = retries
        self._client: Any = None
        self._slave_param = "slave"
        self._lock = threading.Lock()
        # 扫描用的独立探测连接（见 probe_slave）：复用一条，避免 16 次建连
        self._probe_client: Any = None
        self._probe_timeout: float | None = None
        self._probe_unreachable = False
        self._init_client()

    def _init_client(self) -> None:
        """创建 pymodbus 客户端（兼容不同版本的导入路径）。"""
        try:
            from pymodbus.client import ModbusTcpClient  # pymodbus >= 3.0
        except ImportError:  # pragma: no cover - 旧版本兜底
            from pymodbus.client.sync import ModbusTcpClient  # pymodbus 2.x

        # 内部重试压低到 1：网关响应错位时快速失败，由外层 close + 重连接管，
        # 避免 3 次重试 × 超时 累计十几秒才返回
        self._client = ModbusTcpClient(
            self._host,
            port=self._port,
            timeout=self._timeout,
            retries=self._retries,
        )
        # 抬高「连续无应答断开」阈值，见 _MAX_NO_RESPONSES 的说明。
        # 单台设备掉线不该把多台设备共用的连接拖死。
        with contextlib.suppress(Exception):
            self._client.set_max_no_responses(_MAX_NO_RESPONSES)
        self._slave_param = self._detect_slave_param()

    def _detect_slave_param(self) -> str:
        """探测当前 pymodbus 版本使用的从站地址参数名。"""
        for name in ("device_id", "slave", "unit"):
            try:
                params = inspect.signature(
                    self._client.read_holding_registers
                ).parameters
            except (TypeError, ValueError):  # pragma: no cover - 动态签名
                break
            if name in params:
                return name
        return "slave"

    def _slave_kwargs(self, slave: int) -> dict[str, int]:
        """按探测结果生成从站地址关键字参数。"""
        return {self._slave_param: slave}

    def _connect(self) -> None:
        """建立连接；已连接则直接返回。调用方需持有 self._lock。"""
        if self._client is None:
            self._init_client()
        try:
            connected = self._client.connect()
        except Exception as exc:  # noqa: BLE001 - pymodbus 抛自家异常
            self.close()
            raise ConnectionError(
                f"无法连接 {self._host}:{self._port}: {exc}"
            ) from exc
        if not connected:
            self.close()
            raise ConnectionError(f"无法连接 {self._host}:{self._port}")

    def _run(self, action: Callable[[], Any], what: str, slave: int) -> Any:
        """在锁内执行一次 Modbus 操作，带「连接失败不重试」的快速失败。

        为什么区分三类失败
        ------------------
        1. **连不上网关**（IP 错、网关断电、网线松）：重试没有意义，
           第二次连接一样会等满一个超时。以前这里无脑重试 2 次，
           单次写入要耗 2 × timeout，用户点一下卡片要等 6 秒才报错；
           8 台设备共用一条连接、一把锁，还会互相排队，整轮下来几十秒。
           现在这类失败**立即抛出**，不浪费第二个超时。
        2. **这台从站无应答**（485 线松、面板断电、地址配错）：
           只影响这一台设备。**绝对不能关闭连接** —— 这条 TCP 连接是
           同一网关下所有设备共用的，关掉它会让正常设备一起掉线。
           抛 SlaveNoResponse，由上层把该实体标记为不可用即可。
        3. **连上了但事务错位 / 响应异常**（串口服务器延迟吐响应）：
           这类才值得关连接重来一次。

        action 在连接就绪后调用，返回 pymodbus 响应对象。
        """
        with self._lock:
            last_error: Exception | None = None
            for attempt in range(2):
                try:
                    self._connect()
                except ConnectionError as exc:
                    # 连不上就是连不上，重试只会再等一个超时
                    raise ConnectionError(str(exc)) from exc

                try:
                    self._drain_socket()
                    result = action()
                    if not self._is_error(result):
                        return result
                    last_error = ConnectionError(str(result))
                except Exception as exc:  # noqa: BLE001 - pymodbus 抛自家异常
                    last_error = exc

                # 从站无应答：连接本身是好的，保留它，只报这一台离线。
                # 若在这里 close()，同一网关下其它设备会全部跟着不可用。
                if self._is_no_response(last_error):
                    raise SlaveNoResponse(
                        f"{what} 无应答（从站 {slave} 可能离线）: {last_error}"
                    ) from last_error

                # 响应异常 / 事务错位：丢弃连接后重来一次
                self.close()
                if attempt == 0:
                    continue
            raise ConnectionError(f"{what} 失败: {last_error}")

    @staticmethod
    def _is_no_response(error: Exception | None) -> bool:
        """判断异常是否属于「从站没应答」而不是「传输层坏了」。

        pymodbus 3.x 对无应答抛 ModbusIOException，文案形如
        "No response received after 1 retries..."；而 socket 层故障抛
        ConnectionException。两者的处理方式完全不同：
        前者要保留连接，后者必须重建。
        """
        if error is None:
            return False
        name = type(error).__name__
        if name == "ConnectionException":
            return False
        if name in ("ModbusIOException", "ModbusException"):
            return True
        # 兜底：pymodbus 各版本文案不同，认这几个关键词
        text = str(error).lower()
        return "no response" in text

    def _drain_socket(self) -> None:
        """丢弃 socket 接收缓冲里残留的旧响应。

        塔石这类串口服务器在请求超时后会延迟吐回响应，导致后续请求的
        transaction_id 对不上（"request ask for transaction_id=1 but got id=3"）。
        发请求前把缓冲清空可以避免这种错位。
        """
        client = self._client
        if client is None:
            return
        sock = getattr(client, "socket", None)
        if sock is None:
            return
        # 这里的任何失败都不能影响主流程：不同 pymodbus 版本的 socket
        # 对象可能是原始 socket、封装对象或 None，能力并不一致。
        try:
            sock.setblocking(False)
            for _ in range(64):  # 上限防止网关持续灌数据时死循环
                chunk = sock.recv(4096)
                if not chunk:
                    break
        except Exception:  # noqa: BLE001 - 清理失败一律忽略
            pass
        finally:
            with contextlib.suppress(Exception):
                sock.settimeout(self._timeout)

    @staticmethod
    def _is_error(result: Any) -> bool:
        """判断响应是否为 Modbus 异常响应。"""
        if result is None:
            return True
        checker = getattr(result, "isError", None)
        if callable(checker):
            return bool(checker())
        return False

    def read_holding(self, address: int, count: int, slave: int) -> list[int]:
        """读取指定从站的保持寄存器。

        485 总线偶发丢包时 pymodbus 会关闭连接，这里重建连接再试一次，
        避免单次干扰导致整个实体短暂不可用。
        连不上网关的情况不重试（见 _run），快速失败。
        """
        result = self._run(
            lambda: self._client.read_holding_registers(
                address, count=count, **self._slave_kwargs(slave)
            ),
            f"读取 {self._host} 从站 {slave} 寄存器 {address}",
            slave,
        )
        return list(result.registers)

    def probe_slave(self, address: int, slave: int, timeout: float) -> bool:
        """快速探测某个 485 从站地址上是否真有设备应答。

        与 read_holding 的区别：
        - retries=0：pymodbus 的 retries 是「超时后再等几轮」，扫描 16 个
          不存在的地址时 retries=1 会让每个地址耗时翻倍（0.4s → 0.8s），
          两轮扫描就是 25 秒。扫描必须一次即失败。
        - 使用更短的超时：串口服务器对不存在的从站会一直等到超时；
        - 探测失败不抛异常，只返回 False，方便上层遍历。

        **为什么优先复用主连接（重要）**
        --------------------------------
        塔石 LAN-460 这类串口服务器默认工作在「TCP Server 单路模式」：
        同一时刻只允许**一条** TCP 连接。以前扫描时另建一条探测连接，
        在已经有一台设备被 HA 添加并常驻连接的情况下，
        这条新连接会被网关直接拒绝（ConnectionRefused），
        配置流就报「无法连接」—— 用户看到的现象是「网关明明好好的，
        但添加集成说连不上」，而且怎么重试都一样。

        所以现在先用已存在的共享连接探测（加锁，与轮询串行化）；
        只有这条连接确实不可用时，才退化为临时建一条。

        **连接被重置必须重连（扫描不全的真正原因）**
        --------------------------------------------
        单路模式下，HA 的轮询连接与新连接会互相抢占，网关会**随机 RST**
        掉其中一条。旧实现遇到 RST 就直接 `return False`，而这个 False 会被
        上层当成「该地址上没有设备」—— 于是从这个地址开始，
        **后面所有地址都跟着扫不到**，表现就是「扫描结果不全、每次少几台」。

        因此这里区分两种失败：
        - 地址无应答（ModbusIOException / 超时）→ 该地址确实没设备，返回 False；
        - 连接被 RST / socket 坏掉 → 重连后重试一次，不能当作「没设备」。
        """
        # 1) 优先复用已有的共享连接
        client = self._client
        if client is not None:
            with self._lock:
                for attempt in range(2):
                    try:
                        if not self._connect_if_needed():
                            self._probe_unreachable = True
                            return False
                        self._probe_unreachable = False
                        sock = getattr(client, "socket", None)
                        if sock is None:
                            self.close()
                            continue
                        # 扫描用短超时，结束后必须恢复，否则后续轮询会变慢
                        old_timeout = sock.gettimeout()
                        try:
                            sock.settimeout(timeout)
                        except Exception:  # noqa: BLE001
                            old_timeout = None
                        try:
                            result = client.read_holding_registers(
                                address, count=1, **self._slave_kwargs(slave)
                            )
                        finally:
                            if old_timeout is not None:
                                with contextlib.suppress(Exception):
                                    sock.settimeout(old_timeout)
                        return not self._is_error(result)
                    except Exception as exc:  # noqa: BLE001
                        # 地址无应答：确定该地址没设备，直接返回
                        if self._is_no_response(exc):
                            return False
                        # 连接层故障（RST/断开）：重连后再试一次
                        self.close()
                        if attempt == 0:
                            time.sleep(0.05)
                            continue
                        return False
                return False

        # 2) 没有共享连接（首次配置、还没有任何条目）：临时建一条
        for attempt in range(2):
            try:
                if self._probe_client is None or self._probe_timeout != timeout:
                    self._close_probe()
                    try:
                        from pymodbus.client import ModbusTcpClient  # pymodbus >= 3.0
                    except ImportError:  # pragma: no cover - 旧版本兜底
                        from pymodbus.client.sync import ModbusTcpClient  # pymodbus 2.x

                    self._probe_client = ModbusTcpClient(
                        self._host, port=self._port, timeout=timeout, retries=0
                    )
                    with contextlib.suppress(Exception):
                        self._probe_client.set_max_no_responses(_MAX_NO_RESPONSES)
                    self._probe_timeout = timeout

                if not self._probe_client.connect():
                    # 连不上网关：后面的地址也一样连不上，直接标记，避免逐个重试
                    self._probe_unreachable = True
                    return False
                self._probe_unreachable = False

                result = self._probe_client.read_holding_registers(
                    address, count=1, **self._slave_kwargs(slave)
                )
                return not self._is_error(result)
            except Exception as exc:  # noqa: BLE001
                # 地址无应答 → 确实没设备；连接被 RST → 重连后再试
                if self._is_no_response(exc):
                    return False
                self._close_probe()
                if attempt == 0:
                    time.sleep(0.05)
                    continue
                return False
        return False

    # ------------------------------------------------------------------
    # 扫描专用：一条连接 + 裸 Modbus 帧 + 间隔 + 补扫
    # ------------------------------------------------------------------
    def scan_slaves_shared(
        self, start: int, end: int, timeout: float, address: int = 1
    ) -> list[int]:
        """扫描一段从站地址，返回有设备应答的地址列表（已排序）。

        「扫描不全」的真正原因（实测定位，别再改回小超时）
        ------------------------------------------------
        塔石 LAN-460 固件遇到**不存在的从站地址**时，485 串口会**卡住
        1~3 秒**等一个永远不来的应答。这期间网关不再处理任何请求，
        紧跟其后的 1~2 个真实设备请求会被直接吞掉。
        所以「先扫 1、2 号空地址 → 3、4 号设备必然丢失」，
        现象就是「每次扫描都少两三台，而且总缺靠前的那几台」。

        两阶段扫描（又快又全）
        --------------------
        阶段 A：用短超时（SLAVE_SCAN_FAST_TIMEOUT=0.25s）把 16 个地址快速过一遍。
                真实设备 40ms 就回包，能立刻确认大部分设备。
        阶段 B：对阶段 A 没应答的地址，用长超时（SLAVE_SCAN_TIMEOUT=1.8s）
                逐个复查。长超时保证网关彻底恢复，被吞掉的设备在这里救回来。
        实测连续 6 轮 100% 稳定，整轮约 20 秒。

        为什么复用同一条连接
        ------------------
        塔石网关关闭的连接槽位不会立刻释放，反复新建连接会被
        ConnectionRefused / Reset 拒掉。整轮扫描只用一条连接，全程不开关。

        为什么发裸帧而不走 pymodbus
        --------------------------
        pymodbus 对无应答地址会走 retries + transaction 层反复 select，
        单个空地址实测 3~5 秒。这里一个空地址只花一个 timeout。
        """
        import struct as _struct

        found: list[int] = []
        deferred: list[int] = []

        with self._lock:
            try:
                self._connect()
            except ConnectionError:
                self._probe_unreachable = True
                return []

            old_timeout = None
            with contextlib.suppress(Exception):
                old_timeout = self._client.socket.gettimeout()

            def _try(slave: int, use_timeout: float) -> bool:
                try:
                    return self._probe_on_socket(slave, address, use_timeout, _struct)
                except ConnectionError:
                    # 连接坏了：重连再试一次，绝不把「连接断」当成「没设备」
                    with contextlib.suppress(ConnectionError):
                        self.close()
                        self._connect()
                        return self._probe_on_socket(
                            slave, address, use_timeout, _struct
                        )
                    return False

            try:
                # 阶段 A：短超时快速过一遍
                for slave in range(start, end + 1):
                    if _try(slave, SLAVE_SCAN_FAST_TIMEOUT):
                        found.append(slave)
                    else:
                        deferred.append(slave)
                    if SLAVE_SCAN_GAP:
                        time.sleep(SLAVE_SCAN_GAP)

                # 阶段 B：对没应答的地址用长超时复查
                for _pass in range(max(1, SLAVE_SCAN_PASSES)):
                    if not deferred:
                        break
                    still: list[int] = []
                    for slave in deferred:
                        if _try(slave, timeout):
                            found.append(slave)
                        else:
                            still.append(slave)
                        if SLAVE_SCAN_GAP:
                            time.sleep(SLAVE_SCAN_GAP)
                    deferred = still
            finally:
                if old_timeout is not None:
                    sock_now = getattr(self._client, "socket", None)
                    if sock_now is not None:
                        with contextlib.suppress(Exception):
                            sock_now.settimeout(old_timeout)
            self._probe_unreachable = False

        found.sort()
        return found

    def _probe_on_socket(
        self, slave: int, address: int, timeout: float, _struct: Any
    ) -> bool:
        """在共享连接的 socket 上探测一个从站，返回是否有设备应答。

        连接若已坏，抛 ConnectionError（由 scan 负责重连），
        而不是静默返回 False —— 静默 False 会被当成「该地址没设备」，
        正是「扫描不全」的元凶。
        """
        client = self._client
        sock = getattr(client, "socket", None) if client is not None else None
        if sock is None:
            raise ConnectionError("socket 不可用")

        try:
            # 清掉可能残留的上一帧数据，避免事务号错位
            with contextlib.suppress(Exception):
                sock.settimeout(0)
                while sock.recv(4096):
                    pass

            sock.settimeout(timeout)
            sock.sendall(
                _struct.pack(
                    ">HHHBBHH", 0x8000 | (slave & 0xFF), 0, 6, slave, 3, address, 1
                )
            )
            deadline = time.monotonic() + timeout
            buf = b""
            while len(buf) < 7:
                remain = deadline - time.monotonic()
                if remain <= 0:
                    return False  # 地址无应答（不是连接问题）
                sock.settimeout(remain)
                chunk = sock.recv(7 - len(buf))
                if not chunk:
                    raise ConnectionError("对端关闭连接")
                buf += chunk
            _tid, _pid, length, unit = _struct.unpack(">HHHB", buf)
            pdu_len = max(0, length - 1)
            pdu = b""
            while len(pdu) < pdu_len:
                remain = deadline - time.monotonic()
                if remain <= 0:
                    return False
                sock.settimeout(remain)
                chunk = sock.recv(pdu_len - len(pdu))
                if not chunk:
                    raise ConnectionError("对端关闭连接")
                pdu += chunk
            # 必须是本从站回的、合法功能码，才算命中（防止错位帧误判）
            if unit != slave:
                return False
            return bool(pdu) and pdu[0] in (0x03, 0x83)
        except (TimeoutError, OSError) as exc:
            # socket 超时在 Python 3.10+ 是 TimeoutError（OSError 子类），
            # 但 recv 超时也可能抛 socket.timeout —— 这两者都是「无应答」。
            if isinstance(exc, TimeoutError) or type(exc).__name__ == "timeout":
                return False
            raise ConnectionError(str(exc)) from exc

    def _connect_if_needed(self) -> bool:
        """在已持有 self._lock 的前提下确保连接可用，返回是否可用。"""
        try:
            self._connect()
            return True
        except ConnectionError:
            return False

    def _close_probe(self) -> None:
        if self._probe_client is not None:
            with contextlib.suppress(Exception):
                self._probe_client.close()
        self._probe_client = None

    def check_gateway(self, timeout: float = 1.0) -> bool:
        """只验证网关 TCP 端口是否可连（不涉及从站地址）。

        用来区分两种完全不同的失败：
        - 网关连不上 → 用户该去查 IP / 端口 / 网线；
        - 网关能连但没有从站应答 → 用户该去查 485 接线和地址。

        **已有共享连接时不能再另建一条**：单路模式的串口服务器
        只允许一条 TCP 连接，第二条会被直接拒绝，从而把
        「网关正常」误判成「连不上」。所以先看现有连接是否可用。
        """
        client = self._client
        if client is not None:
            try:
                with self._lock:
                    return self._connect_if_needed()
            except Exception:  # noqa: BLE001
                return False

        probe: Any = None
        try:
            try:
                from pymodbus.client import ModbusTcpClient  # pymodbus >= 3.0
            except ImportError:  # pragma: no cover
                from pymodbus.client.sync import ModbusTcpClient  # pymodbus 2.x

            probe = ModbusTcpClient(
                self._host, port=self._port, timeout=timeout, retries=1
            )
            return bool(probe.connect())
        except Exception:  # noqa: BLE001
            return False
        finally:
            if probe is not None:
                with contextlib.suppress(Exception):
                    probe.close()


    def write_register(self, address: int, value: int, slave: int) -> None:
        """写指定从站的单个保持寄存器（功能码 06）。"""
        with self._lock:
            last_error: Exception | None = None
            for attempt in range(2):
                try:
                    self._connect()
                    self._drain_socket()
                    result = self._client.write_register(
                        address, value & 0xFFFF, **self._slave_kwargs(slave)
                    )
                    if not self._is_error(result):
                        return
                    last_error = ConnectionError(str(result))
                except Exception as exc:  # noqa: BLE001
                    last_error = exc
                self.close()
                if attempt == 0:
                    continue
            raise ConnectionError(
                f"写入 {self._host} 从站 {slave} 寄存器 {address}={value} 失败: {last_error}"
            )

    def write_registers(self, address: int, values: list[int], slave: int) -> None:
        """写连续多个保持寄存器（功能码 16）。

        为什么要用 FC16 而不是连着发几个 FC06
        ------------------------------------
        U8 的「电源(1)」和「工作模式(2)」是相邻寄存器，切换模式必须两个都写。
        用 FC06 写两次就是两个完整的「请求-响应」往返：485 上每帧约 30~60ms，
        串口服务器再加一层缓冲，两次写往往要 150ms 以上。
        FC16 一次把两个值打包发过去，只需一个往返，切换手感明显变快，
        而且模式与电源在同一帧里生效，不会出现「先按旧模式启动一下」的中间态。

        values 按寄存器顺序排列，第 i 个值写入 address + i。
        """
        if not values:
            return
        payload = [int(v) & 0xFFFF for v in values]
        with self._lock:
            last_error: Exception | None = None
            for attempt in range(2):
                try:
                    self._connect()
                    self._drain_socket()
                    result = self._client.write_registers(
                        address, payload, **self._slave_kwargs(slave)
                    )
                    if not self._is_error(result):
                        return
                    last_error = ConnectionError(str(result))
                except Exception as exc:  # noqa: BLE001
                    last_error = exc
                self.close()
                if attempt == 0:
                    continue
            raise ConnectionError(
                f"批量写入 {self._host} 从站 {slave} 寄存器 {address}+{len(payload)} 失败: "
                f"{last_error}"
            )

    def close(self) -> None:
        """关闭连接（含扫描用的探测连接）。"""
        self._close_probe()
        if self._client is not None:
            with contextlib.suppress(Exception):
                self._client.close()
            self._client = None


class U8ConnectionPool:
    """按 (host, port) 复用 Modbus TCP 连接，并做引用计数。

    同一网关下挂多台控制器时只会建立一条 TCP 连接，避免部分串口服务器
    并发连接数不足（常见仅 1~2 条）导致设备连不上。
    """

    def __init__(self) -> None:
        self._clients: dict[tuple[str, int], tuple[U8ModbusClient, int]] = {}

    async def async_get(
        self, hass: HomeAssistant, host: str, port: int
    ) -> U8ModbusClient:
        """获取（或创建）一条连接，引用计数 +1。"""
        key = (host, port)
        existing = self._clients.get(key)
        if existing is not None:
            client, refs = existing
            self._clients[key] = (client, refs + 1)
            return client

        client = await hass.async_add_executor_job(U8ModbusClient, host, port)
        self._clients[key] = (client, 1)
        _LOGGER.debug("建立新的 Modbus 连接 %s:%s", host, port)
        return client

    async def async_release(self, hass: HomeAssistant, host: str, port: int) -> None:
        """释放连接，引用计数归零时真正关闭。"""
        key = (host, port)
        entry = self._clients.get(key)
        if entry is None:
            return
        client, refs = entry
        if refs <= 1:
            self._clients.pop(key, None)
            await hass.async_add_executor_job(client.close)
            _LOGGER.debug("关闭 Modbus 连接 %s:%s", host, port)
        else:
            self._clients[key] = (client, refs - 1)

    async def async_close_all(self, hass: HomeAssistant) -> None:
        """关闭全部连接（HA 停止时调用）。"""
        clients = [client for client, _ in self._clients.values()]
        self._clients.clear()
        for client in clients:
            await hass.async_add_executor_job(client.close)


class U8Coordinator(DataUpdateCoordinator[dict[int, int]]):
    """按设备维护的轮询协调器。数据以"协议寄存器号"为键。"""

    def __init__(
        self,
        hass: HomeAssistant,
        client: U8ModbusClient,
        name: str,
        slave: int,
        scan_interval: int,
        register_offset: int,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=name,
            update_interval=timedelta(seconds=scan_interval),
        )
        self.client = client
        self.slave = slave
        self.register_offset = register_offset
        self.device_name = name
        self._write_lock = asyncio.Lock()
        # 离线退避状态（见 _async_update_data）
        self._fail_count = 0
        self._skip_rounds = 0

    def _to_address(self, reg: int) -> int:
        """协议寄存器号 -> Modbus 地址。"""
        return reg + self.register_offset

    async def _async_update_data(self) -> dict[int, int]:
        """轮询读取寄存器 1~24，返回 {寄存器号: 值}。

        离线从站的退避
        --------------
        一台设备掉线后，每轮轮询都要等满一个超时（3 秒）才失败。
        6 台设备里有 2 台掉线，就意味着每一轮都白白花 6 秒在等超时上，
        而所有这些等待都发生在**同一把共享锁**里，会直接拖慢正常设备
        （表现为「好的那几台反应也变慢了」）。

        因此连续失败到一定次数后跳过若干轮轮询：既能让实体保持「不可用」
        状态（用户能看出这台掉线了），又不至于每轮都去等超时。
        一旦恢复就立刻清空计数，回到每轮都读。
        """
        start_addr = self._to_address(READ_START_REG)
        count = READ_END_REG - READ_START_REG + 1

        # 退避中：跳过本轮，沿用上一轮的失败状态
        if self._skip_rounds > 0:
            self._skip_rounds -= 1
            raise UpdateFailed(
                f"{self.device_name} 离线（从站 {self.slave} 无应答），"
                f"退避中，剩余 {self._skip_rounds} 轮后重试"
            )

        try:
            values = await self.hass.async_add_executor_job(
                self.client.read_holding, start_addr, count, self.slave
            )
        except Exception as exc:  # noqa: BLE001
            self._fail_count += 1
            self._skip_rounds = self._backoff_rounds()
            if self._skip_rounds:
                _LOGGER.debug(
                    "%s（从站 %s）连续失败 %s 次，接下来跳过 %s 轮轮询",
                    self.device_name,
                    self.slave,
                    self._fail_count,
                    self._skip_rounds,
                )
            raise UpdateFailed(f"读取 {self.device_name} 失败: {exc}") from exc

        # 成功：清空退避状态
        self._fail_count = 0
        self._skip_rounds = 0

        if len(values) < count:
            raise UpdateFailed(
                f"读取 {self.device_name} 数据不完整: 期望 {count} 个寄存器，实得 {len(values)}"
            )

        data: dict[int, int] = {}
        for i, value in enumerate(values):
            reg = READ_START_REG + i
            data[reg] = int(value)
        return data

    def _backoff_rounds(self) -> int:
        """根据连续失败次数算出该跳过几轮。

        前 2 次失败不跳过（偶发丢包要能马上自愈），
        之后逐步拉长到最多 12 轮（默认 5 秒间隔下约 1 分钟重试一次），
        既能及时感知恢复，又不会让掉线设备一直拖慢总线。
        """
        if self._fail_count <= 2:
            return 0
        return min(2 ** (self._fail_count - 2), 12)

    async def async_write(self, reg: int, value: int, refresh: bool = True) -> None:
        """写单个寄存器，写成功后立即乐观更新本地数据。

        为什么不再在写完后调 ``async_request_refresh()``
        ------------------------------------------------
        HA 的 ``async_request_refresh()`` 内部是一个
        ``Debouncer(cooldown=10 秒, immediate=False)``：调用后要**等满 10 秒**
        才真正去读设备。用户点一下卡片，界面 10 秒后才变，体感就是「没反应」，
        于是反复点击，反而发出多次写。

        现在的做法：
        1. 写成功 → 立刻把新值合并进 ``coordinator.data`` 并
           ``async_set_updated_data()``，前端**同一个 tick** 就拿到新状态；
        2. 不阻塞服务调用返回；
        3. 1 秒后再排一次真实读取做校对（设备若拒写，例如键盘锁，
           乐观值会被真实值纠正回来）。

        refresh=False 时不排校对，便于一次操作写多个寄存器后统一校对。
        """
        address = self._to_address(reg)
        async with self._write_lock:
            try:
                await self.hass.async_add_executor_job(
                    self.client.write_register, address, value, self.slave
                )
            except Exception as exc:  # noqa: BLE001
                raise HomeAssistantError(
                    f"写入 {self.device_name} 寄存器 {reg} 失败: {exc}"
                ) from exc

        self._apply_optimistic({reg: value})
        if refresh:
            self._schedule_verify()

    async def async_write_many(self, values: dict[int, int]) -> None:
        """依次写入多个寄存器，结束后统一乐观更新并排一次校对。

        values: {寄存器号: 原始值}
        """
        for reg, value in values.items():
            await self.async_write(reg, value, refresh=False)
        self._schedule_verify()

    async def async_write_block(
        self, start_reg: int, values: list[int], fallback: dict[int, int] | None = None
    ) -> None:
        """用功能码 16 一次写入一段连续寄存器。

        连续寄存器（例如 电源=1、模式=2）合成一帧发送，只花一个往返，
        比逐个 FC06 快一倍以上，并且两个值在同一帧里生效。

        部分老固件可能不支持 FC16，因此失败时自动回退到逐个写
        （fallback 或按 values 顺序推导）。
        """
        address = self._to_address(start_reg)
        payload = [int(v) & 0xFFFF for v in values]
        try:
            async with self._write_lock:
                await self.hass.async_add_executor_job(
                    self.client.write_registers, address, payload, self.slave
                )
        except Exception as exc:  # noqa: BLE001 - 回退到逐个写
            _LOGGER.debug(
                "%s 批量写入寄存器 %s 失败（%s），回退为逐个写入",
                self.device_name,
                start_reg,
                exc,
            )
            pairs = fallback or {
                start_reg + i: v for i, v in enumerate(payload)
            }
            await self.async_write_many(pairs)
            return

        self._apply_optimistic(
            {start_reg + i: int(v) for i, v in enumerate(payload)}
        )
        self._schedule_verify()

    def _apply_optimistic(self, updates: dict[int, int]) -> None:
        """把刚写入的值合并进本地数据并推送给前端。

        只改这几个寄存器，其余保持上一轮轮询的结果，
        所以当前温度、湿度等读数不会因为一次写而闪空。
        """
        data = dict(self.data or {})
        data.update({reg: int(value) for reg, value in updates.items()})
        # async_set_updated_data 会同时更新 data 并通知所有监听实体。
        # 用 getattr 兜底：极老的 HA 或测试桩可能没有这个方法，
        # 此时退化为直接改 data，功能不受影响，只是监听者晚一个轮询才刷新。
        notify = getattr(self, "async_set_updated_data", None)
        if callable(notify):
            notify(data)
        else:  # pragma: no cover - 仅测试桩/极老版本
            self.data = data

    def _schedule_verify(self) -> None:
        """1 秒后真实读一次做校对（不 debounce、不阻塞调用方）。

        为什么是 1 秒：U8 面板收到写指令后需要一点时间刷新自身状态，
        立刻读可能读到旧值，反而把刚做的乐观更新覆盖掉。
        1 秒足够设备稳定，用户也基本察觉不到。
        """
        hass = getattr(self, "hass", None)
        create_task = getattr(hass, "async_create_task", None)
        if create_task is None:
            return

        async def _verify() -> None:
            await asyncio.sleep(_VERIFY_DELAY)
            refresh = getattr(self, "async_refresh", None)
            if not callable(refresh):  # pragma: no cover - 仅测试桩
                return
            try:
                # async_refresh 无 debounce，立即读
                await refresh()
            except Exception as err:  # noqa: BLE001 - 校对失败不影响已完成的写
                _LOGGER.debug("%s 写入后校对读取失败: %s", self.device_name, err)

        try:
            create_task(_verify())
        except Exception as err:  # noqa: BLE001 - 事件循环不可用时静默跳过
            _LOGGER.debug("%s 无法排定校对任务: %s", self.device_name, err)

