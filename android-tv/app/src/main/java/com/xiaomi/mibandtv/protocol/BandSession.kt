package com.xiaomi.mibandtv.protocol

import com.xiaomi.mibandtv.data.BandDeviceInfo
import com.xiaomi.mibandtv.data.RealtimeSample
import com.xiaomi.mibandtv.protocol.ProtobufWire.oneBytes
import com.xiaomi.mibandtv.protocol.ProtobufWire.oneInt
import com.xiaomi.mibandtv.protocol.ProtobufWire.pbParse
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withTimeoutOrNull
import java.io.ByteArrayOutputStream
import java.security.SecureRandom

interface BandTransport {
    val isSpp: Boolean
    val isConnected: Boolean
    suspend fun connect(onBytes: (ByteArray) -> Unit, onDisconnect: () -> Unit)
    suspend fun write(data: ByteArray)
    fun close()
}

class BandSession(
    private val transport: BandTransport,
    private val authKey: ByteArray,
    private val phoneId: String,
    private val scope: CoroutineScope,
    private val onLog: (String, String) -> Unit,
    private val onRealtime: (RealtimeSample) -> Unit,
    private val onDisconnected: () -> Unit
) {
    private val writeMutex = Mutex()
    private val rxBuf = ByteArrayOutputStream()
    private var sppDetectMode = transport.isSpp
    private var nextSeq = 0
    private val unacked = mutableListOf<Pair<Int, ByteArray>>()
    private var configDeferred = CompletableDeferred<Unit>()
    private val cmdChannel = Channel<DecodedCommand>(Channel.UNLIMITED)

    private var sessionKeys: SessionKeys? = null
    @Volatile var encrypted: Boolean = false
        private set
    @Volatile private var closed = false
    @Volatile private var disconnectNotified = false

    val isConnected: Boolean get() = !closed && transport.isConnected

    suspend fun start() {
        transport.connect(
            onBytes = { data -> handleIncomingBytes(data) },
            onDisconnect = { notifyDisconnect() }
        )
        if (transport.isSpp) {
            onLog("info", "→ SPP V1 版本探测")
            rawWrite(BandProtocol.V1_VERSION_REQ)
        } else {
            onLog("info", "→ BLE V2 会话配置")
            sendSession(ios = false)
        }
        val ok = withTimeoutOrNull(10_000L) { configDeferred.await() }
        if (ok == null) {
            onLog("warn", "等待会话配置回复超时，继续尝试鉴权…")
        }
    }

    private fun notifyDisconnect() {
        if (disconnectNotified) return
        disconnectNotified = true
        closed = true
        onDisconnected()
    }

    private suspend fun rawWrite(data: ByteArray) {
        writeMutex.withLock {
            transport.write(data)
        }
    }

    private fun sendFrameAsync(frame: ByteArray) {
        scope.launch(Dispatchers.IO) {
            runCatching { rawWrite(frame) }
        }
    }

    @Synchronized
    private fun handleIncomingBytes(data: ByteArray) {
        rxBuf.write(data)
        if (sppDetectMode) {
            processSppDetect()
        } else {
            processV2Frames()
        }
    }

    private fun processSppDetect() {
        var buf = rxBuf.toByteArray()
        while (buf.size >= 11) {
            val magicIdx = findMagic(buf, byteArrayOf(0xBA.toByte(), 0xDC.toByte(), 0xFE.toByte()))
            if (magicIdx < 0) {
                rxBuf.reset()
                return
            }
            if (magicIdx > 0) {
                buf = buf.copyOfRange(magicIdx, buf.size)
            }
            if (buf.size < 11) break
            val size = ((buf[5].toInt() and 0xFF) or ((buf[6].toInt() and 0xFF) shl 8)) + 8
            if (buf.size < size) break
            val frame = buf.copyOfRange(0, size)
            buf = buf.copyOfRange(size, buf.size)
            if ((frame.last().toInt() and 0xFF) != 0xEF) continue
            val payload = frame.copyOfRange(10, size - 1)
            onLog("info", "← SPP 版本回复: ${BandCrypto.bytesToHex(payload)}")
            if (payload.isNotEmpty() && (payload[0].toInt() and 0xFF) >= 2) {
                sppDetectMode = false
                rxBuf.reset()
                if (buf.isNotEmpty()) rxBuf.write(buf)
                scope.launch(Dispatchers.IO) {
                    onLog("info", "→ SPP V2 会话配置")
                    runCatching { sendSession(ios = false) }
                }
                return
            } else {
                onLog("err", "手环仅支持 SPP V1，暂不兼容")
                close()
                return
            }
        }
        rxBuf.reset()
        rxBuf.write(buf)
    }

    private fun processV2Frames() {
        var buf = rxBuf.toByteArray()
        while (buf.size >= 8) {
            val idx = findMagic(buf, byteArrayOf(0xA5.toByte(), 0xA5.toByte()))
            if (idx < 0) {
                rxBuf.reset()
                return
            }
            if (idx > 0) {
                buf = buf.copyOfRange(idx, buf.size)
            }
            if (buf.size < 8) break
            val len = (buf[4].toInt() and 0xFF) or ((buf[5].toInt() and 0xFF) shl 8)
            val total = 8 + len
            if (buf.size < total) break
            val frame = buf.copyOfRange(0, total)
            buf = buf.copyOfRange(total, buf.size)
            val expectedCrc = (frame[6].toInt() and 0xFF) or ((frame[7].toInt() and 0xFF) shl 8)
            val payload = frame.copyOfRange(8, total)
            if (BandCrypto.crc16arc(payload) != expectedCrc) {
                onLog("warn", "帧 CRC 校验失败，已丢弃")
                continue
            }
            handleV2Frame(frame[2].toInt() and 0x0F, frame[3].toInt() and 0xFF, payload)
        }
        rxBuf.reset()
        rxBuf.write(buf)
    }

    private fun findMagic(buf: ByteArray, magic: ByteArray): Int {
        outer@ for (i in 0..buf.size - magic.size) {
            for (j in magic.indices) {
                if (buf[i + j] != magic[j]) continue@outer
            }
            return i
        }
        return -1
    }

    private fun handleV2Frame(typ: Int, seq: Int, payload: ByteArray) {
        when (typ) {
            2 -> {
                onLog("info", "← 会话配置已确认")
                if (!configDeferred.isCompleted) configDeferred.complete(Unit)
            }
            3 -> {
                sendFrameAsync(BandProtocol.encodeV2(1, seq, ByteArray(0)))
                if (payload.size < 2) return
                val ch = payload[0].toInt() and 0x0F
                val op = payload[1].toInt() and 0xFF
                var body = payload.copyOfRange(2, payload.size)
                if (op == 2) {
                    val keys = sessionKeys ?: return
                    body = BandCrypto.aesCtr(keys.decKey, keys.decKey, body)
                }
                if (ch == 1) {
                    val cmd = runCatching { BandProtocol.decodeCmd(body) }.getOrNull() ?: return
                    if (cmd.type == BandProtocol.HEALTH && cmd.subtype == 47) {
                        BandProtocol.parseRealtime(cmd)?.let { onRealtime(it) }
                    } else {
                        cmdChannel.trySend(cmd)
                    }
                }
            }
            1 -> {
                synchronized(unacked) {
                    val idx = unacked.indexOfFirst { it.first == seq }
                    if (idx >= 0) {
                        repeat(idx + 1) { unacked.removeAt(0) }
                    }
                }
            }
            0 -> {
                val retry = synchronized(unacked) { unacked.firstOrNull { it.first == seq }?.second }
                if (retry != null) sendFrameAsync(retry)
            }
        }
    }

    private suspend fun sendSession(ios: Boolean) {
        nextSeq = 0
        synchronized(unacked) { unacked.clear() }
        synchronized(this) { rxBuf.reset() }
        while (cmdChannel.tryReceive().isSuccess) { /* drain */ }
        configDeferred = CompletableDeferred()
        val payload = if (ios) BandProtocol.sessionConfigPayloadIos() else BandProtocol.sessionConfigPayload(null)
        rawWrite(BandProtocol.encodeV2(2, 0, payload))
    }

    private suspend fun sendData(channel: Int, body: ByteArray, encrypted: Boolean) {
        val data = if (encrypted) {
            val keys = sessionKeys ?: error("Session not encrypted")
            BandCrypto.aesCtr(keys.encKey, keys.encKey, body)
        } else body
        val payload = byteArrayOf((channel and 0x0F).toByte(), if (encrypted) 2 else 1) + data
        val seq = nextSeq
        nextSeq = (seq + 1) and 0xFF
        val frame = BandProtocol.encodeV2(3, seq, payload)
        synchronized(unacked) { unacked.add(seq to frame) }
        rawWrite(frame)
    }

    private suspend fun waitCmd(timeoutMs: Long, predicate: (DecodedCommand) -> Boolean): DecodedCommand? {
        val deadline = System.currentTimeMillis() + timeoutMs
        while (true) {
            val left = deadline - System.currentTimeMillis()
            if (left <= 0) return null
            val cmd = withTimeoutOrNull(left) { cmdChannel.receive() } ?: return null
            if (predicate(cmd)) return cmd
        }
    }

    private data class AuthAttempt(
        val id: String,
        val deviceId: String? = null,
        val check: Boolean = false,
        val iosSession: Boolean = false
    )

    private fun buildAttempts(): List<AuthAttempt> {
        val out = mutableListOf<AuthAttempt>()
        out.add(AuthAttempt("nonce"))
        val pid = phoneId.trim()
        if (pid.isNotEmpty()) {
            out.add(AuthAttempt("id", deviceId = pid))
            if (pid.contains("_")) {
                val head = pid.substringBefore("_")
                if (head.length == 36 && head.count { it == '-' } == 4) {
                    listOf("uuid" to head, "uuid-upper" to head.uppercase(), "uuid-lower" to head.lowercase())
                        .forEach { (tag, v) ->
                            if (out.none { it.deviceId == v }) out.add(AuthAttempt(tag, deviceId = v))
                        }
                }
            }
        }
        out.add(AuthAttempt("code", deviceId = pid.ifEmpty { null }, check = true))
        val firstPass = out.toList()
        for (a in firstPass) {
            if (!a.check) {
                out.add(a.copy(id = "ios+${a.id}", iosSession = true))
            }
        }
        return out
    }

    suspend fun authenticate(): Boolean {
        val attempts = buildAttempts()
        val compIos = phoneId.trim().isNotEmpty()
        var curIos = false
        val rng = SecureRandom()

        for ((idx, a) in attempts.withIndex()) {
            if (!isConnected) break
            if (a.iosSession != curIos) {
                onLog("info", "→ 切换会话模式 (${if (a.iosSession) "iOS" else "Android"})")
                runCatching {
                    sendSession(ios = a.iosSession)
                    withTimeoutOrNull(8_000L) { configDeferred.await() }
                }
                curIos = a.iosSession
            }

            val phoneNonce = ByteArray(16).also { rng.nextBytes(it) }
            val msg = BandProtocol.cmdAuthVerify(phoneNonce, a.deviceId, a.check)
            onLog("info", "→ 鉴权步骤1 [${idx + 1}/${attempts.size} ${a.id}]")
            try {
                sendData(1, msg, encrypted = false)
            } catch (e: Throwable) {
                onLog("err", "发送鉴权请求失败: ${e.message}")
                break
            }

            val waitMs = if (idx == 0) 40_000L else 25_000L
            val cmd = waitCmd(waitMs) { it.type == BandProtocol.AUTH && (it.subtype == 26 || it.subtype == 27) }
            if (cmd == null) {
                onLog("warn", "鉴权 [${a.id}] 超时无回复")
                if (!isConnected) break
                continue
            }

            val auth = cmd.auth ?: emptyMap()
            if (cmd.subtype == 27) {
                encrypted = true
                onLog("ok", "鉴权直接通过")
                return true
            }

            val dvRaw = oneBytes(auth, 31)
            if (dvRaw == null) {
                val err = oneInt(auth, 3)
                onLog("warn", "鉴权 [${a.id}] 被拒绝 (errorCode=$err)")
                if (err == 4 && idx + 1 < attempts.size) {
                    runCatching {
                        sendData(1, BandProtocol.cmdBindStatus(), encrypted = false)
                        waitCmd(3_000L) { it.type == BandProtocol.AUTH && it.subtype == 0 }
                    }
                }
                continue
            }

            val dv = pbParse(dvRaw)
            val watchNonce = oneBytes(dv, 1)
            val watchHmac = oneBytes(dv, 2)
            if (watchNonce == null || watchHmac == null || watchHmac.size != 32) {
                onLog("warn", "deviceVerify 数据异常")
                continue
            }

            val keys = BandCrypto.deriveSessionKeys(authKey, phoneNonce, watchNonce)
            val confirm = BandCrypto.hmacSha256(keys.decKey, watchNonce + phoneNonce)
            if (!confirm.contentEquals(watchHmac)) {
                onLog("err", "手环 HMAC 校验失败：Auth Key 不匹配")
                return false
            }
            sessionKeys = keys

            val devInfo = BandProtocol.companionDevice(
                deviceType = if (compIos) 1 else 0,
                apiLevel = if (compIos) 18.0f else 34.0f,
                name = "MiBand TV",
                region = "CN"
            )
            val ccmNonce = keys.encNonce + ByteArray(8)
            val encInfo = BandCrypto.aesCcmEncrypt(keys.encKey, ccmNonce, devInfo, tagLength = 4)
            val encNonces = BandCrypto.hmacSha256(keys.encKey, phoneNonce + watchNonce)

            onLog("info", "→ 鉴权步骤2 (确认会话)")
            try {
                sendData(1, BandProtocol.cmdAppConfirm(encNonces, encInfo), encrypted = false)
            } catch (_: Throwable) {
                break
            }

            val reply = waitCmd(20_000L) { it.type == BandProtocol.AUTH && it.subtype == 27 }
            if (reply == null) {
                onLog("warn", "鉴权步骤2 超时")
                continue
            }
            val ra = reply.auth ?: emptyMap()
            val err = oneInt(ra, 3)
            if (err == null || err == 0) {
                encrypted = true
                onLog("ok", "手环鉴权成功！已建立加密通道")
                return true
            }
            onLog("warn", "鉴权步骤2 被拒绝 (errorCode=$err)")
        }
        return false
    }

    suspend fun getInfo(address: String, fallbackName: String): BandDeviceInfo {
        var model = ""
        var firmware = ""
        var serial = ""
        var battLevel: Int? = null
        var battState: Int? = null

        sendData(1, BandProtocol.cmdSystem(2), encrypted = true)
        val infoCmd = waitCmd(12_000L) { it.type == BandProtocol.SYS && it.subtype == 2 }
        infoCmd?.system?.let { sys ->
            oneBytes(sys, 3)?.let { raw ->
                val di = pbParse(raw)
                serial = oneBytes(di, 1)?.toString(Charsets.UTF_8) ?: ""
                firmware = oneBytes(di, 2)?.toString(Charsets.UTF_8) ?: ""
                model = oneBytes(di, 4)?.toString(Charsets.UTF_8) ?: ""
            }
        }

        sendData(1, BandProtocol.cmdSystem(1), encrypted = true)
        val battCmd = waitCmd(12_000L) { it.type == BandProtocol.SYS && it.subtype == 1 }
        battCmd?.system?.let { sys ->
            oneBytes(sys, 2)?.let { pRaw ->
                val power = pbParse(pRaw)
                oneBytes(power, 1)?.let { bRaw ->
                    val batt = pbParse(bRaw)
                    battLevel = oneInt(batt, 1)
                    battState = oneInt(batt, 2)
                }
            }
        }

        return BandDeviceInfo(
            name = fallbackName.ifBlank { model.ifBlank { "小米手环" } },
            model = model,
            firmware = firmware,
            serial = serial,
            address = address,
            batteryLevel = battLevel,
            batteryState = battState
        )
    }

    suspend fun syncTime() {
        sendData(1, BandProtocol.cmdClock(), encrypted = true)
        delay(500)
        onLog("ok", "已同步电视时间到手环")
    }

    suspend fun findBand(start: Boolean = true) {
        sendData(1, BandProtocol.cmdFindWatch(start), encrypted = true)
        onLog("info", if (start) "已发送查找手环（震动提醒）" else "已停止查找手环")
    }

    suspend fun setRealtime(enable: Boolean) {
        sendData(1, BandProtocol.cmdRealtime(enable), encrypted = true)
        onLog("info", if (enable) "已开启实时心率与步数推送" else "已暂停实时推送")
    }

    fun close() {
        closed = true
        runCatching { transport.close() }
    }
}
