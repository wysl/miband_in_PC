package com.xiaomi.mibandtv.cloud

import com.xiaomi.mibandtv.data.AuthToken
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.withContext
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.OkHttpClient
import okhttp3.Request
import org.json.JSONObject
import java.io.IOException
import java.util.concurrent.TimeUnit

class XiaomiAuth {
    private val loginUa =
        "Dalvik/2.1.0 (Linux; U; Android 12; V2284A Build/ab8c0d1.1) " +
            "APP/mi.health APPV/353001 MK/VjIyODRB SDKV/5.3.0.release.68 CPN/com.mi.health PassportSDK/"

    private val client = OkHttpClient.Builder()
        .connectTimeout(20, TimeUnit.SECONDS)
        .readTimeout(65, TimeUnit.SECONDS)
        .followRedirects(false)
        .build()

    private val imgClient = OkHttpClient.Builder()
        .connectTimeout(15, TimeUnit.SECONDS)
        .readTimeout(20, TimeUnit.SECONDS)
        .followRedirects(true)
        .build()

    private fun parseMiJson(text: String): JSONObject {
        val body = text.removePrefix("&&&START&&&").trim()
        return JSONObject(body)
    }

    suspend fun loginQr(
        onQrReady: suspend (qrPngBytes: ByteArray, loginUrl: String) -> Unit,
        maxWaitSec: Int = 240
    ): AuthToken = withContext(Dispatchers.IO) {
        val url = "https://account.xiaomi.com/longPolling/loginUrl".toHttpUrl().newBuilder()
            .addQueryParameter("_qrsize", "480")
            .addQueryParameter("qs", "%3Fsid%3Dmiothealth%26_json%3Dtrue")
            .addQueryParameter("callback", "https://sts-hlth.io.mi.com/healthapp/sts")
            .addQueryParameter("_hasLogo", "false")
            .addQueryParameter("sid", "miothealth")
            .addQueryParameter("serviceParam", "")
            .addQueryParameter("_locale", "zh_CN")
            .addQueryParameter("_dc", System.currentTimeMillis().toString())
            .build()

        val qrReq = Request.Builder()
            .url(url)
            .header("User-Agent", loginUa)
            .get()
            .build()

        val qrJson = client.newCall(qrReq).execute().use { resp ->
            if (!resp.isSuccessful) throw IOException("获取二维码失败: HTTP ${resp.code}")
            parseMiJson(resp.body?.string() ?: "")
        }

        val qrImageUrl = qrJson.optString("qr")
        val loginUrl = qrJson.optString("loginUrl")
        val lpUrl = qrJson.optString("lp")
        val timeoutSec = minOf(qrJson.optInt("timeout", maxWaitSec), maxWaitSec)

        if (qrImageUrl.isBlank() || lpUrl.isBlank()) {
            throw IOException("小米返回二维码信息不完整")
        }

        val pngBytes = imgClient.newCall(Request.Builder().url(qrImageUrl).get().build()).execute().use { resp ->
            if (!resp.isSuccessful) throw IOException("下载二维码图片失败: HTTP ${resp.code}")
            resp.body?.bytes() ?: throw IOException("二维码图片为空")
        }

        onQrReady(pngBytes, loginUrl)

        val deadline = System.currentTimeMillis() + timeoutSec * 1000L
        var loginData: JSONObject? = null
        while (System.currentTimeMillis() < deadline) {
            try {
                val pollReq = Request.Builder()
                    .url(lpUrl)
                    .header("User-Agent", loginUa)
                    .get()
                    .build()
                client.newCall(pollReq).execute().use { resp ->
                    if (resp.code == 200) {
                        val txt = resp.body?.string() ?: ""
                        if (txt.isNotBlank()) {
                            loginData = parseMiJson(txt)
                        }
                    }
                }
                if (loginData != null) break
            } catch (_: java.net.SocketTimeoutException) {
                continue
            } catch (_: IOException) {
                delay(2000)
            }
        }

        val data = loginData ?: throw IOException("二维码已超时，请重新点击扫码登录")
        val ssecurity = data.optString("ssecurity")
        val userId = data.opt("userId")?.toString() ?: ""
        val passToken = data.optString("passToken")
        val cUserId = data.optString("cUserId")
        val location = data.optString("location")

        if (ssecurity.isBlank() || location.isBlank()) {
            throw IOException("登录响应缺少凭证字段")
        }

        val serviceToken = extractServiceToken(location)
        AuthToken(
            userId = userId,
            cUserId = cUserId,
            ssecurity = ssecurity,
            serviceToken = serviceToken,
            passToken = passToken
        )
    }

    private fun extractServiceToken(location: String): String {
        val req = Request.Builder()
            .url(location)
            .header("User-Agent", loginUa)
            .get()
            .build()
        client.newCall(req).execute().use { resp ->
            for (cookie in resp.headers("Set-Cookie")) {
                val m = Regex("serviceToken=([^;]+)").find(cookie)
                if (m != null) return m.groupValues[1]
            }
            val locHeader = resp.header("Location") ?: location
            val m2 = Regex("[?&]serviceToken=([^&]+)").find(locHeader)
            if (m2 != null) return m2.groupValues[1]
        }
        throw IOException("未能从登录跳转提取 serviceToken")
    }
}
