"""PyInstaller 打包入口：预导入 WinRT 与可选云睡眠依赖，确保静态分析能收集完整。"""
from __future__ import annotations

import sys

# WinRT 投影模块（Python 代码里多为延迟导入，显式导入让 PyInstaller 收集其 DLL/模块）
import winrt.windows.devices.bluetooth  # noqa: F401
import winrt.windows.devices.bluetooth.advertisement  # noqa: F401
import winrt.windows.devices.bluetooth.genericattributeprofile  # noqa: F401
import winrt.windows.devices.bluetooth.rfcomm  # noqa: F401
import winrt.windows.devices.enumeration  # noqa: F401
import winrt.windows.foundation  # noqa: F401
import winrt.windows.foundation.collections  # noqa: F401
import winrt.windows.networking  # noqa: F401
import winrt.windows.networking.sockets  # noqa: F401
import winrt.windows.storage.streams  # noqa: F401
import bleak  # noqa: F401
from bleak import BleakScanner  # noqa: F401

# 可选：同账号云端睡眠摘要（缺少 mi_fitness 时不影响手环核心功能）
try:
    import httpx  # noqa: F401
    import qrcode  # noqa: F401
    import mi_fitness  # noqa: F401
    import mi_fitness.auth  # noqa: F401
    import mi_fitness.auth.manager  # noqa: F401
    import mi_fitness.client.api  # noqa: F401
except Exception as exc:  # noqa: BLE001
    print(f"[miband-pc] optional mi_fitness unavailable: {exc}", file=sys.stderr)

import app  # noqa: E402

if __name__ == "__main__":
    app.main()
