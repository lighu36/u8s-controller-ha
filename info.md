# U8 系列地冷控制器（Modbus TCP）

通过 Modbus TCP 网关接入 U8Swifi-HDYH1 / U8S-DP 地冷控制器的 Home Assistant 集成。

## 功能

- **climate**：开关机、制热/制冷/送风、6 档风速、温度设定、当前温湿度
- **select.工作模式**：完整 6 种模式（含地暖 / 制热+地暖 / 制冷+地冷），climate 只暴露标准 HVAC 模式
- **sensor**：内探/外探温度、内置湿度、露点温度
- **binary_sensor**：8 路继电器输出状态、3 个故障标志位
- **number / select / switch**：6 种工作模式、控温带宽、露点保护、防结露模式、低温保护、背光、键盘锁等全部可配置参数
- 支持一次配置多台设备；同一网关下共用一条 TCP 连接，按 485 从站地址区分

## 安装

1. 在 HACS → 集成 → 右上角菜单 → 自定义仓库，添加本仓库地址，类别选择「集成（Integration）」。
2. 在 HACS 中搜索 `U8 Controller` 并下载。
3. 重启 Home Assistant。
4. 在「设置 → 设备与服务 → 添加集成」搜索 `U8`，逐台填写 IP / 端口 / 485 地址添加；或在 `configuration.yaml` 中按 README 的示例批量配置（同一网关 IP + 不同 slave）。

## 配置要点

- 协议文档寄存器号从 1 开始，默认 `register_offset: -1`（寄存器 1 → 地址 0）。若读数错乱，改为 `0`。
- 温度/湿度为 ×10 缩放，集成内已自动换算。
- 依赖 `pymodbus>=3.6.0`，首次加载自动安装。

详细寄存器对照表与示例见仓库 README。
