"""U8 系列控制器 Modbus TCP 集成 - 常量定义。

协议来源：控制器通讯协议.xlsx
设备型号：U8Swifi-HDYH1 / U8S-DP
串口参数：9600, 8N1（本集成走 Modbus TCP，经网口/串口服务器接入）

寄存器编号含义（取自协议文档"寄存器号"列）：
    1=开关机  2=工作模式  3=风速  4=温度设定  5=风机受控
    6=控温带宽  7=二级制热温控带宽  8=掉电记忆  9=NC  10=键盘锁
    11=背光状态  12=外置传感器设置  13=露点保护提前量  14=防结露保护模式
    15=湿度控制保护  16=风盘带宽  17=低温保护  18=大温差同时启动
    19=继电器输出状态(RO,bit)  20=内探温度(RO)  21=内置湿度(RO)
    22=外探温度(RO)  23=露点温度(RO)  24=出错标志(RO,bit)
"""

from __future__ import annotations

DOMAIN = "u8s_controller"

# 平台
PLATFORMS = ["climate", "sensor", "binary_sensor", "number", "select", "switch"]

# 配置键
CONF_NAME = "name"
CONF_HOST = "host"
CONF_PORT = "port"
CONF_SLAVE = "slave"
CONF_SCAN_INTERVAL = "scan_interval"
CONF_REGISTER_OFFSET = "register_offset"

# 默认值
DEFAULT_NAME = "U8 控制器"
DEFAULT_PORT = 502
DEFAULT_SLAVE = 1
# 轮询间隔（秒）。Modbus 是主从结构，设备无法主动上报，只能由 HA 定期读。
# 一条总线只挂 1 台从站时，一次读 1~24 共 24 个寄存器只需一帧（约 100~150ms），
# 5 秒间隔的总线占用率约 3%，非常安全，而「别人在面板上改状态 -> HA 发现」的
# 最大延迟从 30 秒降到 5 秒。多台设备共用一条 485 总线时可适当放大。
DEFAULT_SCAN_INTERVAL = 5
# 协议文档中的"寄存器号"从 1 开始，但「寄存器号」和「Modbus 地址」的对应
# 关系因网关固件而异：
#   register_offset = 0  → 地址 = 寄存器号（实测柯耐弗 U8 面板 + 塔石网关如此）
#   register_offset = -1 → 地址 = 寄存器号 - 1
# 默认取 0：实测 U8Swifi-HDYH1 面板走塔石网关时是 1:1 映射，地址 0 上还有
# 一个未使用的哑寄存器（读出来是 24），因此不能靠「地址 0 有没有应答」判断映射。
# 配置流会用数据合理性打分自动判定（见 coordinator.score_registers），
# 已有条目在加载时也会复核纠正。
DEFAULT_REGISTER_OFFSET = 0

MANUFACTURER = "U8"
MODEL = "U8Swifi-HDYH1 / U8S-DP"

# ---- 寄存器号（协议文档 1-based）----
REG_POWER = 1                 # 开关机 0=关机 1=开机 RW
REG_MODE = 2                  # 工作模式 RW
REG_FAN_SPEED = 3             # 风速设定 RW
REG_TARGET_TEMP = 4           # 温度设定 5~35 RW
REG_FAN_CONTROLLED = 5        # 风机受控 0=不受控 1=受控 RW
REG_CONTROL_BAND = 6          # 控温带宽 1~6 (代表 0.5~3℃, ×0.5) RW
REG_SECOND_HEAT_BAND = 7      # 二级制热温控带宽 0~6 (0禁用) RW
REG_POWER_LOSS_MEMORY = 8     # 掉电记忆 0=不记忆 1=记忆 RW
REG_KEYPAD_LOCK = 10          # 键盘锁 0=不锁 1=锁定 RW
REG_BACKLIGHT = 11            # 背光: 高字节待机背光(0全灭1默认2光线感应) 低字节亮度(0~100) RW
REG_EXT_SENSOR = 12           # 外置传感器默认温度 10~25℃ RW
REG_DEW_POINT_ADVANCE = 13    # 露点保护提前量 5~50 (×0.1 → 0.5~5℃) RW
REG_ANTI_CONDENSATION = 14    # 防结露保护模式 0露点 1湿度 2露点+湿度 RW
REG_HUMIDITY_PROTECT = 15     # 湿度控制保护设定 50~90% RW
REG_FAN_COIL_BAND = 16        # 地冷+风盘停风盘带宽 20~60 (×0.1 → 2~6℃) RW
REG_LOW_TEMP_PROTECT = 17     # 低温保护 0禁用 3~10℃ RW
REG_BIG_TEMP_DIFF = 18        # 大温差同时启动 30~60 (×0.1 → 3~6℃) RW
REG_RELAY_STATUS = 19         # 继电器输出状态 RO (bit)
REG_INDOOR_TEMP = 20          # 内探测量温度 RO (×0.1)
REG_INDOOR_HUMIDITY = 21      # 内置测量湿度 RO (×0.1)
REG_OUTDOOR_TEMP = 22         # 外探测量温度 RO (×0.1)
REG_DEW_POINT_TEMP = 23       # 露点温度 RO (×0.1)
REG_ERROR_FLAGS = 24          # 出错标志 ER RO (bit)

# 一次读取覆盖的寄存器范围（1~24，跳过未用的 9）
READ_START_REG = 1
READ_END_REG = 24

# ---- 工作模式 (REG_MODE) ----
MODE_HEAT = 1                 # 制热
MODE_COOL = 2                 # 制冷
MODE_FAN = 3                  # 通风
MODE_FLOOR_HEAT = 4           # 地暖
MODE_HEAT_FLOOR = 5           # 地暖+制热（地暖 + 风机盘管同时制热）
MODE_COOL_FLOOR = 6           # 地冷+制冷（地冷 + 风机盘管同时制冷）

# 中文名 -> 寄存器值。名字即界面上看到的文案，改名字必须同步改卡片。
MODE_TO_VALUE = {
    "制热": MODE_HEAT,
    "制冷": MODE_COOL,
    "通风": MODE_FAN,
    "地暖": MODE_FLOOR_HEAT,
    "地暖+制热": MODE_HEAT_FLOOR,
    "地冷+制冷": MODE_COOL_FLOOR,
}
VALUE_TO_MODE = {v: k for k, v in MODE_TO_VALUE.items()}

# ---- climate 的「模式」与「预设」分工 ----
# 设备只有一个模式寄存器 REG_MODE(2)，6 个取值。分层方式（B2）：
#
#   模式（hvac_mode）：关 / 制热 / 制冷 / 通风     → 写 REG_MODE 1 / 2 / 3
#   预设（preset_mode）：制热 / 制冷 / 地暖 / 地暖+制热 / 地冷+制冷
#                        → 写 REG_MODE 1 / 2 / 4 / 5 / 6
#
# 为什么模式层必须是标准枚举
# -------------------------
# 本集成不再附带自定义卡片，直接用 HA 官方 thermostat 卡片。
# 官方卡片的「模式」文案由前端本地化表写死，只能显示标准枚举对应的中文：
#   off → 关、heat → 制热、cool → 制冷、fan_only → 送风。
# 另外 climate.set_hvac_mode 用 Coerce(HVACMode) 校验参数，中文塞进
# hvac_modes 点一下就会因枚举转换失败而报错，前端表现为「点了没反应」。
#
# 为什么预设仍放全部 5 项（B2，用户指定）
# --------------------------------------
# 制热/制冷在模式和预设里各有一个入口，写的是同一个寄存器值（1/2），
# 不冲突，只是两个地方都能选到。好处是所有模式都能从预设一次选中，
# 而地暖/地暖+制热/地冷+制冷 只能从预设进入 —— 它们没有对应的标准枚举。
#
# 设备处于 4/5/6 时，hvac_mode 按冷热归属上报（4、5 → 制热，6 → 制冷），
# 于是「模式」显示冷热方向、「预设」显示具体回路。
HVAC_LABEL_OFF = "关"
HVAC_LABEL_HEAT = "制热"
HVAC_LABEL_COOL = "制冷"
HVAC_LABEL_FAN = "通风"
# 顺序按用户指定：关、制热、制冷、通风
HVAC_LABELS = [
    HVAC_LABEL_OFF,
    HVAC_LABEL_HEAT,
    HVAC_LABEL_COOL,
    HVAC_LABEL_FAN,
]

# 预设：全部 5 种冷暖模式，顺序按用户指定。
# 「关 / 通风」不在预设里 —— 它们只属于「模式」那一层。
MODE_PRESET_OPTIONS = [
    "制热",
    "制冷",
    "地暖",
    "地暖+制热",
    "地冷+制冷",
]

# 设备模式值 -> hvac_mode 归属（4、5 制热，6 制冷，1/2/3 各自对应）
MODE_TO_HVAC_LABEL = {
    MODE_HEAT: HVAC_LABEL_HEAT,
    MODE_COOL: HVAC_LABEL_COOL,
    MODE_FAN: HVAC_LABEL_FAN,
    MODE_FLOOR_HEAT: HVAC_LABEL_HEAT,
    MODE_HEAT_FLOOR: HVAC_LABEL_HEAT,
    MODE_COOL_FLOOR: HVAC_LABEL_COOL,
}

# 界面上「模式 + 预设」合计能表达的全部状态（文档与测试用）
MODE_UI_OFF = HVAC_LABEL_OFF
MODE_UI_FAN = HVAC_LABEL_FAN
MODE_UI_OPTIONS = HVAC_LABELS + MODE_PRESET_OPTIONS

# 兼容旧名字（早期版本「关」是放在 preset 里的）
MODE_OFF_LABEL = HVAC_LABEL_OFF

# ---- 485 从站地址自动识别 ----
# 添加设备时不再让用户填地址：配置流第一步只问 IP/端口，集成扫描 1~16
# 找出真正应答的从站，第二步让用户一次勾选全部添加。
SLAVE_SCAN_START = 1
SLAVE_SCAN_END = 16

# 单地址「复查」超时（秒）。**这是修复「扫描不全」的关键参数，不要调小。**
#
# 实测根因（塔石 LAN-460 固件行为）：
#   网关向**不存在的从站**发请求后，485 串口会**卡住 1~3 秒**在等应答。
#   这段时间内网关不处理后续请求，紧跟其后的 1~2 个真实设备请求会被吞掉。
#   于是「先扫 1、2 号（空）→ 3、4 号设备必然丢失」，
#   现象就是「每次扫描少两三台，总缺靠前的几台」。
#
# 所以扫描分两阶段：先用很短的超时快速过一遍（大部分真实设备 40ms 就回包），
# 没应答的地址最后再用这个长超时逐个复查 —— 长超时保证网关彻底恢复，
# 被吞掉的设备就能救回来。实测连续 6 轮 100% 稳定。
#
# 想更快：去塔石网关后台把「串口响应超时」改小（如 200ms），
# 再把这里同步调小，扫描会快好几倍。
SLAVE_SCAN_TIMEOUT = 1.8

# 第一阶段快速扫描的超时（秒）。真实设备 40ms 就回包，0.25s 有 6 倍余量。
SLAVE_SCAN_FAST_TIMEOUT = 0.25

# 相邻两次探测之间的间隔（秒）。
SLAVE_SCAN_GAP = 0.02

# 复查轮数：第一阶段没应答的地址，用 SLAVE_SCAN_TIMEOUT 再复查几轮。
SLAVE_SCAN_PASSES = 1

# ---- 风速 (REG_FAN_SPEED) ----
FAN_AUTO = 0                  # 自动风
FAN_ULTRA_LOW = 1             # 超低速风
FAN_LOW = 2                   # 低速风
FAN_MEDIUM = 3                # 中速风
FAN_HIGH = 4                  # 高速风
FAN_ULTRA_HIGH = 5            # 超高速风

FAN_TO_VALUE = {
    "自动风": FAN_AUTO,
    "超低速": FAN_ULTRA_LOW,
    "低速": FAN_LOW,
    "中速": FAN_MEDIUM,
    "高速": FAN_HIGH,
    "超高速": FAN_ULTRA_HIGH,
}
VALUE_TO_FAN = {v: k for k, v in FAN_TO_VALUE.items()}

# ---- 低温保护 (REG_LOW_TEMP_PROTECT) ----
# 协议为 0=禁用 / 3~10℃，1~2 为非法值，故用 select 而非 number 暴露。
LOW_TEMP_PROTECT_TO_VALUE = {
    "禁用": 0,
    "3℃": 3,
    "4℃": 4,
    "5℃": 5,
    "6℃": 6,
    "7℃": 7,
    "8℃": 8,
    "9℃": 9,
    "10℃": 10,
}

# ---- 防结露保护模式 (REG_ANTI_CONDENSATION) ----
ANTI_COND_TO_VALUE = {
    "露点保护": 0,
    "湿度保护": 1,
    "露点+湿度": 2,
}
VALUE_TO_ANTI_COND = {v: k for k, v in ANTI_COND_TO_VALUE.items()}

# ---- 背光待机状态 (REG_BACKLIGHT 高字节) ----
BACKLIGHT_STANDBY_TO_VALUE = {
    "全灭": 0,
    "默认": 1,
    "光线感应": 2,
}
VALUE_TO_BACKLIGHT_STANDBY = {v: k for k, v in BACKLIGHT_STANDBY_TO_VALUE.items()}

# ---- 继电器输出状态 (REG_RELAY_STATUS) 位定义 ----
RELAY_BITS = {
    0: "辐射阀输出",
    1: "风盘阀输出",
    2: "低速风",
    3: "中速风",
    4: "高速风",
    5: "联动信号",
    6: "超低速风",
    7: "超高速风",
}

# ---- 出错标志 (REG_ERROR_FLAGS) 位定义 ----
ERROR_BITS = {
    0: "内置温湿度出错",
    1: "内探出错",
    2: "结露保护标志",
}
