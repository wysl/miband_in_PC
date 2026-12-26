package com.xiaomi.mibandtv.protocol

import java.io.ByteArrayOutputStream
import java.nio.ByteBuffer
import java.nio.ByteOrder

object ProtobufWire {

    fun vi(value: Long): ByteArray {
        val out = ByteArrayOutputStream()
        var n = value
        while (true) {
            val b = (n and 0x7FL).toInt()
            n = n ushr 7
            if (n != 0L) {
                out.write(b or 0x80)
            } else {
                out.write(b)
                return out.toByteArray()
            }
        }
    }

    fun fv(fieldNum: Int, value: Long): ByteArray =
        concat(vi(((fieldNum.toLong() shl 3) or 0L)), vi(value))

    fun fv(fieldNum: Int, value: Int): ByteArray = fv(fieldNum, value.toLong())

    fun fb(fieldNum: Int, bytes: ByteArray): ByteArray =
        concat(vi(((fieldNum.toLong() shl 3) or 2L)), vi(bytes.size.toLong()), bytes)

    fun f32(fieldNum: Int, value: Float): ByteArray {
        val raw = ByteBuffer.allocate(4).order(ByteOrder.LITTLE_ENDIAN).putFloat(value).array()
        return concat(vi(((fieldNum.toLong() shl 3) or 5L)), raw)
    }

    fun fieldSint32(fieldNum: Int, value: Int): ByteArray {
        val zz = ((value shl 1) xor (value shr 31)).toLong() and 0xFFFFFFFFL
        return fv(fieldNum, zz)
    }

    fun concat(vararg parts: ByteArray): ByteArray {
        val total = parts.sumOf { it.size }
        val out = ByteArray(total)
        var pos = 0
        for (p in parts) {
            System.arraycopy(p, 0, out, pos, p.size)
            pos += p.size
        }
        return out
    }

    private fun readVi(data: ByteArray, start: Int): Pair<Long, Int> {
        var res = 0L
        var shift = 0
        var i = start
        while (i < data.size) {
            val b = data[i].toInt() and 0xFF
            i++
            res = res or ((b and 0x7F).toLong() shl shift)
            if (b < 0x80) return res to i
            shift += 7
            if (shift > 63) break
        }
        throw IndexOutOfBoundsException("Truncated varint")
    }

    fun pbParse(data: ByteArray): Map<Int, List<Any>> {
        val out = mutableMapOf<Int, MutableList<Any>>()
        var i = 0
        val n = data.size
        while (i < n) {
            val (tag, nextI) = try {
                readVi(data, i)
            } catch (_: IndexOutOfBoundsException) {
                break
            }
            i = nextI
            val fieldNum = (tag ushr 3).toInt()
            val wireType = (tag and 7L).toInt()
            if (fieldNum == 0) break
            val value: Any = when (wireType) {
                0 -> {
                    val (v, ni) = try {
                        readVi(data, i)
                    } catch (_: IndexOutOfBoundsException) {
                        break
                    }
                    i = ni
                    v
                }
                2 -> {
                    val (ln, ni) = try {
                        readVi(data, i)
                    } catch (_: IndexOutOfBoundsException) {
                        break
                    }
                    i = ni
                    val len = ln.toInt()
                    if (len < 0 || i + len > n) break
                    val bytes = data.copyOfRange(i, i + len)
                    i += len
                    bytes
                }
                5 -> {
                    if (i + 4 > n) break
                    val bytes = data.copyOfRange(i, i + 4)
                    i += 4
                    bytes
                }
                1 -> {
                    if (i + 8 > n) break
                    val bytes = data.copyOfRange(i, i + 8)
                    i += 8
                    bytes
                }
                else -> break
            }
            out.getOrPut(fieldNum) { mutableListOf() }.add(value)
        }
        return out
    }

    fun oneLong(fields: Map<Int, List<Any>>, key: Int): Long? =
        fields[key]?.firstOrNull() as? Long

    fun oneInt(fields: Map<Int, List<Any>>, key: Int): Int? =
        (fields[key]?.firstOrNull() as? Long)?.toInt()

    fun oneBytes(fields: Map<Int, List<Any>>, key: Int): ByteArray? =
        fields[key]?.firstOrNull() as? ByteArray
}
