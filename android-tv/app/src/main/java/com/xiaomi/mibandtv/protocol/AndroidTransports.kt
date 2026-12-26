package com.xiaomi.mibandtv.protocol

import android.annotation.SuppressLint
import android.bluetooth.BluetoothAdapter
import android.bluetooth.BluetoothDevice
import android.bluetooth.BluetoothGatt
import android.bluetooth.BluetoothGattCallback
import android.bluetooth.BluetoothGattCharacteristic
import android.bluetooth.BluetoothGattDescriptor
import android.bluetooth.BluetoothProfile
import android.bluetooth.BluetoothSocket
import android.content.Context
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeout
import java.io.IOException
import java.io.InputStream
import java.io.OutputStream
import java.util.UUID

@SuppressLint("MissingPermission")
class AndroidSppTransport(
    private val adapter: BluetoothAdapter,
    private val macAddress: String,
    private val scope: CoroutineScope,
    private val onLog: (String, String) -> Unit
) : BandTransport {
    override val isSpp: Boolean = true
    override val isConnected: Boolean get() = socket?.isConnected == true

    private var socket: BluetoothSocket? = null
    private var input: InputStream? = null
    private var output: OutputStream? = null
    private var readJob: Job? = null

    override suspend fun connect(onBytes: (ByteArray) -> Unit, onDisconnect: () -> Unit) =
        withContext(Dispatchers.IO) {
            runCatching { adapter.cancelDiscovery() }
            val device: BluetoothDevice = adapter.getRemoteDevice(macAddress)
            val uuid = UUID.fromString(BandProtocol.SPP_UUID)

            var lastErr: Throwable? = null
            val creators: List<Pair<String, () -> BluetoothSocket>> = listOf(
                "RFCOMM(secure)" to { device.createRfcommSocketToServiceRecord(uuid) },
                "RFCOMM(insecure)" to { device.createInsecureRfcommSocketToServiceRecord(uuid) },
                "RFCOMM(channel 1)" to {
                    val m = device.javaClass.getMethod("createRfcommSocket", Int::class.javaPrimitiveType)
                    m.invoke(device, 1) as BluetoothSocket
                }
            )

            var connectedSock: BluetoothSocket? = null
            for ((label, maker) in creators) {
                try {
                    onLog("info", "尝试经典蓝牙 $label 连接 $macAddress …")
                    val s = maker()
                    s.connect()
                    connectedSock = s
                    onLog("ok", "SPP $label 连接成功")
                    break
                } catch (e: Throwable) {
                    lastErr = e
                    onLog("warn", "$label 失败: ${e.message?.take(80)}")
                }
            }

            val s = connectedSock ?: throw IOException(
                "SPP 连接失败（请确认手机蓝牙已关闭，且手环已与电视配对或在配对模式）：${lastErr?.message}",
                lastErr
            )
            socket = s
            input = s.inputStream
            output = s.outputStream

            readJob = scope.launch(Dispatchers.IO) {
                val buf = ByteArray(4096)
                try {
                    while (isActive && s.isConnected) {
                        val n = input?.read(buf) ?: -1
                        if (n <= 0) break
                        onBytes(buf.copyOf(n))
                    }
                } catch (_: Throwable) {
                    // stream closed
                } finally {
                    onDisconnect()
                }
            }
        }

    override suspend fun write(data: ByteArray) = withContext(Dispatchers.IO) {
        val os = output ?: throw IOException("SPP output not open")
        os.write(data)
        os.flush()
    }

    override fun close() {
        readJob?.cancel()
        runCatching { input?.close() }
        runCatching { output?.close() }
        runCatching { socket?.close() }
        socket = null
    }
}

@SuppressLint("MissingPermission")
class AndroidBleTransport(
    private val context: Context,
    private val adapter: BluetoothAdapter,
    private val macAddress: String,
    private val onLog: (String, String) -> Unit
) : BandTransport {
    override val isSpp: Boolean = false
    @Volatile private var connected = false
    override val isConnected: Boolean get() = connected

    private var gatt: BluetoothGatt? = null
    private var writeChar: BluetoothGattCharacteristic? = null
    private var mtu = 23

    override suspend fun connect(onBytes: (ByteArray) -> Unit, onDisconnect: () -> Unit) {
        val device = adapter.getRemoteDevice(macAddress)
        val ready = CompletableDeferred<Unit>()
        val svcUuid = UUID.fromString(BandProtocol.BLE_SERVICE_UUID)
        val notifyUuid = UUID.fromString(BandProtocol.BLE_CH_NOTIFY_UUID)
        val writeUuid = UUID.fromString(BandProtocol.BLE_CH_WRITE_UUID)
        val cccdUuid = UUID.fromString("00002902-0000-1000-8000-00805f9b34fb")

        onLog("info", "尝试 BLE V2 连接 $macAddress …")
        val cb = object : BluetoothGattCallback() {
            override fun onConnectionStateChange(g: BluetoothGatt, status: Int, newState: Int) {
                if (newState == BluetoothProfile.STATE_CONNECTED) {
                    connected = true
                    onLog("ok", "BLE 已连接，正在发现服务…")
                    g.requestMtu(247)
                } else if (newState == BluetoothProfile.STATE_DISCONNECTED) {
                    connected = false
                    if (!ready.isCompleted) ready.completeExceptionally(IOException("BLE disconnected (status=$status)"))
                    onDisconnect()
                }
            }

            override fun onMtuChanged(g: BluetoothGatt, newMtu: Int, status: Int) {
                mtu = newMtu
                g.discoverServices()
            }

            @Suppress("DEPRECATION")
            override fun onServicesDiscovered(g: BluetoothGatt, status: Int) {
                val svc = g.getService(svcUuid)
                val nc = svc?.getCharacteristic(notifyUuid)
                val wc = svc?.getCharacteristic(writeUuid)
                if (nc == null || wc == null) {
                    ready.completeExceptionally(IOException("未找到 BLE V2 (fe95/005e/005f) 特征"))
                    return
                }
                writeChar = wc
                g.setCharacteristicNotification(nc, true)
                val desc = nc.getDescriptor(cccdUuid)
                if (desc != null) {
                    desc.value = BluetoothGattDescriptor.ENABLE_NOTIFICATION_VALUE
                    g.writeDescriptor(desc)
                } else {
                    ready.complete(Unit)
                }
            }

            override fun onDescriptorWrite(g: BluetoothGatt, descriptor: BluetoothGattDescriptor, status: Int) {
                if (!ready.isCompleted) ready.complete(Unit)
            }

            @Suppress("DEPRECATION")
            override fun onCharacteristicChanged(g: BluetoothGatt, ch: BluetoothGattCharacteristic) {
                val v = ch.value ?: return
                onBytes(v.copyOf())
            }
        }

        gatt = device.connectGatt(context, false, cb, BluetoothDevice.TRANSPORT_LE)
        withTimeout(20_000L) { ready.await() }
        onLog("ok", "BLE V2 通知通道已就绪 (MTU=$mtu)")
    }

    @Suppress("DEPRECATION")
    override suspend fun write(data: ByteArray) = withContext(Dispatchers.IO) {
        val g = gatt ?: throw IOException("BLE not connected")
        val wc = writeChar ?: throw IOException("BLE write char missing")
        val chunk = maxOf(20, mtu - 3)
        var off = 0
        while (off < data.size) {
            val end = minOf(data.size, off + chunk)
            wc.writeType = BluetoothGattCharacteristic.WRITE_TYPE_NO_RESPONSE
            wc.value = data.copyOfRange(off, end)
            g.writeCharacteristic(wc)
            off = end
        }
    }

    override fun close() {
        connected = false
        runCatching { gatt?.disconnect() }
        runCatching { gatt?.close() }
        gatt = null
    }
}
