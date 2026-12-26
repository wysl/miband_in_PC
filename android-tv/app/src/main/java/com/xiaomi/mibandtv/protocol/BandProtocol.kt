package com.xiaomi.mibandtv.protocol

import com.xiaomi.mibandtv.data.RealtimeSample
import com.xiaomi.mibandtv.protocol.ProtobufWire.concat
import com.xiaomi.mibandtv.protocol.ProtobufWire.f32
import com.xiaomi.mibandtv.protocol.ProtobufWire.fb
import com.xiaomi.mibandtv.protocol.ProtobufWire.fieldSint32
import com.xiaomi.mibandtv.protocol.ProtobufWire.fv
import com.xiaomi.mibandtv.protocol.ProtobufWire.oneBytes
import com.xiaomi.mibandtv.protocol.ProtobufWire.oneInt
import com.xiaomi.mibandtv.protocol.ProtobufWire.pbParse
import java.io.ByteArrayOutputStream
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.text.SimpleDateFormat
import java.util.Calendar
import java.util.Date
import java.util.Locale
import java.util.TimeZone

data class DecodedCommand(
    val type: Int?,
    val subtype: Int?,
    val status: Int?,
    val raw: ByteArray,
    val fields: Map<Int, List<Any>>,
    val auth: Map<Int, List<Any>>? = null,
    val system: Map<Int, List<Any>>? = null
)

object BandProtocol {
    const val AUTH = 1
    const val SYS = 2
    const val HEALTH = 8

    const val BLE_SERVICE_UUID = "0000fe95-0000-1000-8000-00805f9b34fb"
    const val BLE_CH_NOTIFY_UUID = "0000005e-0000-1000-8000-00805f9b34fb"
    const val BLE_CH_WRITE_UUID = "0000005f-0000-1000-8000-00805f9b34fb"
    const val SPP_UUID = "00001101-0000-1000-8000-00805f9b34fb"

    val V1_VERSION_REQ: ByteArray = BandCrypto.hexToBytes("badcfe00c00300000000ef")

    fun encodeV2(typ: Int, seq: Int, payload: ByteArray): ByteArray {
        val header = ByteBuffer.allocate(8).order(ByteOrder.LITTLE_ENDIAN)
        header.put(0xA5.toByte())
        header.put(0xA5.toByte())
        header.put((typ and 0x0F).toByte())
        header.put((seq and 0xFF).toByte())
        header.putShort(payload.size.toShort())
        header.putShort(BandCrypto.crc16arc(payload).toShort())
        return header.array() + payload
    }

    fun sessionConfigPayload(deviceType: Int? = null): ByteArray {
        val out = ByteArrayOutputStream()
        out.write(1)
        out.write(byteArrayOf(1, 3, 0, 1, 0, 0))
        out.write(byteArrayOf(2, 2, 0, 0x00, 0xFC.toByte()))
        out.write(byteArrayOf(3, 2, 0, 0x20, 0x00))
        out.write(byteArrayOf(4, 2, 0, 0x10, 0x27))
        if (deviceType != null) {
            out.write(byteArrayOf(5, 1, 0, (deviceType and 0xFF).toByte()))
        }
        return out.toByteArray()
    }

    fun sessionConfigPayloadIos(name: String = "iPhone"): ByteArray {
        val nm = name.toByteArray(Charsets.UTF_8).let { if (it.size > 64) it.copyOf(64) else it }
        val out = ByteArrayOutputStream()
        out.write(
            byteArrayOf(
                1, 1, 3, 0, 1, 0, 0,
                7, 3, 0, 18, 1, 0,
                2, 2, 0, 0xFF.toByte(), 0xFF.toByte(),
                5, 1, 0, 1,
                6, (nm.size and 0xFF).toByte(), ((nm.size ushr 8) and 0xFF).toByte()
            )
        )
        out.write(nm)
        out.write(byteArrayOf(3, 2, 0, 0x10, 0x00, 4, 2, 0, 0x98.toByte(), 0x3A))
        return out.toByteArray()
    }

    fun companionDevice(deviceType: Int, apiLevel: Float, name: String, region: String): ByteArray =
        concat(
            fv(1, deviceType),
            f32(2, apiLevel),
            fb(3, name.toByteArray(Charsets.UTF_8)),
            fv(4, 224),
            fb(5, region.toByteArray(Charsets.UTF_8))
        )

    fun cmdAuthVerify(nonce: ByteArray, deviceId: String? = null, checkDynamicCode: Boolean = false): ByteArray {
        var av = fb(1, nonce)
        if (!deviceId.isNullOrEmpty()) {
            av = concat(av, fb(2, deviceId.toByteArray(Charsets.UTF_8)))
        }
        if (checkDynamicCode) {
            av = concat(av, fv(3, 1))
        }
        return concat(fv(1, AUTH), fv(2, 26), fb(3, fb(30, av)))
    }

    fun cmdAppConfirm(encNonces: ByteArray, encDeviceInfo: ByteArray): ByteArray {
        val acct = fb(32, concat(fb(1, encNonces), fb(2, encDeviceInfo)))
        return concat(fv(1, AUTH), fv(2, 27), fb(3, acct))
    }

    fun cmdBindStatus(): ByteArray = concat(fv(1, AUTH), fv(2, 0))

    fun cmdSystem(subtype: Int): ByteArray = concat(fv(1, SYS), fv(2, subtype))

    fun cmdFindWatch(start: Boolean = true): ByteArray =
        concat(fv(1, SYS), fv(2, 18), fb(4, fv(5, if (start) 0 else 1)))

    fun cmdRealtime(enable: Boolean): ByteArray =
        concat(fv(1, HEALTH), fv(2, if (enable) 45 else 46))

    fun cmdClock(nowMs: Long = System.currentTimeMillis()): ByteArray {
        val tz = TimeZone.getDefault()
        val cal = Calendar.getInstance(tz).apply { timeInMillis = nowMs }
        val date = concat(
            fv(1, cal.get(Calendar.YEAR)),
            fv(2, cal.get(Calendar.MONTH) + 1),
            fv(3, cal.get(Calendar.DAY_OF_MONTH))
        )
        val tm = concat(
            fv(1, cal.get(Calendar.HOUR_OF_DAY)),
            fv(2, cal.get(Calendar.MINUTE)),
            fv(3, cal.get(Calendar.SECOND)),
            fv(4, cal.get(Calendar.MILLISECOND))
        )
        val rawOffsetSec = tz.rawOffset / 1000
        val dstSec = if (tz.inDaylightTime(Date(nowMs))) tz.dstSavings / 1000 else 0
        val zoneName = tz.id.ifBlank { "Asia/Shanghai" }
        val tzMsg = concat(
            fieldSint32(1, rawOffsetSec / 900),
            fieldSint32(2, dstSec / 900),
            fb(3, zoneName.toByteArray(Charsets.UTF_8))
        )
        val clock = concat(fb(1, date), fb(2, tm), fb(3, tzMsg), fv(4, 0))
        val system = fb(4, clock)
        return concat(fv(1, SYS), fv(2, 3), fb(4, system))
    }

    fun decodeCmd(raw: ByteArray): DecodedCommand {
        val f = pbParse(raw)
        val auth = oneBytes(f, 3)?.let { pbParse(it) }
        val sys = oneBytes(f, 4)?.let { pbParse(it) }
        return DecodedCommand(
            type = oneInt(f, 1),
            subtype = oneInt(f, 2),
            status = oneInt(f, 100),
            raw = raw,
            fields = f,
            auth = auth,
            system = sys
        )
    }

    fun parseRealtime(cmd: DecodedCommand): RealtimeSample? {
        if (cmd.type != HEALTH || cmd.subtype != 47) return null
        val h = oneBytes(cmd.fields, 10) ?: return null
        val health = pbParse(h)
        val r = oneBytes(health, 39) ?: return null
        val rts = pbParse(r)
        val now = System.currentTimeMillis()
        val label = SimpleDateFormat("HH:mm:ss", Locale.getDefault()).format(Date(now))
        return RealtimeSample(
            timestampMs = now,
            timeLabel = label,
            steps = oneInt(rts, 1),
            calories = oneInt(rts, 2),
            heartRate = oneInt(rts, 4),
            standingHours = oneInt(rts, 6)
        )
    }
}
