# U8S 地冷温控器 · Home Assistant 集成（精简版）

基于《控制器通讯协议.xlsx》（型号 U8Swifi-HDYH1 / U8S-DP），通过 **Modbus TCP** 接入，一次配置最多 8 台设备（从站地址可任意配置）。

适配最新版 Home Assistant（2024.x / 2025.x / 2026.x），基于 `pymodbus` 3.x，全 UI 配置。

## 与 `u8s_controller` 的区别

本仓库同时提供两个集成，**请只启用其中一个**（都连同一批设备时会产生重复实体）：

| 集成 | 平台 | 适用场景 |
| --- | --- | --- |
| `u8s_controller` | climate / sensor / binary_sensor / number / select / switch | 需要调节全部高级参数（控温带宽、露点保护、键盘锁等） |
| `u8s_climate`（本目录） | climate / sensor / binary_sensor | 只要日常温控 + 温湿度/故障监测，配置最简单 |

## 功能

- **climate**：开关机、制热 / 制冷 / 通风、预设（标准 / 地暖 / 制热+地暖 / 制冷+地冷）、6 档风速、5–35℃ 目标温度
- **sensor**：室内温度、室内湿度、外探温度、露点温度
- **binary_sensor**：故障报警（内置温湿度出错 / 内探出错 / 结露保护）
- climate 属性中附带 8 路继电器输出状态与故障明细

## 安装

1. 把 `custom_components/u8s_climate/` 复制到 HA 配置目录的 `custom_components/` 下
2. 重启 Home Assistant
3. 设置 → 设备与服务 → 添加集成 → 搜索 **U8S** → 填写：
   - 网关 IP / 主机
   - Modbus TCP 端口（默认 502）
   - 从站地址：`1,2,3,4,5,6,7,8`
   - 轮询间隔（默认 15 秒）

## 接入前提

协议为 RS485 / Modbus RTU（9600, 8N1），HA 侧需要一个 **Modbus TCP 入口**：设备自带 WiFi 网关，或 485 转 WiFi/以太网模块（8 台挂在同一 485 总线，地址分别 1–8）。

## 寄存器说明

温度类寄存器为实测值 ×10（如 31.5℃ 存 315），集成已自动除以 10。地址 = 文档「寄存器号」− 1。
