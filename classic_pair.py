"""WinRT 蓝牙经典(Classic)配对/解配工具。

用法:
  python classic_pair.py           配对（若已配对则跳过）
  python classic_pair.py --force   先解除配对再重新配对
  python classic_pair.py --unpair  只解除配对

PC 侧的配对确认会自动接受；配对时请在手环屏幕上点“允许/确认配对”。
"""
import asyncio, json, os, pathlib, sys, time

ADDR = int(os.environ.get("MIBAND_ADDR", "AA:BB:CC:DD:EE:FF").replace(":", "").replace("-", ""), 16)


def _parse_addr(addr: int | str | None) -> int:
    if isinstance(addr, int):
        return addr
    if isinstance(addr, str) and addr.strip():
        return int(addr.strip().replace(":", "").replace("-", ""), 16)
    env = os.environ.get("MIBAND_ADDR", "").strip()
    if env:
        try:
            return int(env.replace(":", "").replace("-", ""), 16)
        except ValueError:
            pass
    try:
        data_dir = os.environ.get("MIBAND_DATA_DIR")
        cfg = (pathlib.Path(data_dir) if data_dir else pathlib.Path(__file__).resolve().parent) / "config.json"
        if cfg.exists():
            a = str(json.loads(cfg.read_text(encoding="utf-8")).get("address") or "").strip()
            if a:
                return int(a.replace(":", "").replace("-", ""), 16)
    except Exception:
        pass
    return ADDR


async def _classic_info(addr: int | str | None = None):
    from winrt.windows.devices.bluetooth import BluetoothDevice
    from winrt.windows.devices.enumeration import DeviceInformation
    d = await BluetoothDevice.from_bluetooth_address_async(_parse_addr(addr))
    if d is None:
        return None, None
    di = await DeviceInformation.create_from_id_async(d.device_id)
    return d, di


async def is_classic_paired(addr: int | str | None = None) -> bool:
    d, di = await _classic_info(addr)
    if d is None:
        return False
    try:
        return bool(di.pairing.is_paired)
    finally:
        d.close()


async def unpair_classic(addr: int | str | None = None, quiet: bool = False) -> bool:
    """解除 Windows 的经典蓝牙配对。返回是否真的做了解配。"""
    d, di = await _classic_info(addr)
    if d is None:
        if not quiet: print("classic device not found", flush=True)
        return False
    try:
        if not di.pairing.is_paired:
            if not quiet: print("classic: not paired", flush=True)
            return False
        res = await di.pairing.unpair_async()
        if not quiet: print("classic unpair status:", getattr(res, "status", res), flush=True)
        return True
    finally:
        d.close()


async def pair_classic(addr: int | str | None = None, timeout: float = 50.0) -> bool:
    """经典蓝牙配对。已配对时直接返回 True；需要用户在手环上确认。"""
    from winrt.windows.devices.enumeration import (DevicePairingKinds, DevicePairingProtectionLevel,
                                                   DevicePairingResultStatus)
    d, di = await _classic_info(addr)
    if d is None:
        print("classic device not found", flush=True)
        return False
    try:
        print(f"classic: {d.name} conn={d.connection_status} paired={di.pairing.is_paired}", flush=True)
        if di.pairing.is_paired:
            return True
        p = di.pairing
        if not p.can_pair:
            print("classic device cannot pair", flush=True)
            return False
        custom = p.custom

        def handler(sender, args):
            print("  pairing requested (PC side auto-accept); 请在手环屏幕上点允许", flush=True)
            try:
                args.accept()
            except Exception as e:
                print("  accept err", type(e).__name__, str(e)[:100], flush=True)

        token = custom.add_pairing_requested(handler)
        try:
            print(">>> 等待手环确认配对（手环屏幕点允许）…", flush=True)
            for level in (DevicePairingProtectionLevel.ENCRYPTION_AND_AUTHENTICATION,
                          DevicePairingProtectionLevel.ENCRYPTION):
                t = time.time()
                try:
                    res = await asyncio.wait_for(
                        custom.pair_with_protection_level_async(DevicePairingKinds.CONFIRM_ONLY, level), timeout)
                except asyncio.TimeoutError:
                    print("pair timeout at level", level, flush=True)
                    continue
                print(f"pair result: status={res.status} protection_used={res.protection_level_used} ({time.time()-t:.1f}s)", flush=True)
                if res.status == DevicePairingResultStatus.PAIRED:
                    break
        finally:
            try:
                custom.remove_pairing_requested(token)
            except Exception:
                pass
        _, di2 = await _classic_info(addr)
        ok = bool(di2.pairing.is_paired)
        print("classic paired:", ok, flush=True)
        return ok
    finally:
        try:
            d.close()
        except Exception:
            pass


async def main():
    force = "--force" in sys.argv
    only_unpair = "--unpair" in sys.argv
    if only_unpair:
        await unpair_classic()
        return 0
    if force:
        await unpair_classic()
        await asyncio.sleep(0.5)
    ok = await pair_classic()
    return 0 if ok else 3


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
