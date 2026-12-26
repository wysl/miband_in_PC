package com.xiaomi.mibandtv.cloud

import android.util.Base64
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.security.MessageDigest
import java.security.SecureRandom
import java.util.TreeMap

object XiaomiCrypto {

    private fun b64Encode(data: ByteArray): String =
        Base64.encodeToString(data, Base64.NO_WRAP)

    private fun b64Decode(str: String): ByteArray =
        Base64.decode(str, Base64.DEFAULT)

    fun rc4Crypt(key: ByteArray, data: ByteArray, skip: Int = 1024): ByteArray {
        val s = IntArray(256) { it }
        var j = 0
        for (i in 0 until 256) {
            j = (j + s[i] + (key[i % key.size].toInt() and 0xFF)) and 0xFF
            val tmp = s[i]; s[i] = s[j]; s[j] = tmp
        }
        var i = 0
        j = 0
        repeat(skip) {
            i = (i + 1) and 0xFF
            j = (j + s[i]) and 0xFF
            val tmp = s[i]; s[i] = s[j]; s[j] = tmp
        }
        val out = ByteArray(data.size)
        for (idx in data.indices) {
            i = (i + 1) and 0xFF
            j = (j + s[i]) and 0xFF
            val tmp = s[i]; s[i] = s[j]; s[j] = tmp
            val k = s[(s[i] + s[j]) and 0xFF]
            out[idx] = ((data[idx].toInt() and 0xFF) xor k).toByte()
        }
        return out
    }

    fun generateNonce(): String {
        val randomPart = ByteArray(8).also { SecureRandom().nextBytes(it) }
        val minutes = (System.currentTimeMillis() / 1000L / 60L).toInt()
        val timePart = ByteBuffer.allocate(4).order(ByteOrder.BIG_ENDIAN).putInt(minutes).array()
        return b64Encode(randomPart + timePart)
    }

    fun computeSignedNonce(ssecurity: String, nonce: String): String {
        val md = MessageDigest.getInstance("SHA-256")
        md.update(b64Decode(ssecurity))
        md.update(b64Decode(nonce))
        return b64Encode(md.digest())
    }

    private fun sha1B64(message: String): String {
        val digest = MessageDigest.getInstance("SHA-1").digest(message.toByteArray(Charsets.UTF_8))
        return b64Encode(digest)
    }

    private fun buildSigMessage(method: String, urlPath: String, params: Map<String, String>, signedNonce: String): String {
        val parts = mutableListOf<String>()
        parts.add(method.uppercase())
        parts.add(if (urlPath.startsWith("/")) urlPath else "/$urlPath")
        val sorted = TreeMap(params)
        for ((k, v) in sorted) {
            parts.add("$k=$v")
        }
        parts.add(signedNonce)
        return parts.joinToString("&")
    }

    private fun rc4StreamEncryptValues(keyBytes: ByteArray, sortedEntries: List<Pair<String, String>>): Map<String, String> {
        val allOut = ByteArrayOutputStream()
        val byteLengths = IntArray(sortedEntries.size)
        sortedEntries.forEachIndexed { idx, (_, v) ->
            val b = v.toByteArray(Charsets.UTF_8)
            byteLengths[idx] = b.size
            allOut.write(b)
        }
        val encryptedAll = rc4Crypt(keyBytes, allOut.toByteArray(), skip = 1024)
        val result = LinkedHashMap<String, String>()
        var pos = 0
        sortedEntries.forEachIndexed { idx, (k, _) ->
            val len = byteLengths[idx]
            result[k] = b64Encode(encryptedAll.copyOfRange(pos, pos + len))
            pos += len
        }
        return result
    }

    fun buildEncryptedParams(
        method: String,
        urlPath: String,
        ssecurity: String,
        params: JSONObject?
    ): Map<String, String> {
        val nonce = generateNonce()
        val snonce = computeSignedNonce(ssecurity, nonce)
        val snonceBytes = b64Decode(snonce)

        val rawTree = TreeMap<String, String>()
        if (params != null && params.length() > 0) {
            rawTree["data"] = params.toString()
        }

        val rc4Msg = buildSigMessage(method, urlPath, rawTree, snonce)
        rawTree["rc4_hash__"] = sha1B64(rc4Msg)

        val sortedEntries = rawTree.entries.map { it.key to it.value }
        val encryptedValues = rc4StreamEncryptValues(snonceBytes, sortedEntries)
        val sigMsg = buildSigMessage(method, urlPath, encryptedValues, snonce)
        val signature = sha1B64(sigMsg)

        val result = LinkedHashMap<String, String>()
        result.putAll(encryptedValues)
        result["signature"] = signature
        result["_nonce"] = nonce
        return result
    }

    fun decryptResponse(ssecurity: String, nonce: String, ciphertextB64: String): String {
        val snonce = computeSignedNonce(ssecurity, nonce)
        val key = b64Decode(snonce)
        val decrypted = rc4Crypt(key, b64Decode(ciphertextB64), skip = 1024)
        return String(decrypted, Charsets.UTF_8)
    }
}
