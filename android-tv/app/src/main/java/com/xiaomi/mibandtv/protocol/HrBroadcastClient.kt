package com.xiaomi.mibandtv.protocol

import android.annotation.SuppressLint
import android.bluetooth.BluetoothAdapter
import android.bluetooth.BluetoothDevice
import android.bluetooth.BluetoothGatt
import android.bluetooth.BluetoothGattCallback
import android.bluetooth.BluetoothGattCharacteristic
import android.bluetooth.BluetoothGattDescriptor
import android.bluetooth.BluetoothProfile
import android.bluetooth.le.ScanCallback
import android.bluetooth.le.ScanFilter
import android.bluetooth.le.ScanResult
import android.bluetooth.le.ScanSettings
import android.content.Context
import android.os.ParcelUuid
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.withTimeoutOrNull
import java.io.IOException
import java.util.UUID

/**
 * Standard Bluetooth SIG BLE Heart Rate Profile (0x180D / 0x2A37) receiver.
 * Works with Xiaomi Smart Band 9/10/11 "心率广播" (Heart Rate Broadcast) without
 * disconnecting the band from the phone and without requiring Auth Key / SPP pairing.
 */
@SuppressLint("MissingPermission")
class HrBroadcastClient(
    private val context: Context,
    private val adapter: BluetoothAdapter,
    private val onLog: (String, String) -> Unit,
    private val onHeartRate: (bpm: Int) -> Unit,
    private val onBattery: (level: Int) -> Unit,
    private val onDisconnected: () -> Unit
) {
    private var gatt: BluetoothGatt? = null
    @Volatile var isConnected: Boolean = false
        private set
    @Volatile var connectedAddress: String = ""
        private set
    @Volatile var connectedName: String = ""
        private set

    suspend fun scanForHrBroadcaster(preferredMac: String? = null, timeoutMs: Long = 7_000L): BluetoothDevice? {
        val scanner = adapter.bluetoothLeScanner ?: return null
        val found = CompletableDeferred<BluetoothDevice?>()
        val settings = ScanSettings.Builder()
            .setScanMode(ScanSettings.SCAN_MODE_LOW_LATENCY)
            .build()

        val seen = mutableSetOf<String>()
        val otherHrCandidates = mutableMapOf<String, Pair<BluetoothDevice, Int>>()
        var fallbackBand: BluetoothDevice? = null

        val cb = object : ScanCallback() {
            override fun onScanResult(callbackType: Int, result: ScanResult) {
                if (found.isCompleted) return
                val dev = result.device
                val addr = dev.address ?: return
                val name = result.scanRecord?.deviceName ?: dev.name.orEmpty()
                val uuids = result.scanRecord?.serviceUuids.orEmpty()
                val has180d = uuids.any { it.uuid == HR_SERVICE_UUID }
                val isTargetMac = !preferredMac.isNullOrBlank() && addr.equals(preferredMac, ignoreCase = true)

                if (seen.add(addr) && (has180d || isTargetMac || result.rssi >= -75)) {
                    val uStr = uuids.joinToString(",") { it.uuid.toString().substring(4, 8) }
                    onLog("info", "BLE发现: '${name.ifBlank { "无名" }}' [$addr] rssi=${result.rssi} uuids=[$uStr]")
                }

                if (has180d) {
                    if (isTargetMac || preferredMac.isNullOrBlank()) {
                        onLog("ok", "命中目标 0x180D 心率广播: '${name.ifBlank { addr }}' ($addr)")
                        found.complete(dev)
                    } else {
                        val prev = otherHrCandidates[addr]
                        if (prev == null || result.rssi > prev.second) {
                            otherHrCandidates[addr] = dev to result.rssi
                        }
                    }
                } else if (isTargetMac) {
                    fallbackBand = dev
                }
            }

            override fun onScanFailed(errorCode: Int) {
                onLog("warn", "BLE 扫描失败 (code=$errorCode)")
                if (!found.isCompleted) found.complete(null)
            }
        }

        onLog("info", "正在扫描附近 BLE 心率广播 (0x180D)…")
        runCatching { scanner.startScan(null, settings, cb) }
            .onFailure {
                onLog("warn", "无法启动 BLE 扫描: ${it.message}")
                return null
            }

        return try {
            val direct = withTimeoutOrNull(timeoutMs) { found.await() }
            if (direct != null) {
                direct
            } else {
                val bestOther = otherHrCandidates.values.maxByOrNull { it.second }?.first
                if (bestOther != null) {
                    onLog("ok", "未检测到目标 MAC 广播，改连信号最强 0x180D 设备: ${bestOther.name ?: bestOther.address} (${bestOther.address})")
                }
                bestOther ?: fallbackBand
            }
        } finally {
            runCatching { scanner.stopScan(cb) }
        }
    }

    suspend fun connect(targetAddress: String?): Boolean {
        // 1) Check already GATT-connected devices first
        val bm = context.getSystemService(Context.BLUETOOTH_SERVICE) as? android.bluetooth.BluetoothManager
        val alreadyConnected = runCatching { bm?.getConnectedDevices(BluetoothProfile.GATT).orEmpty() }.getOrDefault(emptyList())
        if (alreadyConnected.isNotEmpty()) {
            onLog("info", "当前已连 GATT 设备: ${alreadyConnected.joinToString { "${it.name ?: it.address}[${it.address}]" }}")
        }

        // 2) Scan for live 0x180D HR broadcaster (or target MAC)
        val scanned = scanForHrBroadcaster(preferredMac = targetAddress, timeoutMs = 6_000L)
        val device: BluetoothDevice = scanned
            ?: alreadyConnected.firstOrNull { !targetAddress.isNullOrBlank() && it.address.equals(targetAddress, ignoreCase = true) }
            ?: targetAddress?.takeIf { it.isNotBlank() }?.let { adapter.getRemoteDevice(it) }
            ?: throw IOException("未发现开启心率广播的蓝牙设备")

        val ready = CompletableDeferred<Boolean>()
        val name = device.name?.ifBlank { "心率广播设备" } ?: "心率广播设备"
        onLog("info", "尝试连接心率广播 $name (${device.address})…")

        val callback = object : BluetoothGattCallback() {
            override fun onConnectionStateChange(g: BluetoothGatt, status: Int, newState: Int) {
                if (newState == BluetoothProfile.STATE_CONNECTED) {
                    onLog("info", "BLE 心率广播已连接，正在发现 0x180D 服务…")
                    g.discoverServices()
                } else if (newState == BluetoothProfile.STATE_DISCONNECTED) {
                    val wasConnected = isConnected
                    isConnected = false
                    if (!ready.isCompleted) ready.complete(false)
                    if (wasConnected) {
                        onDisconnected()
                    }
                }
            }

            @Suppress("DEPRECATION")
            override fun onServicesDiscovered(g: BluetoothGatt, status: Int) {
                if (status != BluetoothGatt.GATT_SUCCESS) {
                    if (!ready.isCompleted) ready.complete(false)
                    return
                }
                val hrSvc = g.getService(HR_SERVICE_UUID)
                val hrChar = hrSvc?.getCharacteristic(HR_MEASUREMENT_UUID)
                if (hrChar == null) {
                    onLog("warn", "设备未提供标准心率服务 (0x180D)，请确认手环已开启「心率广播」")
                    if (!ready.isCompleted) ready.complete(false)
                    return
                }

                g.setCharacteristicNotification(hrChar, true)
                val desc = hrChar.getDescriptor(CCCD_UUID)
                if (desc != null) {
                    desc.value = BluetoothGattDescriptor.ENABLE_NOTIFICATION_VALUE
                    g.writeDescriptor(desc)
                } else {
                    isConnected = true
                    connectedAddress = device.address
                    connectedName = name
                    if (!ready.isCompleted) ready.complete(true)
                }
            }

            @Suppress("DEPRECATION")
            override fun onDescriptorWrite(g: BluetoothGatt, descriptor: BluetoothGattDescriptor, status: Int) {
                if (descriptor.characteristic.uuid == HR_MEASUREMENT_UUID) {
                    if (status == BluetoothGatt.GATT_SUCCESS) {
                        isConnected = true
                        connectedAddress = device.address
                        connectedName = name
                        onLog("ok", "已订阅 BLE 实时心率广播 (0x2A37)！")
                        if (!ready.isCompleted) ready.complete(true)
                        // Also try reading standard battery level (0x180F / 0x2A19)
                        val battChar = g.getService(BATTERY_SERVICE_UUID)?.getCharacteristic(BATTERY_LEVEL_UUID)
                        if (battChar != null) {
                            runCatching { g.readCharacteristic(battChar) }
                        }
                    } else {
                        if (!ready.isCompleted) ready.complete(false)
                    }
                }
            }

            @Suppress("DEPRECATION")
            @Deprecated("Deprecated in Android 13+")
            override fun onCharacteristicRead(
                g: BluetoothGatt,
                characteristic: BluetoothGattCharacteristic,
                status: Int
            ) {
                if (status == BluetoothGatt.GATT_SUCCESS && characteristic.uuid == BATTERY_LEVEL_UUID) {
                    val v = characteristic.value
                    if (v != null && v.isNotEmpty()) {
                        onBattery(v[0].toInt() and 0xFF)
                    }
                }
            }

            @Suppress("DEPRECATION")
            @Deprecated("Deprecated in Android 13+")
            override fun onCharacteristicChanged(
                g: BluetoothGatt,
                characteristic: BluetoothGattCharacteristic
            ) {
                if (characteristic.uuid == HR_MEASUREMENT_UUID) {
                    val data = characteristic.value ?: return
                    val bpm = parseHeartRateMeasurement(data)
                    if (bpm != null && bpm in 25..240) {
                        onHeartRate(bpm)
                    }
                }
            }
        }

        gatt = device.connectGatt(context, false, callback, BluetoothDevice.TRANSPORT_LE)
        val ok = withTimeoutOrNull(14_000L) { ready.await() } ?: false
        if (!ok) {
            close()
        }
        return ok
    }

    fun close() {
        isConnected = false
        runCatching { gatt?.disconnect() }
        runCatching { gatt?.close() }
        gatt = null
    }

    companion object {
        val HR_SERVICE_UUID: UUID = UUID.fromString("0000180d-0000-1000-8000-00805f9b34fb")
        val HR_MEASUREMENT_UUID: UUID = UUID.fromString("00002a37-0000-1000-8000-00805f9b34fb")
        val BATTERY_SERVICE_UUID: UUID = UUID.fromString("0000180f-0000-1000-8000-00805f9b34fb")
        val BATTERY_LEVEL_UUID: UUID = UUID.fromString("00002a19-0000-1000-8000-00805f9b34fb")
        val CCCD_UUID: UUID = UUID.fromString("00002902-0000-1000-8000-00805f9b34fb")

        /**
         * Parses Bluetooth SIG Heart Rate Measurement characteristic (0x2A37).
         * Bit 0 of flags (byte 0): 0 = UINT8 HR at byte 1; 1 = UINT16 LE HR at bytes 1..2.
         */
        fun parseHeartRateMeasurement(data: ByteArray): Int? {
            if (data.size < 2) return null
            val flags = data[0].toInt() and 0xFF
            val isUint16 = (flags and 0x01) != 0
            return if (isUint16) {
                if (data.size < 3) null
                else (data[1].toInt() and 0xFF) or ((data[2].toInt() and 0xFF) shl 8)
            } else {
                data[1].toInt() and 0xFF
            }
        }
    }
}
