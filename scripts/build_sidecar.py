#!/usr/bin/env python3
"""构建 Tauri sidecar：用 PyInstaller 把 Python 后端打包成 miband-core.exe。

用法（Windows，在项目根目录）：
    python scripts/build_sidecar.py

输出：
    src-tauri/binaries/miband-core.exe

说明：
- 可选的云端睡眠功能依赖本地 mi-fitness 包。可通过环境变量 MIFITNESS_SRC 指定其 src 路径，
  默认查找 <项目>/../../mi-fitness/src（与源码工作区布局一致）；找不到则跳过，手环核心功能不受影响。
- Python 3.15 + cryptography 51 需要额外打包 python3t.dll，脚本会自动探测并加入。
"""
from __future__ import annotations

import os
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
OUT = ROOT / "src-tauri" / "binaries"
WORK = ROOT / "build_sidecar"
ENTRY = ROOT / "sidecar_entry.py"

WINRT_MODULES = [
    "winrt.windows.devices.bluetooth",
    "winrt.windows.devices.bluetooth.advertisement",
    "winrt.windows.devices.bluetooth.genericattributeprofile",
    "winrt.windows.devices.bluetooth.rfcomm",
    "winrt.windows.devices.enumeration",
    "winrt.windows.foundation",
    "winrt.windows.foundation.collections",
    "winrt.windows.networking",
    "winrt.windows.networking.sockets",
    "winrt.windows.storage.streams",
]


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    OUT.mkdir(parents=True, exist_ok=True)
    WORK.mkdir(parents=True, exist_ok=True)

    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm", "--clean", "--onefile", "--console",
        "--name", "miband-core",
        "--distpath", str(OUT),
        "--workpath", str(WORK / "work"),
        "--specpath", str(WORK / "spec"),
        "--paths", str(ROOT),
        "--add-data", f"{ROOT / 'web'};web",
    ]
    for m in WINRT_MODULES:
        cmd += ["--hidden-import", m]

    # Python 3.15（abi3t 兼容层）打包 cryptography 需要 python3t.dll
    base = pathlib.Path(sys.base_prefix)
    py3t = base / "abi3t-compat" / "python3t.dll"
    if py3t.exists():
        cmd += ["--add-binary", f"{py3t};."]

    # 云端同步与扫码登录（优先本地 mi-fitness/src，否则使用已 pip 安装的 mi_fitness 包）
    mf_env = os.environ.get("MIFITNESS_SRC")
    mf_src = pathlib.Path(mf_env) if mf_env else (ROOT.parent.parent / "mi-fitness" / "src")
    if mf_src.exists():
        cmd += ["--paths", str(mf_src), "--collect-all", "mi_fitness"]
        print(f"[build_sidecar] bundling local mi-fitness from {mf_src}")
    else:
        try:
            import importlib.util
            if importlib.util.find_spec("mi_fitness") is not None:
                cmd += ["--collect-all", "mi_fitness"]
                print("[build_sidecar] bundling installed mi_fitness package")
            else:
                print("[build_sidecar] mi_fitness not installed, skipping cloud module")
        except Exception:
            print("[build_sidecar] mi_fitness check failed, skipping cloud module")

    cmd.append(str(ENTRY))
    print("[build_sidecar] " + " ".join(cmd))
    return subprocess.call(cmd, cwd=str(ROOT))


if __name__ == "__main__":
    raise SystemExit(main())
