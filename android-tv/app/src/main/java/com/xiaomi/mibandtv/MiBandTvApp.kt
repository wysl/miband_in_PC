package com.xiaomi.mibandtv

import android.annotation.SuppressLint
import android.app.Application
import android.bluetooth.BluetoothAdapter
import android.bluetooth.BluetoothManager
import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.provider.Settings
import com.xiaomi.mibandtv.cloud.MiHealthClient
import com.xiaomi.mibandtv.cloud.XiaomiAuth
import com.xiaomi.mibandtv.data.AppSettings
import com.xiaomi.mibandtv.data.AuthToken
import com.xiaomi.mibandtv.data.BandDeviceInfo
import com.xiaomi.mibandtv.data.BandKeyRecord
import com.xiaomi.mibandtv.data.ConnectionState
import com.xiaomi.mibandtv.data.HealthStore
import com.xiaomi.mibandtv.data.HrPoint
import com.xiaomi.mibandtv.data.LogLine
import com.xiaomi.mibandtv.data.RealtimeSample
import com.xiaomi.mibandtv.data.ScannedBtDevice
import com.xiaomi.mibandtv.data.StorageRepo
import com.xiaomi.mibandtv.protocol.AndroidBleTransport
import com.xiaomi.mibandtv.protocol.AndroidSppTransport
import com.xiaomi.mibandtv.protocol.BandCrypto
import com.xiaomi.mibandtv.protocol.BandSession
import com.xiaomi.mibandtv.protocol.HrBroadcastClient
import com.xiaomi.mibandtv.service.BandForegroundService
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

data class UiState(
    val connectionState: ConnectionState = ConnectionState.DISCONNECTED,
    val statusText: String = "未连接",
    val activeTransport: String = "", // hr_broadcast | spp | ble | ""
    val deviceInfo: BandDeviceInfo = BandDeviceInfo(),
    val realtime: RealtimeSample? = null,
    val liveHrSeries: List<HrPoint> = emptyList(),
    val health: HealthStore = HealthStore(),
    val settings: AppSettings = AppSettings(),
    val token: AuthToken? = null,
    val bandKeys: List<BandKeyRecord> = emptyList(),
    val qrState: String = "idle", // idle | loading | ready | syncing | done | error
    val qrHint: String = "",
    val qrBitmap: Bitmap? = null,
    val isSyncingCloud: Boolean = false,
    val appInForeground: Boolean = false,
    val btDevices: List<ScannedBtDevice> = emptyList(),
    val logs: List<LogLine> = emptyList()
)

class AppController(private val context: Context) {
    val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    val repo = StorageRepo(context)

    private val _state = MutableStateFlow(UiState())
    val state: StateFlow<UiState> = _state.asStateFlow()

    private var session: BandSession? = null
    private var hrBroadcast: HrBroadcastClient? = null
    private var connectJob: Job? = null
    private var qrJob: Job? = null
    private var cloudLoopJob: Job? = null

    init {
        val tok = repo.loadToken()
        val keys = repo.loadBandKeys()
        val settings = repo.loadSettings()
        val health = repo.loadHealth()
        val bestKey = repo.pickBestBandKey(settings.bandAddress)
        val addr = settings.bandAddress.ifBlank { bestKey?.mac.orEmpty() }
        val initConn = if (tok != null) ConnectionState.CLOUD_ONLY else ConnectionState.DISCONNECTED
        _state.value = UiState(
            connectionState = initConn,
            statusText = if (tok != null) "云端模式" else "未连接",
            deviceInfo = BandDeviceInfo(
                name = bestKey?.name ?: "小米手环",
                model = bestKey?.model ?: "",
                address = addr
            ),
            health = health,
            settings = settings.copy(bandAddress = addr),
            token = tok,
            bandKeys = keys
        )
        addLog("info", "小米手环 TV 已启动")
        refreshPairedBtDevices()
        startCloudPollingLoop()
        autoTryHrBroadcastOnLaunch()
    }

    private fun autoTryHrBroadcastOnLaunch() {
        val st = _state.value
        val hasBondedBand = st.btDevices.any {
            it.name.contains("Band", ignoreCase = true) ||
                it.name.contains("Xiaomi", ignoreCase = true) ||
                it.name.contains("手环")
        }
        if (st.settings.transport in listOf("auto", "hr_broadcast") &&
            (st.settings.bandAddress.isNotBlank() || hasBondedBand)
        ) {
            scope.launch {
                delay(1200)
                if (_state.value.connectionState != ConnectionState.CONNECTED &&
                    _state.value.connectionState != ConnectionState.CONNECTING
                ) {
                    tryConnectHrBroadcast(quietFail = true)
                }
            }
        }
    }

    fun addLog(level: String, message: String) {
        android.util.Log.i("MiBandTV", "[$level] $message")
        val t = SimpleDateFormat("HH:mm:ss", Locale.getDefault()).format(Date())
        _state.update { s ->
            val next = (s.logs + LogLine(t, level, message)).takeLast(80)
            s.copy(logs = next)
        }
    }

    private fun startCloudPollingLoop() {
        cloudLoopJob?.cancel()
        cloudLoopJob = scope.launch {
            while (isActive) {
                val st = _state.value
                if (st.token != null && st.connectionState != ConnectionState.CONNECTED) {
                    runCatching {
                        val client = MiHealthClient(st.token)
                        val updated = client.syncCloudToday(_state.value.health)
                        repo.saveHealth(updated)
                        _state.update { it.copy(health = updated) }
                        if (_state.value.settings.overlayEnabled) {
                            syncOverlayService()
                        }
                    }
                }
                delay(180_000L)
            }
        }
    }

    @SuppressLint("MissingPermission")
    fun refreshPairedBtDevices() {
        val bm = context.getSystemService(Context.BLUETOOTH_SERVICE) as? BluetoothManager
        val adapter: BluetoothAdapter? = bm?.adapter
        if (adapter == null || !adapter.isEnabled) {
            _state.update { it.copy(btDevices = emptyList()) }
            return
        }
        val list = runCatching {
            adapter.bondedDevices.map { d ->
                ScannedBtDevice(
                    name = d.name?.ifBlank { "未知蓝牙设备" } ?: "未知蓝牙设备",
                    address = d.address,
                    bonded = true
                )
            }.sortedByDescending { it.name.contains("Band", ignoreCase = true) || it.name.contains("Xiaomi", ignoreCase = true) || it.name.contains("手环") }
        }.getOrDefault(emptyList())
        _state.update { it.copy(btDevices = list) }
    }

    fun selectBandAddress(mac: String, name: String? = null) {
        val norm = StorageRepo.normalizeMac(mac)
        updateSettings { it.copy(bandAddress = norm) }
        _state.update { s ->
            s.copy(deviceInfo = s.deviceInfo.copy(address = norm, name = name ?: s.deviceInfo.name))
        }
        addLog("ok", "已选定手环地址: $norm")
    }

    fun updateSettings(transform: (AppSettings) -> AppSettings) {
        val next = transform(_state.value.settings)
        repo.saveSettings(next)
        _state.update { it.copy(settings = next) }
        syncOverlayService()
    }

    fun setAppInForeground(inForeground: Boolean) {
        _state.update { it.copy(appInForeground = inForeground) }
        syncOverlayService()
    }

    fun toggleHeroTheme() {
        updateSettings { it.copy(heroTheme = if (it.heroTheme == "gold") "spectrum" else "gold") }
    }

    fun cycleOverlayPosition() {
        val order = listOf("top_right", "top_left", "bottom_right", "bottom_left")
        val cur = _state.value.settings.overlayPosition
        val next = order[(order.indexOf(cur) + 1) % order.size]
        updateSettings { it.copy(overlayPosition = next) }
    }

    fun toggleOverlay(enable: Boolean): Boolean {
        if (enable && !Settings.canDrawOverlays(context)) {
            addLog("warn", "需要悬浮窗权限：请在电视权限设置中允许“显示在其他应用上层”")
            return false
        }
        updateSettings { it.copy(overlayEnabled = enable) }
        return true
    }

    fun syncOverlayService() {
        val s = _state.value.settings
        val intent = Intent(context, BandForegroundService::class.java)
        if (s.overlayEnabled && Settings.canDrawOverlays(context)) {
            intent.action = BandForegroundService.ACTION_SHOW_OVERLAY
            runCatching { context.startForegroundService(intent) }
        } else {
            intent.action = BandForegroundService.ACTION_HIDE_OVERLAY
            runCatching { context.startService(intent) }
        }
    }

    // --------------------------------------------------- Bluetooth Connect
    private suspend fun tryConnectHrBroadcast(quietFail: Boolean): Boolean {
        val bm = context.getSystemService(Context.BLUETOOTH_SERVICE) as? BluetoothManager
        val adapter = bm?.adapter ?: return false
        if (!adapter.isEnabled) return false

        val st = _state.value
        val bondedBandAddr = st.btDevices.firstOrNull {
            it.name.contains("Band", ignoreCase = true) ||
                it.name.contains("Xiaomi", ignoreCase = true) ||
                it.name.contains("手环")
        }?.address
        val targetAddr = st.settings.bandAddress.ifBlank { bondedBandAddr }

        val client = HrBroadcastClient(
            context = context,
            adapter = adapter,
            onLog = ::addLog,
            onHeartRate = { bpm ->
                val now = System.currentTimeMillis()
                val label = SimpleDateFormat("HH:mm:ss", Locale.getDefault()).format(Date(now))
                val prev = _state.value.realtime
                onRealtimeSample(
                    RealtimeSample(
                        timestampMs = now,
                        timeLabel = label,
                        heartRate = bpm,
                        steps = prev?.steps,
                        calories = prev?.calories,
                        standingHours = prev?.standingHours
                    )
                )
            },
            onBattery = { level ->
                _state.update { s -> s.copy(deviceInfo = s.deviceInfo.copy(batteryLevel = level)) }
            },
            onDisconnected = { onLinkDropped() }
        )

        val ok = try {
            client.connect(targetAddr)
        } catch (e: Throwable) {
            if (!quietFail) addLog("warn", "心率广播连接失败: ${e.message}")
            false
        }

        if (ok) {
            hrBroadcast = client
            _state.update { s ->
                s.copy(
                    connectionState = ConnectionState.CONNECTED,
                    activeTransport = "hr_broadcast",
                    statusText = "心率广播实时",
                    deviceInfo = s.deviceInfo.copy(
                        name = client.connectedName.ifBlank { s.deviceInfo.name },
                        address = client.connectedAddress.ifBlank { s.deviceInfo.address }
                    )
                )
            }
            syncOverlayService()
            return true
        }
        client.close()
        return false
    }

    fun connectBand() {
        connectJob?.cancel()
        connectJob = scope.launch {
            val st = _state.value
            val mode = st.settings.transport
            val bm = context.getSystemService(Context.BLUETOOTH_SERVICE) as? BluetoothManager
            val adapter = bm?.adapter
            if (adapter == null || !adapter.isEnabled) {
                addLog("err", "电视蓝牙未开启")
                return@launch
            }

            disconnectInternal(silent = true)
            _state.update { it.copy(connectionState = ConnectionState.CONNECTING, statusText = "正在连接手环…") }

            // 1) Try standard BLE Heart Rate Broadcast (0x180D / 0x2A37) first in hr_broadcast or auto mode
            if (mode == "hr_broadcast" || mode == "auto") {
                _state.update { it.copy(statusText = "检测心率广播 (0x180D)…") }
                if (tryConnectHrBroadcast(quietFail = mode == "auto")) {
                    return@launch
                }
                if (mode == "hr_broadcast") {
                    val fallbackState = if (_state.value.token != null) ConnectionState.CLOUD_ONLY else ConnectionState.DISCONNECTED
                    _state.update {
                        it.copy(
                            connectionState = fallbackState,
                            activeTransport = "",
                            statusText = if (fallbackState == ConnectionState.CLOUD_ONLY) "云端模式（未检测到心率广播）" else "未检测到心率广播"
                        )
                    }
                    addLog("err", "未检测到心率广播：请确认手环已开启「心率广播」且靠近电视")
                    return@launch
                }
            }

            // 2) Proprietary SPP V2 / BLE V2 (requires MAC + Auth Key)
            val addr = st.settings.bandAddress.ifBlank { st.deviceInfo.address }
            if (addr.isBlank()) {
                val fallbackState = if (_state.value.token != null) ConnectionState.CLOUD_ONLY else ConnectionState.DISCONNECTED
                _state.update { it.copy(connectionState = fallbackState, statusText = if (fallbackState == ConnectionState.CLOUD_ONLY) "云端模式" else "未连接") }
                addLog("err", "未配置手环 MAC 地址，请先在「设备」页扫码登录或选择已配对蓝牙设备")
                return@launch
            }
            val keyRec = repo.pickBestBandKey(addr)
            if (keyRec == null || keyRec.key.length != 32) {
                val fallbackState = if (_state.value.token != null) ConnectionState.CLOUD_ONLY else ConnectionState.DISCONNECTED
                _state.update { it.copy(connectionState = fallbackState, statusText = if (fallbackState == ConnectionState.CLOUD_ONLY) "云端模式" else "未连接") }
                addLog("err", "缺少手环 Auth Key，请先在「设备」页扫码登录小米账号自动获取密钥")
                return@launch
            }

            val transports = when (mode) {
                "spp" -> listOf(AndroidSppTransport(adapter, addr, scope, ::addLog))
                "ble" -> listOf(AndroidBleTransport(context, adapter, addr, ::addLog))
                else -> listOf(
                    AndroidSppTransport(adapter, addr, scope, ::addLog),
                    AndroidBleTransport(context, adapter, addr, ::addLog)
                )
            }

            val authKeyBytes = BandCrypto.hexToBytes(keyRec.key)
            var established: BandSession? = null
            var establishedType = ""
            var lastError: String? = null

            for (transport in transports) {
                val sess = BandSession(
                    transport = transport,
                    authKey = authKeyBytes,
                    phoneId = keyRec.phoneId,
                    scope = scope,
                    onLog = ::addLog,
                    onRealtime = { sample -> onRealtimeSample(sample) },
                    onDisconnected = { onLinkDropped() }
                )
                try {
                    _state.update { it.copy(connectionState = ConnectionState.CONNECTING, statusText = if (transport.isSpp) "SPP 连接中…" else "BLE 连接中…") }
                    sess.start()
                    _state.update { it.copy(connectionState = ConnectionState.AUTHENTICATING, statusText = "加密鉴权中…") }
                    val authed = sess.authenticate()
                    if (!authed) {
                        sess.close()
                        lastError = "手环鉴权未通过"
                        continue
                    }
                    established = sess
                    establishedType = if (transport.isSpp) "spp" else "ble"
                    break
                } catch (e: Throwable) {
                    sess.close()
                    lastError = e.message ?: e.javaClass.simpleName
                    addLog("warn", "通道失败: $lastError")
                }
            }

            if (established == null) {
                val fallbackState = if (_state.value.token != null) ConnectionState.CLOUD_ONLY else ConnectionState.DISCONNECTED
                _state.update {
                    it.copy(
                        connectionState = fallbackState,
                        activeTransport = "",
                        statusText = if (fallbackState == ConnectionState.CLOUD_ONLY) "云端模式（蓝牙未连）" else "连接失败"
                    )
                }
                addLog("err", "手环连接失败：${lastError ?: "未知原因"}")
                return@launch
            }

            session = established
            _state.update { it.copy(connectionState = ConnectionState.CONNECTED, activeTransport = establishedType, statusText = "蓝牙已直连") }
            val info = runCatching { established.getInfo(addr, keyRec.name) }.getOrNull()
            if (info != null) {
                _state.update { it.copy(deviceInfo = info) }
                addLog("ok", "已读取设备：${info.model.ifBlank { info.name }}，电量 ${info.batteryLevel ?: "--"}%")
            }
            if (_state.value.settings.autoSyncTime) {
                runCatching { established.syncTime() }
            }
            runCatching { established.setRealtime(true) }
            syncOverlayService()
        }
    }

    private fun onRealtimeSample(sample: RealtimeSample) {
        _state.update { s ->
            val nextSeries = if (sample.heartRate != null && sample.heartRate in 25..240) {
                (s.liveHrSeries + HrPoint(sample.timeLabel.take(5), sample.heartRate, sample.timestampMs / 1000L)).takeLast(60)
            } else s.liveHrSeries
            s.copy(realtime = sample, liveHrSeries = nextSeries)
        }
        if (_state.value.settings.overlayEnabled) {
            syncOverlayService()
        }
    }

    private fun onLinkDropped() {
        session = null
        hrBroadcast = null
        val hasCloud = _state.value.token != null
        _state.update {
            it.copy(
                connectionState = if (hasCloud) ConnectionState.CLOUD_ONLY else ConnectionState.DISCONNECTED,
                activeTransport = "",
                statusText = if (hasCloud) "云端模式（蓝牙已断开）" else "已断开连接"
            )
        }
        addLog("warn", "手环蓝牙连接已断开")
        if (_state.value.settings.overlayEnabled) syncOverlayService()
    }

    fun disconnectBand() {
        connectJob?.cancel()
        disconnectInternal(silent = false)
    }

    private fun disconnectInternal(silent: Boolean) {
        session?.close()
        session = null
        hrBroadcast?.close()
        hrBroadcast = null
        val hasCloud = _state.value.token != null
        _state.update {
            it.copy(
                connectionState = if (hasCloud) ConnectionState.CLOUD_ONLY else ConnectionState.DISCONNECTED,
                activeTransport = "",
                statusText = if (hasCloud) "云端模式" else "未连接"
            )
        }
        if (!silent) addLog("info", "已断开手环蓝牙连接")
    }

    fun findBand() {
        val sess = session
        if (sess == null || !sess.isConnected) {
            addLog("warn", "请先蓝牙连接手环再使用查找功能")
            return
        }
        scope.launch {
            runCatching { sess.findBand(true) }
                .onFailure { addLog("err", "查找手环失败: ${it.message}") }
        }
    }

    fun syncBandTime() {
        val sess = session
        if (sess == null || !sess.isConnected) {
            addLog("warn", "请先蓝牙连接手环再对时")
            return
        }
        scope.launch {
            runCatching { sess.syncTime() }
                .onFailure { addLog("err", "对时失败: ${it.message}") }
        }
    }

    // --------------------------------------------------- Xiaomi Cloud QR Login & Sync
    fun startQrLogin() {
        qrJob?.cancel()
        qrJob = scope.launch {
            _state.update { it.copy(qrState = "loading", qrHint = "正在获取小米账号登录二维码…", qrBitmap = null) }
            addLog("info", "开始小米账号扫码登录…")
            try {
                val auth = XiaomiAuth()
                val token = auth.loginQr(
                    onQrReady = { pngBytes, _ ->
                        val bmp = BitmapFactory.decodeByteArray(pngBytes, 0, pngBytes.size)
                        _state.update {
                            it.copy(
                                qrState = "ready",
                                qrHint = "请用手机（微信 / 小米运动健康 / 浏览器）扫描屏幕二维码并确认登录",
                                qrBitmap = bmp
                            )
                        }
                        addLog("ok", "登录二维码已就绪，请用手机扫码")
                    }
                )
                repo.saveToken(token)
                _state.update {
                    it.copy(
                        token = token,
                        qrState = "syncing",
                        qrHint = "登录成功！正在自动读取手环密钥与近 30 天健康数据…",
                        qrBitmap = null,
                        connectionState = if (it.connectionState == ConnectionState.DISCONNECTED) ConnectionState.CLOUD_ONLY else it.connectionState,
                        statusText = if (it.connectionState == ConnectionState.DISCONNECTED) "云端模式" else it.statusText
                    )
                }
                addLog("ok", "小米账号登录成功 (UID: ${token.userId.take(3)}***)")

                val client = MiHealthClient(token)
                runCatching {
                    val keys = client.fetchBandKeys()
                    if (keys.isNotEmpty()) {
                        repo.saveBandKeys(keys)
                        val best = repo.pickBestBandKey(_state.value.settings.bandAddress)
                        val newAddr = _state.value.settings.bandAddress.ifBlank { best?.mac.orEmpty() }
                        if (newAddr.isNotBlank()) {
                            updateSettings { it.copy(bandAddress = newAddr) }
                        }
                        _state.update { s ->
                            s.copy(
                                bandKeys = keys,
                                deviceInfo = s.deviceInfo.copy(
                                    name = best?.name ?: s.deviceInfo.name,
                                    model = best?.model ?: s.deviceInfo.model,
                                    address = newAddr
                                )
                            )
                        }
                        addLog("ok", "已自动获取手环密钥（共 ${keys.size} 台设备）")
                    }
                }.onFailure {
                    addLog("warn", "自动读取手环密钥失败: ${it.message}")
                }

                syncCloudAllInternal(client)
                _state.update { it.copy(qrState = "done", qrHint = "已登录小米账号并完成云端同步") }
            } catch (e: Throwable) {
                _state.update { it.copy(qrState = "error", qrHint = "扫码失败：${e.message}", qrBitmap = null) }
                addLog("err", "扫码登录失败: ${e.message}")
            }
        }
    }

    fun cancelQrLogin() {
        qrJob?.cancel()
        _state.update { it.copy(qrState = "idle", qrHint = "", qrBitmap = null) }
    }

    fun logoutCloud() {
        qrJob?.cancel()
        repo.clearToken()
        _state.update { s ->
            s.copy(
                token = null,
                qrState = "idle",
                qrHint = "已退出小米账号",
                qrBitmap = null,
                connectionState = if (s.connectionState == ConnectionState.CLOUD_ONLY) ConnectionState.DISCONNECTED else s.connectionState,
                statusText = if (s.connectionState == ConnectionState.CLOUD_ONLY) "未连接" else s.statusText
            )
        }
        addLog("info", "已退出小米账号")
    }

    fun syncCloudNow() {
        val tok = _state.value.token
        if (tok == null) {
            addLog("warn", "请先扫码登录小米账号")
            return
        }
        scope.launch {
            syncCloudAllInternal(MiHealthClient(tok))
        }
    }

    private suspend fun syncCloudAllInternal(client: MiHealthClient) {
        if (_state.value.isSyncingCloud) return
        _state.update { it.copy(isSyncingCloud = true) }
        addLog("info", "正在同步近 30 天小米云端健康与睡眠数据…")
        try {
            val updated = client.syncCloudHealth(_state.value.health, days = 30, sleepDays = 7)
            repo.saveHealth(updated)
            _state.update { it.copy(health = updated, isSyncingCloud = false) }
            addLog("ok", "云端同步完成：每日 ${updated.daily.size} 天、睡眠 ${updated.sleep.size} 条、运动 ${updated.workouts.size} 条")
            if (_state.value.settings.overlayEnabled) syncOverlayService()
        } catch (e: Throwable) {
            _state.update { it.copy(isSyncingCloud = false) }
            addLog("err", "云端同步失败: ${e.message}")
        }
    }

    fun syncWorkouts(scopeName: String) {
        val tok = _state.value.token
        if (tok == null) {
            addLog("warn", "请先扫码登录小米账号")
            return
        }
        scope.launch {
            _state.update { it.copy(isSyncingCloud = true) }
            val label = when (scopeName) { "year" -> "今年全年"; "past" -> "往年全部"; else -> "本月" }
            addLog("info", "正在同步 $label 运动记录…")
            try {
                val (updated, count) = MiHealthClient(tok).syncWorkouts(_state.value.health, scopeName)
                repo.saveHealth(updated)
                _state.update { it.copy(health = updated, isSyncingCloud = false) }
                addLog("ok", "运动记录同步完成（$label）：本次 $count 条，累计 ${updated.workouts.size} 条")
            } catch (e: Throwable) {
                _state.update { it.copy(isSyncingCloud = false) }
                addLog("err", "运动记录同步失败: ${e.message}")
            }
        }
    }
}

class MiBandTvApp : Application() {
    lateinit var controller: AppController
        private set

    override fun onCreate() {
        super.onCreate()
        controller = AppController(this)
    }
}
