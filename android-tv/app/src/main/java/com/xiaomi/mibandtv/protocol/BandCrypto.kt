package com.xiaomi.mibandtv.protocol

import java.io.ByteArrayOutputStream
import javax.crypto.Cipher
import javax.crypto.Mac
import javax.crypto.spec.IvParameterSpec
import javax.crypto.spec.SecretKeySpec

data class SessionKeys(
    val decKey: ByteArray,
    val encKey: ByteArray,
    val decNonce: ByteArray,
    val encNonce: ByteArray
)

object BandCrypto {

    fun crc16arc(data: ByteArray, offset: Int = 0, length: Int = data.size - offset): Int {
        var crc = 0
        for (idx in offset until offset + length) {
            crc = crc xor (data[idx].toInt() and 0xFF)
            repeat(8) {
                crc = if ((crc and 1) != 0) (crc ushr 1) xor 0xA001 else (crc ushr 1)
            }
        }
        return crc and 0xFFFF
    }

    fun hmacSha256(key: ByteArray, data: ByteArray): ByteArray {
        val mac = Mac.getInstance("HmacSHA256")
        mac.init(SecretKeySpec(key, "HmacSHA256"))
        return mac.doFinal(data)
    }

    fun deriveSessionKeys(authKey: ByteArray, phoneNonce: ByteArray, watchNonce: ByteArray): SessionKeys {
        val hk = hmacSha256(phoneNonce + watchNonce, authKey)
        val label = "miwear-auth".toByteArray(Charsets.UTF_8)
        val out = ByteArrayOutputStream()
        var prev = ByteArray(0)
        var counter = 1
        while (out.size() < 64) {
            prev = hmacSha256(hk, prev + label + byteArrayOf(counter.toByte()))
            out.write(prev)
            counter++
        }
        val buf = out.toByteArray()
        return SessionKeys(
            decKey = buf.copyOfRange(0, 16),
            encKey = buf.copyOfRange(16, 32),
            decNonce = buf.copyOfRange(32, 36),
            encNonce = buf.copyOfRange(36, 40)
        )
    }

    fun aesCtr(key: ByteArray, iv: ByteArray, data: ByteArray): ByteArray {
        val cipher = Cipher.getInstance("AES/CTR/NoPadding")
        cipher.init(Cipher.ENCRYPT_MODE, SecretKeySpec(key, "AES"), IvParameterSpec(iv))
        return cipher.doFinal(data)
    }

    /**
     * Pure RFC 3610 AES-CCM encryption (no AAD), matching Python cryptography AESCCM(key, tag_length=4).
     * nonce must be 12 bytes (L = 15 - 12 = 3), tagLength in {4, 6, 8, 10, 12, 14, 16}.
     */
    fun aesCcmEncrypt(key: ByteArray, nonce: ByteArray, plaintext: ByteArray, tagLength: Int = 4): ByteArray {
        require(nonce.size == 12) { "CCM nonce must be 12 bytes" }
        val l = 15 - nonce.size // 3
        val ecb = Cipher.getInstance("AES/ECB/NoPadding")
        ecb.init(Cipher.ENCRYPT_MODE, SecretKeySpec(key, "AES"))

        // 1. CBC-MAC: B_0
        val b0 = ByteArray(16)
        b0[0] = ((((tagLength - 2) / 2) shl 3) or (l - 1)).toByte()
        System.arraycopy(nonce, 0, b0, 1, 12)
        val msgLen = plaintext.size
        b0[13] = ((msgLen ushr 16) and 0xFF).toByte()
        b0[14] = ((msgLen ushr 8) and 0xFF).toByte()
        b0[15] = (msgLen and 0xFF).toByte()

        var x = ecb.doFinal(b0)
        var off = 0
        while (off < msgLen) {
            val block = ByteArray(16)
            val chunk = minOf(16, msgLen - off)
            for (i in 0 until chunk) {
                block[i] = (plaintext[off + i].toInt() xor x[i].toInt()).toByte()
            }
            for (i in chunk until 16) {
                block[i] = x[i]
            }
            x = ecb.doFinal(block)
            off += 16
        }
        val tag = x.copyOfRange(0, tagLength)

        // 2. CTR encryption
        fun counterBlock(counter: Int): ByteArray {
            val a = ByteArray(16)
            a[0] = (l - 1).toByte()
            System.arraycopy(nonce, 0, a, 1, 12)
            a[13] = ((counter ushr 16) and 0xFF).toByte()
            a[14] = ((counter ushr 8) and 0xFF).toByte()
            a[15] = (counter and 0xFF).toByte()
            return ecb.doFinal(a)
        }

        val s0 = counterBlock(0)
        val out = ByteArray(msgLen + tagLength)
        var ctr = 1
        off = 0
        while (off < msgLen) {
            val si = counterBlock(ctr++)
            val chunk = minOf(16, msgLen - off)
            for (i in 0 until chunk) {
                out[off + i] = (plaintext[off + i].toInt() xor si[i].toInt()).toByte()
            }
            off += 16
        }
        for (i in 0 until tagLength) {
            out[msgLen + i] = (tag[i].toInt() xor s0[i].toInt()).toByte()
        }
        return out
    }

    fun hexToBytes(hex: String): ByteArray {
        val clean = hex.trim().removePrefix("0x").removePrefix("0X")
        val len = clean.length / 2
        val out = ByteArray(len)
        for (i in 0 until len) {
            out[i] = clean.substring(i * 2, i * 2 + 2).toInt(16).toByte()
        }
        return out
    }

    fun bytesToHex(bytes: ByteArray): String =
        bytes.joinToString("") { "%02x".format(it.toInt() and 0xFF) }
}
