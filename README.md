<p align="center">
  <img src="assets/logo.png" alt="okonoff" width="300">
</p>

# U8 系列地冷控制器 · Home Assistant 集成（Modbus TCP）

基于《控制器通讯协议.xlsx》（型号 U8Swifi-HDYH1 / U8S-DP）编写的 Home Assistant 自定义集成。
通过一个 Modbus TCP 网关/串口服务器接入控制器，支持**一次配置 8 台设备**；同一网关下的多台控制器共用一条 TCP 连接，按 485 从站地址区分。

<p align="left">
  <a href="https://github.com/lighu36/u8s-controller-ha/actions/workflows/hassfest.yml"><img src="https://github.com/lighu36/u8s-controller-ha/actions/workflows/hassfest.yml/badge.svg" alt="hassfest"></a>
  <a href="https://github.com/lighu36/u8s-controller-ha/actions/workflows/hacs.yml"><img src="https://github.com/lighu36/u8s-controller-ha/actions/workflows/hacs.yml/badge.svg" alt="HACS"></a>
  <a href="https://github.com/lighu36/u8s-controller-ha/actions/workflows/tests.yml"><img src="https://github.com/lighu36/u8s-controller-ha/actions/workflows/tests.yml/badge.svg" alt="Tests"></a>
  <img src="https://img.shields.io/github/v/release/lighu36/u8s-controller-ha" alt="Release">
  <img src="https://img.shields.io/github/license/lighu36/u8s-controller-ha" alt="License">
</p>

---

## 目录

- [1. 功能概览](#1-功能概览)
- [2. 安装](#2-安装)
- [3. 设备配置](#3-设备配置)
- [3.1 网关 / 串口服务器配置](#31-网关--串口服务器配置)
- [4. 关键配置：寄存器地址映射](#4-关键配置寄存器地址映射-register_offset)
- [5. 寄存器对照表](#5-寄存器对照表完整)
- [6. 通讯细节](#6-通讯细节)
- [7. 故障排查](#7-故障排查)
- [8. 已知限制](#8-已知限制)
- [9. 兼容性](#9-兼容性)
- [10. 开发与测试](#10-开发与测试)
- [11. 许可证](#11-许可证)

---

## 1. 功能概览

| 平台 | 实体 | 对应寄存器 |
| --- | --- | --- |
| `climate` | 开关机、冷暖模式（制热/制冷/送风）、**6 种工作模式（preset）**、风速（6 档）、温度设定、当前温湿度 | 1, 2, 3, 4, 20, 21 |
| `sensor` | 内探温度、内置湿度、外探温度、露点温度 | 20, 21, 22, 23 |
| `binary_sensor` | 8 路继电器输出状态、3 个故障标志位 | 19, 24 |
| `number` | 控温带宽、二级制热带宽、外置传感器温度、露点提前量、湿度保护、风盘带宽、大温差、背光亮度 | 6, 7, 12, 13, 15, 16, 18, 11(低字节) |
| `select` | 防结露保护模式、低温保护、待机背光状态 | 14, 17, 11(高字节) |
| `switch` | 风机受控、掉电记忆、键盘锁 | 5, 8, 10 |

每台控制器会生成 **1 个设备**，其下挂载上述 6 类共 **30 个实体**（climate 1 + sensor 4 + binary_sensor 11 + number 8 + select 3 + switch 3）。

### 关于「工作模式」的表达

控制器共有 6 种工作模式，其中 `地暖`、`制热+地暖`、`制冷+地冷` 属于设备专有模式，
Home Assistant 的 `HVACMode` 没有对应取值。因此这 6 种模式全部收进 **`climate` 实体的 preset**：

| 层级 | 取值 | 说明 |
| --- | --- | --- |
| `hvac_mode` | 关 / 制热 / 制冷 / 送风 | 只表达大类 |
| `preset_mode` | 制热 / 制冷 / 通风 / 地暖 / 制热+地暖 / 制冷+地冷 | 完整 6 种工作模式 |

- 选择 `preset` 会同时写入工作模式寄存器并开机；
- 切换 `hvac_mode` 会写入对应的基础模式（制热 / 制冷 / 通风）；
- 一个 climate 实体即可完成全部模式操作，不再需要单独的 `select.工作模式`。

---

## 2. 安装

### 方式 A：通过 HACS 自定义仓库（推荐）

本仓库已符合 [HACS](https://hacs.xyz/) 自定义仓库规范（含 `hacs.json`、`info.md`、`branding/` 图标）：

1. 在 Home Assistant 中打开 **HACS → 集成 → 右上角 ⋮ → 自定义仓库**。
2. 仓库地址填写 `https://github.com/lighu36/u8s-controller-ha`，类别选择 **集成（Integration）**，添加。
3. 在 HACS 集成列表搜索 `U8 Controller`，点击下载。
4. 重启 Home Assistant，然后按第 3 节添加设备。

### 方式 B：手动复制

1. 将本仓库的 `custom_components/u8s_controller/` 目录完整复制到 Home Assistant 配置目录下的 `custom_components/` 中：

   ```
   <config>/custom_components/u8s_controller/
   ```

   最终目录结构应包含：

   ```
   u8s_controller/
   ├── __init__.py
   ├── manifest.json
   ├── const.py
   ├── coordinator.py
   ├── config_flow.py
   ├── climate.py
   ├── sensor.py
   ├── binary_sensor.py
   ├── number.py
   ├── select.py
   ├── switch.py
   ├── strings.json
   ├── translations/
   │   ├── en.json
   │   └── zh-Hans.json
   └── branding/
       ├── icon.png       # 集成图标 (256×256)
       └── icon@2x.png    # 高清图标 (512×512)
   ```

2. 重启 Home Assistant。
3. 通过「设置 → 设备与服务 → 添加集成」搜索 `U8` 添加设备（UI 方式），或在 `configuration.yaml` 中配置（YAML 方式，见下）。
4. 依赖 `pymodbus` 会在首次加载时自动安装，兼容 3.6 ~ 3.16 全系列（见[兼容性](#9-兼容性)）。

---

## 3. 设备配置

### YAML 方式（推荐批量）

同一台 Modbus TCP 网关（串口服务器）下挂多台 485 控制器时，**host 相同、485 地址（slave）不同**：

```yaml
u8s_controller:
  devices:
    - name: 1号控制器-客厅
      host: 192.168.1.100
      port: 502
      slave: 1

    - name: 2号控制器-主卧
      host: 192.168.1.100
      port: 502
      slave: 2

    - name: 3号控制器-次卧
      host: 192.168.1.100
      port: 502
      slave: 3

    - name: 4号控制器-书房
      host: 192.168.1.100
      port: 502
      slave: 4

    - name: 5号控制器-餐厅
      host: 192.168.1.100
      port: 502
      slave: 5

    - name: 6号控制器-厨房
      host: 192.168.1.100
      port: 502
      slave: 6

    - name: 7号控制器-阳台
      host: 192.168.1.100
      port: 502
      slave: 7

    - name: 8号控制器-客房
      host: 192.168.1.100
      port: 502
      slave: 8
```

保存后重启 Home Assistant。每台控制器会生成一个独立设备，包含上表所列全部实体。

> **同一 `host:port` 下的所有设备共用一条 TCP 连接**，通过 `slave` 区分，不会占用多条网关连接。
> 前提是每台控制器的 485 地址（从站地址）已在设备上设置成不同值。

如果每台控制器各有独立网关（独立 IP），则把 `host` 改成各自 IP、`slave` 保持 1 即可。

### UI 方式

若不想改 YAML，可在「设置 → 设备与服务 → 添加集成」中搜索 `U8`，逐台填写 IP、端口、485 地址添加，重复 8 次即可。

> 添加时集成会先探测设备连通性；若提示无法连接，请先确认网关可达与从站地址正确。

添加完成后，在设备页面右上角菜单里可以选 **重新配置**，直接修改 IP、端口、485 地址、轮询间隔，
不需要删除设备重加（已配置的实体 ID 与自动化引用都会保留）。

### 配置参数说明

| 参数 | 必填 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `name` | 否 | `U8 控制器` | 设备显示名称 |
| `host` | 是 | — | 网关 IP 地址（同一网关下各设备相同） |
| `port` | 否 | `502` | Modbus TCP 端口 |
| `slave` | 否 | `1` | 从站地址 1-247 |
| `scan_interval` | 否 | `30` | 轮询间隔秒数，范围 5-3600 |
| `register_offset` | 否 | `-1` | 寄存器地址映射（见下方说明） |

---

### 3.1 网关 / 串口服务器配置

控制器是 **RS485 / Modbus RTU（9600, 8N1）**，HA 需要 Modbus TCP 入口，中间要有一台 485 转以太网的网关。常见方案：

| 方案 | 说明 |
| --- | --- |
| 塔石 TAS-LAN-460 | 1 路 RS485 转以太网，性价比高，支持 Modbus RTU→TCP |
| USR-TCP232-410S / DR302 | 有人物联网，同类产品 |
| 控制器自带 WiFi 网关 | 型号带 WiFi 的版本可直接出 Modbus TCP |
| 工业串口服务器 | 研华、摩莎等，稳定但贵 |

#### 以塔石 TAS-LAN-460 为例

**接线**

```
U8 控制器 1 ──┐
U8 控制器 2 ──┤
   ...        ├── 485 A/B 总线 ──→ LAN-460 的 485 A/B
U8 控制器 8 ──┘

LAN-460 网口 ──→ 路由器 / 交换机
LAN-460 电源 ──→ 12V
```

8 台控制器并联在同一条 485 总线上，各自在面板上把 485 地址设为 1~8，不可重复。

**网关参数**

| 项目 | 设置值 | 备注 |
| --- | --- | --- |
| 网络 | 静态 IP，与 HA 同网段 | 出厂默认 `192.168.1.254` |
| 串口参数 | `9600` / `8` / 无校验 / `1` | 出厂默认即为此值 |
| 工作模式 | **Modbus RTU → Modbus TCP** | 不能选「透明传输」 |
| 工作角色 | **TCP Server** | HA 主动连接网关 |
| 端口 | `502` | 标准 Modbus TCP 端口 |

保存后网关会重启。

> ⚠️ 工作模式必须选 **Modbus 网关（RTU→TCP）**。若选成透明传输，网关不会把 Modbus TCP 报文转成 RTU 帧，HA 读不到任何数据。

**HA 侧**

按 [3. 设备配置](#3-设备配置) 添加 8 次，`host` 和 `port` 全部相同，只有 `slave` 依次为 1~8。

#### 接线排错

| 现象 | 排查方向 |
| --- | --- |
| 完全读不到数据 | 485 A/B 是否接反（对调试一次，不会烧设备） |
| 部分设备无响应 | 该台 485 地址是否与配置一致、是否与其他设备重复 |
| 通讯时好时坏 | 总线过长缺 120Ω 终端电阻；线材不是双绞线 |
| 网关能 ping 通但读不到 | 工作模式是否误选透明传输；串口参数是否被改过 |

---

## 4. 关键配置：寄存器地址映射 `register_offset`

协议文档的寄存器号从 **1** 开始编号（1 = 开关机，2 = 工作模式 …… 24 = 出错标志）。

- 大多数国产设备：**文档寄存器 1 对应 Modbus 协议地址 0**，此时用默认值 `-1`（地址 = 寄存器号 - 1）。
- 少数设备按 1:1 映射（文档寄存器 1 对应协议地址 1），此时设为 `0`。

如果添加设备后能连上但数值明显不对（例如温度、模式读数错乱），优先尝试切换该值。

---

## 5. 寄存器对照表（完整）

### 可读写（RW）

| 寄存器号 | 描述 | 范围 / 取值 | 缩放 | 本集成实体 |
| --- | --- | --- | --- | --- |
| 1 | 开关机 | 0=关机 1=开机 | 1 | climate 开关 |
| 2 | 工作模式 | 1制热 2制冷 3通风 4地暖 5制热+地暖 6制冷+地冷 | 1 | climate preset |
| 3 | 风速设定 | 0自动 1超低速 2低速 3中速 4高速 5超高速 | 1 | climate 风速 |
| 4 | 温度设定 | 5~35 | 1 | climate 目标温度 |
| 5 | 风机受控 | 0不受控 1受控 | 1 | switch |
| 6 | 控温带宽 | 1~6 | ×0.5℃ | number |
| 7 | 二级制热温控带宽 | 0禁用 1~6 | 1 | number |
| 8 | 掉电记忆 | 0不记忆 1记忆 | 1 | switch |
| 10 | 键盘锁 | 0不锁 1锁定 | 1 | switch |
| 11 | 背光 | 高字节待机状态 0全灭/1默认/2光线感应；低字节亮度 0~100 | 1 | select + number |
| 12 | 外置传感器设置 | 10~25℃ | 1 | number |
| 13 | 露点保护提前量 | 5~50 | ×0.1℃ | number |
| 14 | 防结露保护模式 | 0露点 1湿度 2露点+湿度 | 1 | select |
| 15 | 湿度控制保护设定 | 50~90% | 1 | number |
| 16 | 风盘带宽 | 20~60 | ×0.1℃ | number |
| 17 | 低温保护 | 0禁用 3~10℃ | 1 | select 低温保护 |
| 18 | 大温差同时启动 | 30~60 | ×0.1℃ | number |

### 只读（RO）

| 寄存器号 | 描述 | 缩放 | 本集成实体 |
| --- | --- | --- | --- |
| 19 | 继电器输出状态 | 位域 | 8 个 binary_sensor |
| 19-bit0/1 | 辐射阀 / 风盘阀输出 | — | 对应开关量 |
| 19-bit2/3/4 | 低速风 / 中速风 / 高速风 | — | 对应开关量 |
| 19-bit5 | 联动信号 | — | 对应开关量 |
| 19-bit6/7 | 超低速风 / 超高速风 | — | 对应开关量 |
| 20 | 内探测量温度 | ×0.1℃ | sensor + climate 当前温度 |
| 21 | 内置测量湿度 | ×0.1% | sensor + climate 当前湿度 |
| 22 | 外探测量温度 | ×0.1℃ | sensor |
| 23 | 露点温度 | ×0.1℃ | sensor |
| 24 | 出错标志 ER | 位域 | 3 个 binary_sensor |
| 24-bit0 | 内置温湿度出错 | — | 故障开关量 |
| 24-bit1 | 内探出错 | — | 故障开关量 |
| 24-bit2 | 结露保护标志 | — | 故障开关量 |

> 寄存器 9 为 NC（未使用），已跳过。

---

## 6. 通讯细节

- 协议：Modbus TCP，功能码 `03`（读保持寄存器）、`06`（写单个寄存器）。
- 一次读取寄存器 1~24（共 24 个），减少轮询次数。
- 寄存器 11（背光）高/低字节分别由 `select` 和 `number` 控制，写入时自动保留另一字节。
- 带缩放的寄存器在写入时自动做反向换算（显示值 ÷ 缩放系数 → 原始整数值）。
- 同一 `host:port` 下的多台控制器**共用一条 TCP 连接**，按 `slave` 区分；所有读写串行化，避免并发冲突。
- 所有网络读写均在 executor 中执行，不阻塞 HA 事件循环。
- 一次操作涉及多个寄存器时（如开机 + 切模式），先顺序写入、结束后**只刷新一次**，
  避免短时间内触发多次轮询打爆网关。
- 写入失败会以 `HomeAssistantError` 上报，在界面上给出可读提示而非裸堆栈。

---

## 7. 故障排查

| 现象 | 排查方向 |
| --- | --- |
| 无法连接 | 确认网关 IP/端口、从站地址正确，控制器已上电，TCP 502 端口可达 |
| 能连接但读数错乱 | 切换 `register_offset` 为 `0` 再试 |
| 写入无效 | 部分设备需功能码 16 批量写入，当前仅支持 06 单寄存器写入 |
| 多台设备读数相同 / 错乱 | 检查各控制器 485 地址是否重复，`slave` 必须唯一 |
| 只有部分设备在线 | 确认网关已开启多从站转发，且 485 地址设置正确 |
| 日志出现 pymodbus 相关 TypeError | 升级到 v1.1.0 及以上版本 |

---

## 8. 已知限制

- **485 地址必须唯一**：同一条 485 总线上的多台控制器需要设置不同的从站地址（`slave`），
  地址冲突会导致读数错乱或通信失败。
- **同一网关共用一条连接**：`host` + `port` 相同的设备只建立一条 TCP 连接，
  适合并发连接数受限的串口服务器；不同网关则各自建立连接。
- **只实现了功能码 03 / 06**（读保持寄存器、写单寄存器）。若个别参数在特定
  固件上需要功能码 16 批量写入，当前版本无法覆盖。
- **寄存器映射依赖 `register_offset`**。不同固件的 1-based / 0-based 编址不一致，
  读数异常时请优先切换该配置。
- **不做设备发现**：Modbus TCP 无标准发现协议，需手动填写 IP 与从站地址。
- **无本地推送**：纯轮询模式，状态更新延迟取决于 `scan_interval`。

---

## 9. 兼容性

**Home Assistant 最低版本：2024.4.0**（使用了 `ConfigFlowResult`、`async_step_reconfigure` 等新接口）。

集成内置 pymodbus 参数兼容层，运行时自动探测当前版本的从站参数名
（`device_id` / `slave` / `unit`），因此以下版本均可直接使用：

| pymodbus 版本 | 关键变化 | 状态 |
| --- | --- | --- |
| 3.6.x ~ 3.7.x | `count` 可位置传参，从站参数为 `slave` | ✅ 已测试 |
| 3.8.x ~ 3.15.x | `count` 变为 keyword-only | ✅ 已测试 |
| 3.16.x 及以上 | `slave` 更名为 `device_id` | ✅ 已测试 |

CI 会针对 3.6.9 / 3.8.6 / 3.16.2 三个版本分别执行测试。

---

## 10. 开发与测试

仓库自带轻量测试，**不依赖完整 Home Assistant 运行时**（测试内注入最小桩）：

```bash
pip install pytest pymodbus
pytest -q tests
```

测试覆盖：

- 寄存器常量范围与枚举映射的双向一致性
- pymodbus 参数兼容层（三种签名的假客户端 + 真实签名探测）
- 写入时的 16 位掩码、异常响应与空响应处理

仓库另有三个 CI 工作流：

| 工作流 | 作用 |
| --- | --- |
| `hassfest.yml` | HA 官方校验：manifest 字段、翻译一致性、config flow 匹配 |
| `hacs.yml` | HACS 官方校验：仓库结构、`hacs.json`、branding |
| `tests.yml` | 多版本 pymodbus 矩阵测试 |

---

## 11. 许可证

本项目采用 [MIT License](LICENSE)。

---

*本集成依据用户提供的通讯协议编写，寄存器映射以协议文档为准。*
