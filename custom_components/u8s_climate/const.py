"""Constants for the U8S 地冷温控器 integration."""

DOMAIN = "u8s_climate"

DEFAULT_PORT = 502
DEFAULT_SCAN_INTERVAL = 15
DEFAULT_SLAVE_IDS = [1, 2, 3, 4, 5, 6, 7, 8]

# ---- 保持寄存器地址（协议文档“寄存器号” - 1） ----
REG_POWER = 0          # 1  开关机 0关/1开
REG_MODE = 1           # 2  工作模式
REG_FAN = 2            # 3  风速设定
REG_TEMP = 3           # 4  温度设定 5~35
REG_FAN_CTRL = 4       # 5  风机受控
REG_BAND = 5           # 6  控温带宽
REG_BAND2 = 6          # 7  二级制热温控带宽
REG_POWER_MEM = 7      # 8  掉电记忆
REG_KEYLOCK = 9        # 10 键盘锁
REG_BACKLIGHT = 10     # 11 背光状态
REG_EXT_SENSOR = 11    # 12 外置传感器默认温度
REG_DEW_OFFSET = 12    # 13 露点保护提前量
REG_ANTI_COND = 13     # 14 防结露保护模式
REG_HUM_PROT = 14      # 15 湿度控制保护设定
REG_DEW_DIFF = 15      # 16 地冷+风盘露点温差停风盘带宽
REG_LOW_PROT = 16      # 17 低温保护
REG_BIG_DIFF = 17      # 18 地冷+风盘大温差同时启动
REG_RELAY = 18         # 19 继电器输出状态（只读，bit 位）
REG_IN_TEMP = 19       # 20 内探温度 x10
REG_IN_HUM = 20        # 21 内置湿度 x10
REG_OUT_TEMP = 21      # 22 外探温度 x10
REG_DEW_TEMP = 22      # 23 露点温度 x10
REG_ERROR = 23         # 24 出错标志（只读，bit 位）

# ---- 工作模式寄存器值 ----
MODE_HEAT = 1
MODE_COOL = 2
MODE_FAN = 3
MODE_FLOOR_HEAT = 4
MODE_HEAT_FLOOR = 5
MODE_COOL_FLOOR = 6

MODE_TO_NAME = {
    MODE_HEAT: "制热",
    MODE_COOL: "制冷",
    MODE_FAN: "通风",
    MODE_FLOOR_HEAT: "地暖",
    MODE_HEAT_FLOOR: "制热+地暖",
    MODE_COOL_FLOOR: "制冷+地冷",
}

# ---- 风速 ----
FAN_TO_REG = {
    "auto": 0,
    "super_low": 1,
    "low": 2,
    "medium": 3,
    "high": 4,
    "super_high": 5,
}
REG_TO_FAN = {v: k for k, v in FAN_TO_REG.items()}
FAN_NAMES = {
    "auto": "自动",
    "super_low": "超低速",
    "low": "低速",
    "medium": "中速",
    "high": "高速",
    "super_high": "超高速",
}

# ---- 预设（地暖 / 地冷）----
PRESET_NONE = "none"
PRESET_FLOOR_HEAT = "floor_heat"        # 纯地暖
PRESET_HEAT_FLOOR = "heat_floor"        # 制热+地暖
PRESET_COOL_FLOOR = "cool_floor"        # 制冷+地冷
PRESETS = [PRESET_NONE, PRESET_FLOOR_HEAT, PRESET_HEAT_FLOOR, PRESET_COOL_FLOOR]
PRESET_NAMES = {
    PRESET_NONE: "标准",
    PRESET_FLOOR_HEAT: "地暖",
    PRESET_HEAT_FLOOR: "制热+地暖",
    PRESET_COOL_FLOOR: "制冷+地冷",
}

# ---- 继电器输出位定义 ----
RELAY_BITS = [
    (0, "radiant_valve", "辐射阀"),
    (1, "fan_valve", "风盘阀"),
    (2, "fan_low", "低速风"),
    (3, "fan_medium", "中速风"),
    (4, "fan_high", "高速风"),
    (5, "link_signal", "联动信号"),
    (6, "fan_super_low", "超低速风"),
    (7, "fan_super_high", "超高速风"),
]

# ---- 故障位定义 ----
ERROR_BITS = [
    (0, "内置温湿度出错"),
    (1, "内探出错"),
    (2, "结露保护"),
]
