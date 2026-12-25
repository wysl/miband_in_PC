# miband_in_PC

在 Windows PC 上通过**蓝牙经典 SPP（RFCOMM）**直连小米手环 11（Vela / protobuf 协议）的本地伴侣应用：完成配对、应用层鉴权、读取设备信息/电量、同步时间、持续实时心率/步数/热量推送，并拉取活动文件解析每日活动与睡眠摘要。界面是一个手机比例的轻量本地 Web UI（Python 标准库 HTTP 服务 + 原生 HTML/CSS/JS，SSE 实时推送）。提供 **Tauri 2 原生窗口（WebView2）x64 桌面版**，也可以用 Edge `--app` / 浏览器源码方式运行。

> 非官方项目，与小米无关；仅用于个人学习、研究与自己的设备。协议来自公开的社区逆向成果，固件升级后可能失效。

## 界面截图

<p align="center">
  <img src="docs/screenshots/home.png" width="260" alt="首页" />
  &nbsp;&nbsp;
  <img src="docs/screenshots/device.png" width="260" alt="设备" />
  &nbsp;&nbsp;
  <img src="docs/screenshots/log.png" width="260" alt="运行日志" />
</p>

> 截图使用示例数据（设备信息、步数、心率、睡眠均为虚构演示值），仅用于展示界面效果；实际界面显示的是连接手环/云端后读取到的真实数据。

## 功能

- **经典蓝牙连接与鉴权**：WinRT 配对 → RFCOMM SPP → V1 版本探测 → V2 帧协议 → `AUTH_VERIFY / AUTH_CONFIRM`（AES-CCM / AES-CTR / HKDF，auth key + `phone_id`）
- **右上角状态下拉菜单（连接操作入口）**：点击右上角状态胶囊展开操作——已连接时显示 **「断开连接」**；未连接/缓存数据时显示 **「开始连接」** 与 **「新连接 / 重新匹配」** 两项。
  - **「开始连接」= 仅直接重连**：用于已配对设备断线、蓝牙离开范围回来后重新连接；只尝试 SPP 直接连接，**不会删除配对，也不会重新配对**；尚未配对时提示先用「新连接 / 重新匹配」
  - **「新连接 / 重新匹配」**：首次连接或需要重新配对时使用——先删除旧配对（如有，`unpair`）→ 经典蓝牙配对（手环屏幕点“允许”）→ 连接；配对时只需在**手环屏幕**确认
  - 设备页底部也提供等价的「新连接 / 重新匹配」入口；首页底部不再放连接按钮，只保留实时流/同步时间（未连接时隐藏）
- **实时统计流**：连接成功后自动发 `8/45` 开启，持续接收 `8/47 RealTimeStats` 心跳/步数/活动热量并推送到界面（`8/46` 停止）。实测心率约每 1–10 秒更新一次（开启手环“心率广播”后更快）。
- **设备信息与电量**：鉴权后读取 `SYSTEM/2`（型号/固件/序列号）与 `SYSTEM/1`（电量/充电状态）
- **时间同步**：`SYSTEM/3` Clock 命令（日期/时间/时区，24 小时制）
- **健康历史**：`health.py` 移植了 Gadgetbridge 的活动文件协议（8/1 今日列表、8/2 往日列表、8/3 请求文件、channel 5 分片接收 + CRC32 + 8/5 ACK），并解析：
  - 每日汇总（`0/0 detail=1` v2–v5）：步数、活动/总热量、静息/最高/最低/平均心率、压力、血氧、站立小时、活力值等
  - 每日明细（`0/0 detail=0` v1–v4）：位打包的分钟级步数/心率/热量/血氧/压力 → 按小时聚合
  - 睡眠详情（`0/8` v1–v5，type16 汇总 + type17 分期）、睡眠分期（`0/3` v2）
- **睡眠摘要补充**：手环的睡眠原始文件常常已被手机 Mi Fitness 取走，此时从同一小米账号云端读回已同步的睡眠摘要（来源会明确标注“云端”）
- **SSE 实时界面**：`GET /api/events`（`text/event-stream`）推送状态，前端 `EventSource` 订阅；只有浏览器不支持 SSE 时才退回轮询
- **本地界面**：首页（问候/日期/连接状态、今日活动主卡、实时心率卡、睡眠卡、连接/实时流/同步时间按钮）、设备页（设备信息 + 健康同步 + 强制重配 + 连接说明）、日志页（协议日志实时滚动）

## 目录结构

```
app.py            # 本地 HTTP 服务 + 状态机/实时流/SSE（源码运行时的 Edge --app 启动器）
band.py           # BLE V2 / protobuf 编解码 / 鉴权 KDF / 加密（协议核心，也包含 BLE 实时流）
spp_band.py       # 经典蓝牙 SPP 客户端（V1 探测→V2 会话→鉴权→info/time/hr/sync）
classic_pair.py   # WinRT 蓝牙经典配对 / 解配工具
health.py         # 活动文件同步 + 睡眠/每日汇总/每日明细解析 + 云端睡眠摘要补充
sidecar_entry.py  # PyInstaller 打包入口（预导入 WinRT / 可选云端依赖）
web/index.html    # 界面结构
web/app.css       # 样式（暖纸底 + 深色活动主卡 + 珊瑚橙强调色）
web/app.js        # 原生 JS：SSE 渲染、睡眠/心率曲线、按钮交互
src-tauri/        # Tauri 2（Rust）桌面外壳：启动 sidecar、WebView2 原生窗口、图标与 NSIS 打包配置
scripts/build_sidecar.py  # 用 PyInstaller 构建 miband-core.exe
package.json      # Tauri CLI 依赖
start-ui.bat      # Windows 双击启动
requirements.txt  # Python 依赖
docs/screenshots/ # README 界面截图（示例数据）
```

## 环境要求

- Windows 10 / 11（使用 WinRT 蓝牙 API，仅 Windows）
- 带蓝牙 LE + 经典蓝牙的适配器
- Python 3.10+（已在 Python 3.15 / Windows 上验证）
- Microsoft Edge（用于 `--app` 窗口；没有时会退回默认浏览器）
- 小米手环 11（Vela/protobuf 系列；固件版本差异可能导致协议变化）

## 安装与配置

```bash
pip install -r requirements.txt
```

### 1. 手环蓝牙地址

代码不内置任何设备地址。运行前设置环境变量 `MIBAND_ADDR`（Windows cmd 示例）：

```bat
set MIBAND_ADDR=AA:BB:CC:DD:EE:FF
```

也可以直接改 `band.py` / `classic_pair.py` 里的默认值（占位地址 `AA:BB:CC:DD:EE:FF`）。

### 2. 手环鉴权信息 `state/band_key.json`

应用连接手环需要你自己的手环 `auth key`（`encrypt_key`，32 位十六进制）和 `phone_id`。这些属于你的私密数据，**本仓库不包含任何真实密钥、账号 token 或健康数据**；`state/` 已加入 `.gitignore`。

请从你自己的小米账号/绑定数据中导出后，手工建立 `state/band_key.json`（不要提交到 Git）：

```json
[
  {
    "name": "Xiaomi Smart Band 11",
    "model": "miwear.watch.xxxx",
    "mac": "AA:BB:CC:DD:EE:FF",
    "key": "0123456789abcdef0123456789abcdef",
    "phone_id": "YOUR-PHONE-ID"
  }
]
```

`model` 以 `miwear` 开头的记录会被用于手环 11 的连接；`key` 必填；`phone_id` 建议填写（部分手环/配对状态需要）。`health.py` 里的 `parse` / `show` 子命令也可在本地调试，但运行 UI 不需要额外配置。

### 3. 可选：云端睡眠摘要

`health.py::sync_cloud_sleep()` 会尝试从工作目录的 `token.json`（小米账号登录态）读取亲友列表中的睡眠，如存在 `state/owner_token.json` 会优先使用其中的 `user_id`。它依赖一个可选的本地 `mi-fitness` Python 包（放在 `../mi-fitness/src`）；没有安装/没有登录态时只是跳过云端补充，手环活动文件同步不受影响。**不要把任何 token 文件提交到仓库。**

## 运行

双击 `start-ui.bat`，或：

```bat
python app.py                 # 启动 http://127.0.0.1:8765/ 并用 Edge 应用窗口打开
python app.py --no-browser    # 只启动服务
python app.py --port 8800     # 换端口
```

服务仅监听 `127.0.0.1`。若端口已被本应用占用，重复启动会直接打开窗口。

命令行也可单独使用：

```bash
python spp_band.py info       # 设备信息 + 电量
python spp_band.py time       # 同步时间
python spp_band.py sync 7     # 同步近 7 天活动文件
python spp_band.py info --repair   # 直接走“新连接 / 重新匹配”（删旧配对 → 重新配对）
python classic_pair.py --unpair    # 仅解除经典配对
```

## 打包成 Tauri 2 桌面应用（x64 exe）

桌面版 = **Tauri 2 原生窗口（Rust + WebView2）** + 随安装包一起分发的 **Python sidecar（`miband-core.exe`，PyInstaller 打包）**。Tauri 外壳在启动时随机选一个本地回环端口拉起 sidecar（无控制台窗口），等待 `/api` 就绪后把现有 Web UI 加载进原生窗口；窗口关闭/应用退出时自动结束 sidecar。蓝牙协议、SSE、健康解析等核心代码全部复用 Python 版本，避免用 Rust 重写协议带来的回归风险。

### 构建前置条件

- Windows 10/11 x64、WebView2 Runtime（Windows 11 自带）
- Rust stable MSVC 工具链（`rustup default stable-msvc`）+ Visual Studio Build Tools（C++ 生成工具与 Windows SDK）
- Node.js + pnpm（安装 `@tauri-apps/cli`）
- Python 3.10+ 并已安装 `requirements.txt` 与 `pyinstaller`

### 构建步骤

```bash
pip install -r requirements.txt pyinstaller
python scripts/build_sidecar.py       # 输出 src-tauri/binaries/miband-core.exe
pnpm install
pnpm tauri build                      # 首次会下载 Rust crates 与 NSIS 工具
```

构建产物：

- 安装包：`src-tauri/target/release/bundle/nsis/MiBand PC_0.1.0_x64-setup.exe`（NSIS，当前用户安装，无需管理员权限）
- 绿色版：`src-tauri/target/release/miband-pc.exe` + 同目录的 `miband-core.exe`（也可设置环境变量 `MIBAND_CORE_PATH` 指向 sidecar）

### 桌面版的配置与数据目录

桌面版不把任何个人数据写进仓库或安装目录，运行时统一放在 `%LOCALAPPDATA%\MiBandPC\`：

```text
%LOCALAPPDATA%\MiBandPC\
  config.json              # {"address": "AA:BB:CC:DD:EE:FF"}，Tauri 外壳读取后作为 MIBAND_ADDR 传给 sidecar
  state\band_key.json      # 手环 auth key 与 phone_id（自己准备）
  state\health.json        # 同步后生成
  state\owner_token.json   # 可选：云端睡眠所属账号 token
  token.json               # 可选：云端睡眠登录态
  logs\launcher.log, sidecar.log
```

如果设置了环境变量 `MIBAND_DATA_DIR` 则改用该目录；`MIBAND_ADDR` 环境变量优先级高于 `config.json`。可选云端睡眠：构建时若存在 `../mi-fitness/src`（或设置 `MIFITNESS_SRC`）会自动一并打包；运行时把 `token.json`（及可选 `state/owner_token.json`）放到上述数据目录即可，没有也能正常使用手环核心功能。

> 说明：PyInstaller 6.x / Python 3.15 打包 `cryptography` 需要 `python3t.dll`，`scripts/build_sidecar.py` 会自动从 Python 安装目录的 `abi3t-compat` 加入；Python 3.12/3.13 环境没有该文件也能正常构建。

## 使用流程

1. 手机 Mi Fitness 保持手环已绑定；需要 PC 连接时先关闭手机蓝牙
2. 让手环进入配对 / 可连接模式（屏幕出现配对确认）
3. 首次连接：点右上角状态胶囊（显示「缓存数据」）→「新连接 / 重新匹配」：会删除旧配对（如有）并按手环确认重新配对（手环需在配对/可连接模式；配对时在**手环屏幕**点“允许”，PC 上不用点配对框）
4. 已配对后蓝牙断开/离开范围回来：点右上角状态胶囊 →「开始连接」，只做直接重连，不会删除配对或重新配对
5. 连接成功后自动开启实时统计流：心率约 15 秒出值，之后持续更新；首页步数、活动热量、心率曲线实时刷新
6. 「同步健康数据」（设备页）会通过 SPP 拉取手环活动文件并解析每日活动/睡眠；若云端睡眠可用也会一并补充
7. 已连接时点右上角状态胶囊 →「断开连接」，会先发 `8/46` 停止实时流再断开

## 隐私与安全

- 仓库不包含任何真实设备地址、序列号、账号 UID、token、auth key、睡眠/心率数据或日志
- 应用运行时产生的 `state/`（token、band_key、health.json、activity_raw、日志）和 `.edge-app-profile/` 都在 `.gitignore` 中
- 本地服务只绑定回环地址 `127.0.0.1`；SSE 只推送给本机页面
- 界面上的示例初值均为占位（0 / `—` / `--`），真实数据只在连接或同步后写入本地

## 已知限制

- 仅针对小米手环 11 系列验证（Vela/protobuf 设备）；其它 Vela 设备可能可用但未测试，不同固件版本可能导致协议差异
- 睡眠：手环活动文件里通常已经没有（已被手机 App 同步取走），当前显示的是同账号云端摘要，**不是**手环直传原始睡眠文件；若想完全直连睡眠，可尝试夜间关闭手机蓝牙让手环保留睡眠文件，但尚未验证
- 云端睡眠/账号相关功能是可选补充，需要你自己的登录态和本地 `mi-fitness` 包；本仓库不提供获取 auth key / token 的工具
- 固件 OTA、表盘、通知/来电、NFC/支付等未实现
- 蓝牙经典配对在 Windows 上偶有陈旧记录问题：断线回来直接点「连接手环」重连即可；只有确实需要重新配对时才点「新连接 / 重新匹配」（会先删除旧配对，需要手环处于可配对状态并人工在手环上确认）
- 作者不对使用本工具导致的设备问题、数据丢失或违反服务条款承担责任

## 协议参考与许可

协议实现大量参考/移植自以下开源项目，特此致谢：

- [Gadgetbridge](https://codeberg.org/Freeyourgadget/Gadgetbridge)（AGPL-3.0）—— 小米 protobuf / SPP V2 / AUTH / 活动文件与解析器
- [miband-hack](https://github.com/ptrinh/miband-hack)（AGPL-3.0-or-later）—— 协议移植笔记、AUTH 变体与 BLE/SPP 细节

因此本项目同样以 **AGPL-3.0** 发布，见 [LICENSE](LICENSE)。如果你再分发或部署为网络服务，请遵守 AGPL-3.0 的源码公开义务。
