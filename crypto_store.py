"""Windows DPAPI 凭据加密存储（零第三方依赖，仅用标准库 ctypes 调用 crypt32.dll）。

用于保护本地敏感文件（token.json / owner_token.json / band_key.json）：
- Windows 下使用当前登录用户的 DPAPI（CryptProtectData）加密落盘，其他 Windows 用户或离线拷贝均无法解密；
- 自动兼容旧版明文 JSON，读取时无缝迁移为加密格式；
- 非 Windows 平台优雅降级为 0600 权限 JSON。
"""
from __future__ import annotations

import base64
import ctypes
import json
import os
import pathlib
import sys
from typing import Any

ENC_TAG = "dpapi-v1"
_CRYPTPROTECT_UI_FORBIDDEN = 0x01


class _DATA_BLOB(ctypes.Structure):
    _fields_ = [
        ("cbData", ctypes.c_uint32),
        ("pbData", ctypes.POINTER(ctypes.c_ubyte)),
    ]


def _dpapi_available() -> bool:
    return sys.platform == "win32"


def _dpapi_protect(raw: bytes) -> bytes:
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    buf = (ctypes.c_ubyte * len(raw)).from_buffer_copy(raw) if raw else (ctypes.c_ubyte * 1)()
    in_blob = _DATA_BLOB(len(raw), buf)
    out_blob = _DATA_BLOB()
    ok = crypt32.CryptProtectData(
        ctypes.byref(in_blob),
        "MiBandPC",
        None,
        None,
        None,
        _CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(out_blob),
    )
    if not ok:
        raise OSError(f"CryptProtectData failed (err={ctypes.GetLastError()})")
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        kernel32.LocalFree(out_blob.pbData)


def _dpapi_unprotect(enc: bytes) -> bytes:
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    buf = (ctypes.c_ubyte * len(enc)).from_buffer_copy(enc)
    in_blob = _DATA_BLOB(len(enc), buf)
    out_blob = _DATA_BLOB()
    ok = crypt32.CryptUnprotectData(
        ctypes.byref(in_blob),
        None,
        None,
        None,
        None,
        _CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(out_blob),
    )
    if not ok:
        raise OSError(f"CryptUnprotectData failed (err={ctypes.GetLastError()})")
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        kernel32.LocalFree(out_blob.pbData)


def _atomic_write_text(path: pathlib.Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except Exception:
        pass
    tmp.replace(path)


def write_secret_json(path: pathlib.Path | str, obj: Any) -> None:
    """将敏感 JSON 对象加密（Windows DPAPI）后原子写入磁盘。"""
    p = pathlib.Path(path)
    raw = json.dumps(obj, ensure_ascii=False, indent=2).encode("utf-8")
    if _dpapi_available():
        try:
            enc = _dpapi_protect(raw)
            envelope = {
                "_enc": ENC_TAG,
                "data": base64.b64encode(enc).decode("ascii"),
            }
            _atomic_write_text(p, json.dumps(envelope, indent=2))
            return
        except Exception:
            pass
    _atomic_write_text(p, raw.decode("utf-8"))


def read_secret_json(path: pathlib.Path | str, *, auto_migrate: bool = True) -> Any:
    """读取敏感 JSON；若是 DPAPI 密文则解密，若是旧明文则按需自动迁移加密。"""
    p = pathlib.Path(path)
    if not p.is_file():
        return None
    parsed = json.loads(p.read_text(encoding="utf-8"))
    if isinstance(parsed, dict) and parsed.get("_enc") == ENC_TAG and isinstance(parsed.get("data"), str):
        raw = _dpapi_unprotect(base64.b64decode(parsed["data"]))
        return json.loads(raw.decode("utf-8"))
    # Legacy plaintext JSON — seamlessly migrate to DPAPI on Windows
    if auto_migrate and _dpapi_available():
        try:
            write_secret_json(p, parsed)
        except Exception:
            pass
    return parsed


def open_mi_client(token_path: pathlib.Path | str):
    """从加密（或旧明文）token.json 解密并构建 MiHealthClient，刷新写回时保持加密。"""
    from mi_fitness import MiHealthClient, XiaomiAuth
    from mi_fitness.models.auth import AuthToken

    p = pathlib.Path(token_path)
    data = read_secret_json(p, auto_migrate=True)
    if not isinstance(data, dict):
        raise FileNotFoundError(f"无效的 token 文件: {p}")

    auth = XiaomiAuth()
    auth.token = AuthToken.model_validate(data)
    auth._token_path = p

    def _encrypted_save(dst: pathlib.Path | str) -> None:
        write_secret_json(dst, json.loads(auth.token.model_dump_json()))
        auth._token_path = pathlib.Path(dst)

    auth.save_token = _encrypted_save  # type: ignore[method-assign]
    return MiHealthClient(auth)
