# MiBand PC MCP Server

供 AI Agent（Antigravity / Cursor / Claude Desktop / Gemini CLI / DSH 等）直接读取小米手环实时与历史健康数据、控制手环与桌面心率浮窗的 **Model Context Protocol (MCP)** 服务端。

- **零第三方依赖**：仅依赖 Python 3.10+ 标准库，无需 `pip install`。
- **自动端口发现**：默认自动从 `%LOCALAPPDATA%\MiBandPC\logs\launcher.log` 识别正在运行的 Tauri 桌面端端口（或回退 `http://127.0.0.1:8765`）；即使桌面端未运行，读取类工具也会自动回退读取本地缓存 `health.json` / `last_info.json`。

## 提供的工具（Tools）

| 工具名 | 说明 |
|---|---|
| `miband_get_status` | 获取当前连接状态、数据源（`live` / `cloud` / `cache`）、电量、实时心率/步数/热量及近 15 条心率 |
| `miband_get_health_summary` | 获取今日步数、目标进度、活动消耗、步行距离、中高强度、血氧（均值/区间/最新）与昨晚睡眠分期 |
| `miband_get_trends` | 获取近 `1–30` 天每日健康趋势（含训练负荷、活力值）、近 7 晚睡眠、近 24 小时分时数据与体重记录 |
| `miband_get_workouts` | 获取近 12 个月单次运动/训练完整记录（支持按 `month` / `days` / `category` 筛选，含月度汇总、分类指标、5 档心率区间、训练负荷与恢复时间） |
| `miband_get_relatives` | 获取小米云端亲友今日健康状态（步数/热量/心率/血氧/睡眠）与近 7 天趋势，支持按昵称筛选及 `sync: true` 触发同步 |
| `miband_sync_health` | 立即触发一次手环活动文件 + 小米云端历史同步 |
| `miband_control_band` | 控制手环：`connect` / `disconnect` / `start_hr_stream` / `stop_hr_stream` / `sync_time` / `find_band` / `stop_find_band` |
| `miband_set_overlay` | 控制桌面 5% 透明心率浮窗（开关、置顶、鼠标穿透、月白/黑底主题） |
| `miband_update_settings` | 修改步数目标、活动卡片主题（`gold` / `spectrum`）、高心率/低电量提醒阈值等 |

## MCP 客户端配置示例

在支持 stdio MCP 的客户端配置文件中加入：

```json
{
  "mcpServers": {
    "miband-pc": {
      "command": "python",
      "args": ["<仓库路径>/mcp/miband_mcp.py"],
      "env": {
        "MIBAND_API_URL": "http://127.0.0.1:8765"
      }
    }
  }
}
```

> 说明：`MIBAND_API_URL` 和 `MIBAND_DATA_DIR` 均为可选项；使用 Tauri 桌面版时直接省略 `MIBAND_API_URL` 即可自动发现当前运行端口。
