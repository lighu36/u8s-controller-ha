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
DEFAULT_SCAN_INTERVAL = 30
# 协议文档中的"寄存器号"从 1 开始；多数 Modbus 设备寄存器 1 对应协议地址 0。
# register_offset = -1 表示 地址 = 寄存器号 - 1；若设备按 1:1 映射则设为 0。
DEFAULT_REGISTER_OFFSET = -1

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
MODE_HEAT_FLOOR = 5           # 制热+地暖
MODE_COOL_FLOOR = 6           # 制冷+地冷

MODE_TO_VALUE = {
    "制热": MODE_HEAT,
    "制冷": MODE_COOL,
    "通风": MODE_FAN,
    "地暖": MODE_FLOOR_HEAT,
    "制热+地暖": MODE_HEAT_FLOOR,
    "制冷+地冷": MODE_COOL_FLOOR,
}
VALUE_TO_MODE = {v: k for k, v in MODE_TO_VALUE.items()}

# 工作模式 -> HA HVACMode（用于 climate 的 hvac_mode 表达）
MODE_TO_HVAC = {
    MODE_HEAT: "heat",
    MODE_COOL: "cool",
    MODE_FAN: "fan_only",
    MODE_FLOOR_HEAT: "heat",
    MODE_HEAT_FLOOR: "heat",
    MODE_COOL_FLOOR: "cool",
}
HVAC_TO_MODE = {
    "heat": MODE_HEAT,
    "cool": MODE_COOL,
    "fan_only": MODE_FAN,
}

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
