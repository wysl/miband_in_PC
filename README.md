# MiBand PC（`miband_in_PC`）

[![License: MITNC-1.0](https://img.shields.io/badge/license-MITNC--1.0-blue.svg)](LICENSE)

> 在 Windows（及 **小米电视 / Android TV**）上通过 **蓝牙经典 SPP（RFCOMM）**、**BLE V2** 或 **标准 BLE 心率广播（`0x180D / 0x2A37`，不断开手机）** 连接小米手环 9 / 10 / 11 的轻量本地伴侣应用。  
> 实时心率步数监控 · 30 天云端与本地健康趋势 · Tauri 2 桌面版 & 小米电视 TV APK · 零外部前端依赖。

<p align="center">
  <img src="docs/screenshots/home.webp" width="235" alt="首页（实时心率动图）" />
  &nbsp;&nbsp;
  <img src="docs/screenshots/trends.png" width="235" alt="健康趋势" />
  &nbsp;&nbsp;
  <img src="docs/screenshots/device.png" width="235" alt="设备与云端同步" />
</p>

<p align="center">
  <img src="docs/screenshots/overlay.webp" width="280" alt="5% 透明底桌面心率浮窗（实时动图）" />
</p>

<p align="center"><sub>上方依次为首页（实时心率动图）、健康趋势、设备与云端同步；下方为 5% 透明底桌面悬浮心率挂件实时动图（支持心率区间变色、置顶、鼠标穿透防误触与月白/黑底切换；设备序列号与 UID 已脱敏处理）。</sub></p>

---

## 核心特性

- **蓝牙直连与 BLE 心率广播（不断开手机）**：支持 WinRT RFCOMM 经典蓝牙 SPP V2、BLE V2（`fe95`）自动鉴权，以及标准 **BLE 心率广播（`0x180D / 0x2A37`）**——在手环开启「心率广播」后，无需断开手机连接、无需 Auth Key 即可秒级接收实时心率。
- **小米电视 / Android TV 原生大屏版（`android-tv/`）**：基于 Kotlin + Jetpack Compose 的 16:9 电视遥控器大屏伴侣，支持扫码登录小米账号同步 30 天趋势/运动、BLE 心率广播 / SPP / BLE V2 直连，以及看剧/健身时右上角常驻的迷你全局悬浮心率挂件（`● BPM`）。
- **持续实时统计流、离线云端自动同步与游戏心率浮窗**：蓝牙连 PC 时优先走手环秒级实时流；手环连手机（PC 未连接）且已登录小米账号时，自动切入 **「云端」模式每 3 分钟轻量刷新** 今日心率/血氧/步数/热量与心率曲线；支持 **5% 透明底桌面心率浮窗**（置顶、鼠标穿透防误触、月白/黑底切换、心率区间变色）。
- **首页 + 趋势页全维度健康看板**：
  - **首页**：中宋衬线问候语（点击可切换 **暖金** / **三圈青→蓝→紫→红光谱色环** 双主题与动态光晕）、实时心率曲线、**血氧 SpO2（均值+当前值）与睡眠并排双卡**。
  - **趋势页**：本周 vs 上周小结、**步数 / 日消耗卡路里 / 静息心率与日区间 / 血氧 / 中高强度与心率区间**（均支持 `7天 / 30天` 切换，30 天模式精简仅标极值）、**近 7 天睡眠堆叠柱状图**、**近 24 小时步数与心率分布**、**近 60 天体重变化**，以及 **CSV（Excel 兼容）/ JSON 一键导出**。
- **实用设备工具**：查找手环（震动提醒）、连接后自动对时、可选断线自动重连（仅直接重连，绝不误删配对）、高心率与低电量系统提醒、内置 **蓝牙扫描与图形化设备配置**。
- **轻量无边框桌面体验 & AI Agent MCP**：**Tauri 2 无边框原生窗口**（保留 Win11 圆角阴影、35% 磨砂纯图标底栏、系统托盘常驻、开机自启与 **Windows 单实例防多开唤起**）；仓库内置零依赖 **MCP Server**（`mcp/miband_mcp.py`），可供 AI Agent 直接读取健康数据与控制手环。

---

## 设备兼容性

| 设备型号 | 上层协议 | 底层通道 | 直连支持 | 说明 |
|---|---|---|---|---|
| **小米手环 11** | Xiaomi Protobuf | 经典蓝牙 **SPP V2** | ✅ 已实测 | 主力验证机型 |
| **小米手环 10 / 10 Pro** | Xiaomi Protobuf | 经典蓝牙 **SPP V2** | ✅ 理论直接兼容 | 与手环 11 复用同一套 SPP 协议 |
| **小米手环 9 / 9 Pro** | Xiaomi Protobuf | 经典蓝牙 **SPP V2** | ✅ 高度兼容 | 默认 `variant="auto"` 自动兼容 `device_id` 鉴权 |
| **小米手环 9 Active** | Xiaomi Protobuf | **BLE V2**（`fe95` / `005e, 005f`） | ✅ 已接入（BLE V2） | 在「设备 → 偏好设置 → 连接通道」选 `BLE V2` 或 `自动选择` |
| **小米手环 8 / 8 Pro** | Xiaomi Protobuf | BLE V1 | ❌ 暂不支持 | 需补 BLE V1 分包层 |
| **小米手环 7 及更早** | 华米（Zepp）协议 | 旧 GATT | ❌ 不支持 | 协议体系完全不同 |

> **说明**：同属 Xiaomi Vela + SPP V2 的手表（如 Xiaomi Watch S3/S4、Redmi Watch 4/5）理论上同样可通；**小米云端历史同步不挑设备代际**，只要绑定在 Mi Fitness 账号下即可拉取近 30 天趋势数据。

---

## 快速开始

### 方式一：直接使用 Windows 桌面版（推荐）

1. **下载并运行**：从 Release 下载安装包（`MiBand-PC_*_x64-setup.exe`）或解压绿色版（`MiBand-PC_*_x64-portable.zip`），运行 `miband-pc.exe`。
2. **扫码登录小米账号（自动获取密钥 + 解锁云端趋势）**：
   - 切到 **「设备」** 页，找到 **「小米账号与云端同步」** 卡片，点击 **「扫码登录小米账号」**；
   - 用手机（微信 / 小米运动健康 / 浏览器）扫描界面上弹出的二维码并确认登录；
   - 登录成功后，程序会**自动读取并保存手环的 Auth Key、MAC 地址与 Phone ID**，并自动拉取近 30 天云端历史与睡眠数据（无需手动找密钥；如果你不打算登录小米账号，也可以在下方「设备配置与蓝牙扫描」中手动扫描 MAC 并填入 Auth Key）。
3. **将手环从手机 APP 切换到 PC 连接**：
   - ① **关闭手机蓝牙**（防止手环被手机抢连）；
   - ② 在手环上进入 **设置 → 连接新手机**（> **放心操作：选择「连接新手机」不会清除或丢失手环内已有的运动与健康数据**，它只是让手环进入可配对状态）；
   - ③ 回到 PC 端，点击首页右上角状态胶囊 → **「新连接 / 重新匹配」**（若使用 **小米手环 9 Active**，请先在「设备 → 偏好设置 → 连接通道」选择 `BLE V2`）；
   - ④ 在**手环屏幕**上点击“允许”确认配对，几秒内即可完成连接并自动开启实时心率/步数推送。

> - 配对完成后，日常断开重连只需点击状态胶囊 → **「开始连接」**（不会删除配对）；
> - 关闭桌面版窗口会最小化到系统托盘，右键托盘图标可快速「显示主窗口」「显示/隐藏心率浮窗」或「退出程序」。

### 方式二：Python 源码运行

环境要求：**Windows 10 / 11**（需 WinRT 蓝牙 API）、**Python 3.10+**、蓝牙适配器。

```bash
pip install -r requirements.txt
python app.py                 # 启动 http://127.0.0.1:8765/ 并打开 Edge 应用窗口
# 或双击 start-ui.bat
```

常用启动参数：

```bash
python app.py --no-browser    # 仅启动本地服务，自行用浏览器访问
python app.py --port 8800     # 指定端口
```

### 方式三：CLI 命令行速查

```bash
python spp_band.py info            # 读取设备信息与电量
python spp_band.py time            # 同步 PC 时间与时区
python spp_band.py hr 30           # 采集实时心率/步数（30 秒）
python spp_band.py sync 7          # 拉取近 7 天手环活动文件
python spp_band.py info --repair   # 删除旧配对 → 重新配对 → 连接
python classic_pair.py --unpair    # 仅解除 Windows 经典蓝牙配对
```

---

## 配置与密钥说明

> 本仓库**不包含**任何真实设备 MAC、序列号、Auth Key、账号 Token 或健康数据。

### 1. 手环 MAC 与 Auth Key

推荐直接在界面 **「设备 → 设备配置与蓝牙扫描」** 中填写保存；也可手动放置于数据目录（源码运行为项目目录，桌面版为 `%LOCALAPPDATA%\MiBandPC\`）：

- `config.json`（环境变量 `MIBAND_ADDR` 优先级更高）：
  ```json
  { "address": "AA:BB:CC:DD:EE:FF" }
  ```
- `state/band_key.json`（Auth Key 为 32 位十六进制字符串，需自行从已绑定的 Mi Fitness 账号/导出数据获取）：
  ```json
  [
    {
      "name": "Xiaomi Smart Band",
      "model": "miwear.watch.xxxx",
      "mac": "AA:BB:CC:DD:EE:FF",
      "key": "0123456789abcdef0123456789abcdef",
      "phone_id": "YOUR-PHONE-ID"
    }
  ]
  ```

### 2. 可选：小米云端 30 天历史数据同步

由于手环同步给手机后常会清理旧睡眠和分时明细，应用支持从同账号小米云端自动补充近 30 天步数、卡路里、血氧、静息心率、心率区间、体重、近 7 晚睡眠及近 24 小时分时数据：

- 需在数据目录放置你的 `token.json`（以及可选的 `state/owner_token.json` 指定所属 `user_id`），并配合本地 `mi-fitness` 包使用；
- 未配置云端登录态时会自动跳过，不影响手环蓝牙直连与本地活动文件同步。

---

## 连接机制与常见问题

右上角状态胶囊提供两个语义清晰的操作入口：

- **「开始连接」**：仅对已配对设备发起 SPP 直接重连，**绝不删除或修改配对记录**。
- **「新连接 / 重新匹配」**：先删除 Windows 旧配对（如有）→ 重新经典配对（手环屏幕点“允许”）→ 建立连接。

**常见排查**：
- **Windows 蓝牙设置里只显示「已配对」、没有「连接」按钮？**  
  这是正常现象。Windows 仅对音频/键鼠类设备显示连接按钮，SPP 串口连接由本程序主动建立。
- **手环离开一段距离回来后，点「开始连接」超时？**  
  1. 先确认**手机蓝牙已关闭**（手环离开 PC 后通常会优先自动回连手机，连上手机后将不再响应 PC）；
  2. 若手机蓝牙已关仍超时，说明手环为省电已休眠经典蓝牙监听，请在手环端唤醒/进入配对模式后重试「开始连接」，或使用「新连接 / 重新匹配」。

---

## 小米电视 / Android TV 版（`android-tv/`）

仓库内包含独立的原生 Kotlin Android TV 客户端（已于 **小米电视 S85 Mini LED / Android 11** 实机验证）：

- **16:9 电视遥控器大屏界面**：左侧导航栏（首页 / 趋势 / 运动 / 设备）与全页面 D-Pad 方向键焦点适配。
- **电视端扫码登录小米账号**：在「设备」页直接生成二维码，手机扫码后自动获取手环 Auth Key、MAC 与近 30 天云端健康/睡眠/运动数据。
- **BLE 心率广播直连（推荐，无需断开手机）**：在手环开启 **「心率广播」**，电视端保持通道为「自动」或「心率广播」并点击「蓝牙直连」，即可秒级订阅标准 `0x180D / 0x2A37` 实时心率（同时也支持 SPP V2 与 BLE V2）。
- **全局迷你悬浮心率挂件**：支持在 B 站、看剧、健身等其他电视应用上层常驻显示精简心率胶囊（`● 104 BPM`，带心率区间色点、四角位置与暗夜/月白主题切换）；返回本应用前台时自动隐藏不遮挡界面，按返回键自动切入后台保活。

### 安装到小米电视

1. 从 Release 下载 **`MiBand-TV_*_android-tv.apk`**，通过 U 盘安装或使用 ADB 推送：
   ```bash
   adb connect <电视IP>:5555
   adb install -r MiBand-TV_*_android-tv.apk
   # 如电视系统设置中找不到悬浮窗权限入口，可直接用 ADB 授权：
   adb shell appops set com.xiaomi.mibandtv SYSTEM_ALERT_WINDOW allow
   ```
2. 自行构建 TV APK（需 JDK 17 + Android SDK API 34 + Gradle 8.6）：
   ```bash
   cd android-tv
   gradle assembleDebug
   # 输出：android-tv/app/build/outputs/apk/debug/app-debug.apk
   ```

---

## AI Agent / MCP 接入

仓库内置零第三方依赖的 **Model Context Protocol (MCP)** 服务端（[mcp/miband_mcp.py](mcp/miband_mcp.py)），支持 Antigravity、Cursor、Claude Desktop、Gemini CLI、DSH 等任意 stdio MCP 客户端直接读取实时心率/血氧/睡眠/30 天趋势，并控制手环与桌面心率浮窗：

```json
{
  "mcpServers": {
    "miband-pc": {
      "command": "python",
      "args": ["<仓库路径>/mcp/miband_mcp.py"]
    }
  }
}
```

> 默认自动发现正在运行的 Tauri 桌面端本地端口（桌面端未运行时自动回退读取本地健康缓存）；完整工具列表与环境变量说明见 [mcp/README.md](mcp/README.md)。

---

## 项目结构

```text
miband_in_PC/
├── app.py                  # 本地 HTTP/SSE 服务、连接状态机、设置/导出/扫描 API
├── spp_band.py             # 经典蓝牙 SPP 客户端（V1 探测 → V2 会话 → 鉴权/控制）
├── band.py                 # Protobuf 编解码、HKDF/AES-CCM/AES-CTR 加密、BLE V2 协议核心
├── classic_pair.py         # WinRT 经典蓝牙配对 / 解配工具
├── health.py               # 手环活动文件拉取解析 + 小米云端 30 天历史/今日轻量同步
├── sidecar_entry.py        # PyInstaller 打包入口（预导入 WinRT 依赖）
├── mcp/                    # 零依赖 Agent MCP 服务端（stdio JSON-RPC 2.0）与接入文档
├── web/                    # 原生 HTML/CSS/JS 前端（零外部依赖）
├── src-tauri/              # Tauri 2 (Rust) 无边框桌面外壳：单实例锁、sidecar 托管、浮窗、系统托盘
├── android-tv/             # 小米电视 / Android TV 原生 Kotlin 应用（Compose 大屏 UI + BLE 心率广播/SPP/BLE V2 + 全局悬浮心率）
├── scripts/build_sidecar.py# PyInstaller 构建 miband-core.exe 脚本
└── start-ui.bat            # Windows 一键启动脚本
```

---

## 自行构建 Tauri 2 桌面安装包

**构建前置**：Windows 10/11 x64 · Rust stable MSVC（含 VS C++ Build Tools）· Node.js + pnpm · Python 3.10+。

```bash
pip install -r requirements.txt pyinstaller
python scripts/build_sidecar.py       # 生成 src-tauri/binaries/miband-core.exe
pnpm install
pnpm tauri build                      # 输出 NSIS 安装包与便携版 exe
```

> 若系统 `PATH` 中 Git 的 `link.exe` 排在 MSVC 前面，请在 **Developer Command Prompt for VS** 终端中执行 `pnpm tauri build`。

---

## 隐私、免责与开源许可

- 本地服务仅监听 `127.0.0.1`；密钥、Token、健康数据与日志全部保存在本机数据目录（已加入 `.gitignore`），不向任何第三方服务器上传数据。
- 本项目为非官方个人学习与研究工具，与小米无关联；使用本工具造成的设备异常或数据问题请自行承担。
- 协议实现参考并移植自以下开源项目，特此致谢：
  - [Gadgetbridge](https://codeberg.org/Freeyourgadget/Gadgetbridge)（AGPL-3.0）
  - [miband-hack](https://github.com/ptrinh/miband-hack)（AGPL-3.0-or-later）
- 本项目以 [MIT + NO CLAUDE License (MITNC-1.0)](https://github.com/the-shop/mitnc)（`LicenseRef-MITNC-1.0`）发布，完整许可与上游致谢说明详见 [LICENSE](LICENSE)。

[![](https://img.shields.io/badge/powered_by-dsh-4D6BFE?style=flat-square&logo=deepseek&logoColor=white)](https://github.com/deepseek-ai/deepseek-harness) [![](https://img.shields.io/badge/powered_by-%E5%93%88%E5%9F%BA%E7%B1%B3-8E75B2?style=flat-square&logo=googlegemini&logoColor=white)](https://github.com/google-gemini/gemini-cli)
