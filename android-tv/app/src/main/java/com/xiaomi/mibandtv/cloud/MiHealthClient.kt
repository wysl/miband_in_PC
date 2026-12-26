package com.xiaomi.mibandtv.cloud

import com.xiaomi.mibandtv.data.AuthToken
import com.xiaomi.mibandtv.data.BandKeyRecord
import com.xiaomi.mibandtv.data.DailySummary
import com.xiaomi.mibandtv.data.HealthStore
import com.xiaomi.mibandtv.data.HrPoint
import com.xiaomi.mibandtv.data.HrZones
import com.xiaomi.mibandtv.data.SleepRecord
import com.xiaomi.mibandtv.data.StorageRepo
import com.xiaomi.mibandtv.data.WeightRecord
import com.xiaomi.mibandtv.data.WorkoutRecord
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.withContext
import okhttp3.FormBody
import okhttp3.OkHttpClient
import okhttp3.Request
import org.json.JSONObject
import java.io.IOException
import java.text.SimpleDateFormat
import java.util.Calendar
import java.util.Date
import java.util.Locale
import java.util.TimeZone
import java.util.concurrent.TimeUnit
import kotlin.math.roundToInt

class MiHealthClient(private val token: AuthToken) {
    private val baseUrl = "https://hlth.io.mi.com"
    private val tz = TimeZone.getTimeZone("Asia/Shanghai")

    private val http = OkHttpClient.Builder()
        .connectTimeout(20, TimeUnit.SECONDS)
        .readTimeout(30, TimeUnit.SECONDS)
        .build()

    private fun dateStr(tsSec: Long): String? {
        if (tsSec <= 0L) return null
        return SimpleDateFormat("yyyy-MM-dd", Locale.US).apply { timeZone = tz }.format(Date(tsSec * 1000L))
    }

    private fun timeStr(tsSec: Long): String {
        if (tsSec <= 0L) return ""
        return SimpleDateFormat("HH:mm", Locale.US).apply { timeZone = tz }.format(Date(tsSec * 1000L))
    }

    suspend fun postEncrypted(path: String, params: JSONObject? = null): JSONObject = withContext(Dispatchers.IO) {
        if (!token.isValid) throw IOException("未登录小米账号")
        val enc = XiaomiCrypto.buildEncryptedParams("POST", path, token.ssecurity, params)
        val nonce = enc["_nonce"]!!
        val form = FormBody.Builder().apply {
            for ((k, v) in enc) add(k, v)
        }.build()

        val req = Request.Builder()
            .url(baseUrl + path)
            .header("User-Agent", "Android-12-3.53.1-vivo-V2284A")
            .header("region_tag", "cn")
            .header("handleparams", "true")
            .header("Cookie", "cUserId=${token.cUserId}; serviceToken=${token.serviceToken}")
            .post(form)
            .build()

        val respBody = http.newCall(req).execute().use { resp ->
            if (resp.code == 401) throw IOException("小米账号登录态已过期 (401)，请重新扫码登录")
            if (!resp.isSuccessful) throw IOException("API 请求失败: $path -> HTTP ${resp.code}")
            resp.body?.string() ?: ""
        }

        val plain = XiaomiCrypto.decryptResponse(token.ssecurity, nonce, respBody)
        val obj = JSONObject(plain)
        val code = obj.optInt("code", 0)
        if (code != 0) {
            throw IOException("API 业务错误 ($code): ${obj.optString("message", "unknown")}")
        }
        obj
    }

    suspend fun fetchBandKeys(): List<BandKeyRecord> {
        val resp = postEncrypted(
            "/app/v1/source/get_source_list",
            JSONObject().apply {
                put("page_size", 50)
                put("status", 1)
            }
        )
        val list = resp.optJSONObject("result")?.optJSONArray("list") ?: return emptyList()
        val out = mutableListOf<BandKeyRecord>()
        for (i in 0 until list.length()) {
            val src = list.optJSONObject(i) ?: continue
            val detailObj = when (val d = src.opt("detail")) {
                is JSONObject -> d
                is String -> runCatching { JSONObject(d) }.getOrNull() ?: JSONObject()
                else -> JSONObject()
            }
            var key = ""
            for (f in listOf("encrypt_key", "encryptKey", "auth_key", "authKey", "token")) {
                val raw = detailObj.optString(f).trim().lowercase().removePrefix("0x")
                if (raw.length == 32) {
                    key = raw
                    break
                }
            }
            val macRaw = detailObj.optString("mac").ifBlank { src.optString("mac") }.trim()
            val mac = if (macRaw.isNotBlank()) StorageRepo.normalizeMac(macRaw) else ""
            val phoneId = detailObj.optString("phone_id").ifBlank { detailObj.optString("virtualAppID") }
            out.add(
                BandKeyRecord(
                    name = src.optString("name", "Xiaomi Smart Band"),
                    model = src.optString("model"),
                    did = src.optString("did").ifBlank { src.optString("identifier") },
                    mac = mac,
                    key = key,
                    phoneId = phoneId
                )
            )
        }
        return out
    }

    private suspend fun fetchFitnessPages(key: String, startTs: Long, endTs: Long, maxPages: Int = 15): List<JSONObject> {
        val items = mutableListOf<JSONObject>()
        var nextKey = ""
        for (page in 0 until maxPages) {
            val params = JSONObject().apply {
                put("start_time", startTs)
                put("end_time", endTs)
                put("key", key)
                put("limit", 2000)
                if (nextKey.isNotEmpty()) put("next_key", nextKey)
            }
            val r = postEncrypted("/app/v1/data/get_fitness_data_by_time", params)
            val res = r.optJSONObject("result") ?: break
            val batch = res.optJSONArray("data_list") ?: break
            if (batch.length() == 0) break
            for (i in 0 until batch.length()) {
                batch.optJSONObject(i)?.let { items.add(it) }
            }
            if (!res.optBoolean("has_more", false)) break
            nextKey = res.optString("next_key")
            if (nextKey.isBlank()) break
        }
        return items
    }

    suspend fun syncCloudToday(existing: HealthStore): HealthStore {
        val cal = Calendar.getInstance(tz)
        val todayStr = dateStr(cal.timeInMillis / 1000L) ?: return existing
        cal.set(Calendar.HOUR_OF_DAY, 0)
        cal.set(Calendar.MINUTE, 0)
        cal.set(Calendar.SECOND, 0)
        cal.set(Calendar.MILLISECOND, 0)
        val today0 = cal.timeInMillis / 1000L
        val endTs = System.currentTimeMillis() / 1000L + 3600L

        val rawHr = runCatching { fetchFitnessPages("heart_rate", today0, endTs, 2) }.getOrDefault(emptyList())
        val rawSpo2 = runCatching { fetchFitnessPages("spo2", today0, endTs, 2) }.getOrDefault(emptyList())
        val rawSteps = runCatching { fetchFitnessPages("steps", today0, endTs, 2) }.getOrDefault(emptyList())
        val rawCal = runCatching { fetchFitnessPages("calories", today0, endTs, 2) }.getOrDefault(emptyList())
        val rawInt = runCatching { fetchFitnessPages("intensity", today0, endTs, 2) }.getOrDefault(emptyList())

        var totSteps = 0
        var totDist = 0
        var totStepCal = 0
        for (it in rawSteps) {
            val v = runCatching { JSONObject(it.optString("value", "{}")) }.getOrNull() ?: continue
            val t = v.optLong("time", it.optLong("time"))
            if (dateStr(t) != todayStr) continue
            totSteps += v.optInt("steps")
            totDist += v.optInt("distance")
            totStepCal += v.optInt("calories")
        }
        var totCal = 0
        for (it in rawCal) {
            val v = runCatching { JSONObject(it.optString("value", "{}")) }.getOrNull() ?: continue
            val t = v.optLong("time", it.optLong("time"))
            if (dateStr(t) == todayStr) totCal += v.optInt("calories")
        }
        val spo2Pairs = mutableListOf<Pair<Long, Int>>()
        for (it in rawSpo2) {
            val v = runCatching { JSONObject(it.optString("value", "{}")) }.getOrNull() ?: continue
            val t = v.optLong("time", it.optLong("time"))
            val sVal = v.optInt("spo2", -1)
            if (dateStr(t) == todayStr && sVal in 70..100) spo2Pairs.add(t to sVal)
        }
        spo2Pairs.sortBy { it.first }

        val hrPairs = mutableListOf<Pair<Long, Int>>()
        for (it in rawHr) {
            val v = runCatching { JSONObject(it.optString("value", "{}")) }.getOrNull() ?: continue
            val t = v.optLong("time", it.optLong("time"))
            val bpm = v.optInt("bpm", v.optInt("heart_rate", -1))
            if (dateStr(t) == todayStr && bpm in 25..240) hrPairs.add(t to bpm)
        }
        hrPairs.sortBy { it.first }
        val intMins = rawInt.count { dateStr(it.optLong("time")) == todayStr }

        val existingRow = existing.daily.firstOrNull { it.date == todayStr }
        val updatedRow = DailySummary(
            date = todayStr,
            origin = "cloud",
            steps = if (totSteps > 0) totSteps else existingRow?.steps,
            distance = if (totDist > 0) totDist else existingRow?.distance,
            activeCalories = when {
                totCal > 0 -> totCal
                totStepCal > 0 -> totStepCal
                else -> existingRow?.activeCalories
            },
            calories = if (totCal > 0) totCal else existingRow?.calories,
            hrResting = existingRow?.hrResting,
            hrAvg = if (hrPairs.isNotEmpty()) hrPairs.map { it.second }.average().roundToInt() else existingRow?.hrAvg,
            hrMin = hrPairs.minOfOrNull { it.second } ?: existingRow?.hrMin,
            hrMax = hrPairs.maxOfOrNull { it.second } ?: existingRow?.hrMax,
            hrZones = existingRow?.hrZones,
            spo2Avg = if (spo2Pairs.isNotEmpty()) spo2Pairs.map { it.second }.average().roundToInt() else existingRow?.spo2Avg,
            spo2Min = spo2Pairs.minOfOrNull { it.second } ?: existingRow?.spo2Min,
            spo2Max = spo2Pairs.maxOfOrNull { it.second } ?: existingRow?.spo2Max,
            spo2Latest = spo2Pairs.lastOrNull()?.second ?: existingRow?.spo2Latest,
            spo2LatestTime = spo2Pairs.lastOrNull()?.let { timeStr(it.first) } ?: existingRow?.spo2LatestTime,
            intensityMin = if (intMins > 0) intMins else existingRow?.intensityMin,
            trainingLoadDay = existingRow?.trainingLoadDay,
            trainingLoadWeek = existingRow?.trainingLoadWeek,
            vitalityCurrent = existingRow?.vitalityCurrent
        )

        val newDaily = existing.daily.filterNot { it.date == todayStr } + updatedRow
        val hrSeries = if (hrPairs.isNotEmpty()) {
            hrPairs.takeLast(60).map { HrPoint(timeStr(it.first), it.second, it.first) }
        } else existing.cloudHrSeries

        return existing.copy(
            daily = newDaily.sortedBy { it.date },
            cloudHrSeries = hrSeries,
            updatedAt = System.currentTimeMillis() / 1000L
        )
    }

    suspend fun syncCloudHealth(existing: HealthStore, days: Int = 30, sleepDays: Int = 7): HealthStore {
        val nowSec = System.currentTimeMillis() / 1000L
        val endTs = nowSec + 3600L
        val startTs = nowSec - days * 86400L
        val sleepStartTs = nowSec - sleepDays * 86400L
        val hrStartTs = nowSec - 7 * 86400L
        val weightStartTs = nowSec - 60 * 86400L
        val todayStr = dateStr(nowSec) ?: ""

        // Daily map builder
        val stepsMap = mutableMapOf<String, Int>()
        val distMap = mutableMapOf<String, Int>()
        val stepCalMap = mutableMapOf<String, Int>()
        val calMap = mutableMapOf<String, Int>()
        val hrRestMap = mutableMapOf<String, Int>()
        val spo2Map = mutableMapOf<String, MutableList<Pair<Long, Int>>>()
        val intMap = mutableMapOf<String, Int>()
        val hrMap = mutableMapOf<String, MutableList<Int>>()
        val todayHrPairs = mutableListOf<Pair<Long, Int>>()
        val dates = mutableSetOf<String>()

        // 1. Sleep
        val sleepList = mutableListOf<SleepRecord>()
        runCatching {
            for (it in fetchFitnessPages("sleep", sleepStartTs, endTs, 5)) {
                val v = runCatching { JSONObject(it.optString("value", "{}")) }.getOrNull() ?: continue
                val bed = v.optLong("bedtime")
                val wake = v.optLong("wake_up_time", it.optLong("time"))
                var dur = v.optInt("duration", v.optInt("total_duration"))
                val deep = if (v.has("sleep_deep_duration")) v.optInt("sleep_deep_duration") else null
                val light = if (v.has("sleep_light_duration")) v.optInt("sleep_light_duration") else null
                val rem = if (v.has("sleep_rem_duration")) v.optInt("sleep_rem_duration") else null
                val awake = if (v.has("sleep_awake_duration")) v.optInt("sleep_awake_duration") else null
                if (dur <= 0) dur = (deep ?: 0) + (light ?: 0) + (rem ?: 0)
                if (dur <= 0) continue
                val start = if (bed > 0) bed else wake - dur * 60L
                val end = if (wake > 0) wake else bed + dur * 60L
                sleepList.add(
                    SleepRecord(
                        start = start,
                        end = end,
                        total = dur,
                        deep = deep,
                        light = light,
                        rem = rem,
                        awake = awake,
                        quality = if (v.has("sleep_score")) v.optInt("sleep_score") else null,
                        avgHr = if (v.has("avg_hr")) v.optInt("avg_hr") else null,
                        avgSpo2 = if (v.has("avg_spo2")) v.optInt("avg_spo2") else null,
                        date = dateStr(end) ?: "",
                        origin = "cloud"
                    )
                )
            }
        }

        // 2. Resting HR
        runCatching {
            for (it in fetchFitnessPages("resting_heart_rate", startTs, endTs, 3)) {
                val v = runCatching { JSONObject(it.optString("value", "{}")) }.getOrNull() ?: continue
                val t = v.optLong("date_time", it.optLong("time"))
                val bpm = v.optInt("bpm")
                val d = dateStr(t) ?: continue
                if (bpm > 0) {
                    dates.add(d)
                    hrRestMap[d] = bpm
                }
            }
        }

        // 3. Steps
        runCatching {
            for (it in fetchFitnessPages("steps", startTs, endTs, 20)) {
                val v = runCatching { JSONObject(it.optString("value", "{}")) }.getOrNull() ?: continue
                val t = v.optLong("time", it.optLong("time"))
                val d = dateStr(t) ?: continue
                dates.add(d)
                stepsMap[d] = (stepsMap[d] ?: 0) + v.optInt("steps")
                distMap[d] = (distMap[d] ?: 0) + v.optInt("distance")
                stepCalMap[d] = (stepCalMap[d] ?: 0) + v.optInt("calories")
            }
        }

        // 4. Calories
        runCatching {
            for (it in fetchFitnessPages("calories", startTs, endTs, 20)) {
                val v = runCatching { JSONObject(it.optString("value", "{}")) }.getOrNull() ?: continue
                val t = v.optLong("time", it.optLong("time"))
                val d = dateStr(t) ?: continue
                dates.add(d)
                calMap[d] = (calMap[d] ?: 0) + v.optInt("calories")
            }
        }

        // 5. SpO2
        runCatching {
            for (it in fetchFitnessPages("spo2", startTs, endTs, 12)) {
                val v = runCatching { JSONObject(it.optString("value", "{}")) }.getOrNull() ?: continue
                val t = v.optLong("time", it.optLong("time"))
                val sVal = v.optInt("spo2", -1)
                val d = dateStr(t) ?: continue
                if (sVal in 70..100) {
                    dates.add(d)
                    spo2Map.getOrPut(d) { mutableListOf() }.add(t to sVal)
                }
            }
        }

        // 6. Intensity
        runCatching {
            for (it in fetchFitnessPages("intensity", startTs, endTs, 8)) {
                val d = dateStr(it.optLong("time")) ?: continue
                dates.add(d)
                intMap[d] = (intMap[d] ?: 0) + 1
            }
        }

        // 7. Heart rate (7 days)
        runCatching {
            for (it in fetchFitnessPages("heart_rate", hrStartTs, endTs, 12)) {
                val v = runCatching { JSONObject(it.optString("value", "{}")) }.getOrNull() ?: continue
                val t = v.optLong("time", it.optLong("time"))
                val bpm = v.optInt("bpm", v.optInt("heart_rate", -1))
                val d = dateStr(t) ?: continue
                if (bpm in 25..240) {
                    dates.add(d)
                    hrMap.getOrPut(d) { mutableListOf() }.add(bpm)
                    if (d == todayStr) todayHrPairs.add(t to bpm)
                }
            }
        }
        todayHrPairs.sortBy { it.first }

        // 8. Weight
        val weightByDay = mutableMapOf<String, WeightRecord>()
        runCatching {
            for (it in fetchFitnessPages("weight", weightStartTs, endTs, 3)) {
                val v = runCatching { JSONObject(it.optString("value", "{}")) }.getOrNull() ?: continue
                val t = v.optLong("time", it.optLong("time"))
                if (!v.has("weight")) continue
                val wVal = v.optDouble("weight")
                val d = dateStr(t) ?: continue
                val bmi = if (v.has("bmi")) v.optDouble("bmi") else null
                val prev = weightByDay[d]
                if (prev == null || t >= prev.ts) {
                    weightByDay[d] = WeightRecord(d, (wVal * 100).roundToInt() / 100.0, bmi?.let { (it * 10).roundToInt() / 10.0 }, t)
                }
            }
        }

        // 9. Recent 30d workouts
        val incomingWorkouts = runCatching { fetchSportRecords(startTs, endTs, 0L) }.getOrDefault(emptyList())
        val mergedWorkouts = mergeWorkouts(existing.workouts, incomingWorkouts)

        val dailyList = dates.sorted().map { d ->
            val sp = spo2Map[d]?.sortedBy { it.first }
            val hrs = hrMap[d]
            val zones = hrs?.let { list ->
                var wu = 0; var fb = 0; var ae = 0; var an = 0; var ex = 0
                for (b in list) {
                    when {
                        b >= 170 -> ex++
                        b >= 152 -> an++
                        b >= 133 -> ae++
                        b >= 114 -> fb++
                        b >= 95 -> wu++
                    }
                }
                HrZones(wu, fb, ae, an, ex).takeIf { it.total > 0 }
            }
            val c1 = calMap[d] ?: 0
            val c2 = stepCalMap[d] ?: 0
            DailySummary(
                date = d,
                origin = "cloud",
                steps = stepsMap[d],
                distance = distMap[d],
                activeCalories = maxOf(c1, c2).takeIf { it > 0 },
                calories = c1.takeIf { it > 0 },
                hrResting = hrRestMap[d],
                hrAvg = hrs?.takeIf { it.isNotEmpty() }?.average()?.roundToInt(),
                hrMin = hrs?.minOrNull(),
                hrMax = hrs?.maxOrNull(),
                hrZones = zones,
                spo2Avg = sp?.takeIf { it.isNotEmpty() }?.map { it.second }?.average()?.roundToInt(),
                spo2Min = sp?.minOfOrNull { it.second },
                spo2Max = sp?.maxOfOrNull { it.second },
                spo2Latest = sp?.lastOrNull()?.second,
                spo2LatestTime = sp?.lastOrNull()?.let { timeStr(it.first) },
                intensityMin = intMap[d]
            )
        }

        val hrSeries = todayHrPairs.takeLast(60).map { HrPoint(timeStr(it.first), it.second, it.first) }

        return HealthStore(
            daily = dailyList.ifEmpty { existing.daily },
            sleep = sleepList.sortedByDescending { it.end }.ifEmpty { existing.sleep },
            weight = weightByDay.values.sortedBy { it.date }.ifEmpty { existing.weight },
            workouts = mergedWorkouts,
            cloudHrSeries = hrSeries.ifEmpty { existing.cloudHrSeries },
            updatedAt = System.currentTimeMillis() / 1000L
        )
    }

    suspend fun syncWorkouts(existing: HealthStore, scope: String): Pair<HealthStore, Int> {
        val cal = Calendar.getInstance(tz)
        val nowSec = System.currentTimeMillis() / 1000L
        val endTs = nowSec + 3600L
        val year = cal.get(Calendar.YEAR)
        val month = cal.get(Calendar.MONTH)

        val yearStart = Calendar.getInstance(tz).apply { set(year, Calendar.JANUARY, 1, 0, 0, 0); set(Calendar.MILLISECOND, 0) }.timeInMillis / 1000L
        val monthStart = Calendar.getInstance(tz).apply { set(year, month, 1, 0, 0, 0); set(Calendar.MILLISECOND, 0) }.timeInMillis / 1000L
        val pastStart = Calendar.getInstance(tz).apply { set(2020, Calendar.JANUARY, 1, 0, 0, 0); set(Calendar.MILLISECOND, 0) }.timeInMillis / 1000L

        val (sTs, eTs, delayMs) = when (scope) {
            "year" -> Triple(yearStart, endTs, 350L)
            "past" -> Triple(pastStart, yearStart - 1, 600L)
            else -> Triple(monthStart, endTs, 0L)
        }
        val fetched = fetchSportRecords(sTs, eTs, delayMs)
        val merged = mergeWorkouts(existing.workouts, fetched)
        val updated = existing.copy(workouts = merged, updatedAt = nowSec)
        return updated to fetched.size
    }

    private suspend fun fetchSportRecords(startTs: Long, endTs: Long, delayMs: Long): List<WorkoutRecord> {
        val seen = mutableSetOf<String>()
        val out = mutableListOf<WorkoutRecord>()
        val chunkSpan = 90L * 86400L
        var curEnd = endTs
        var reqIdx = 0

        while (curEnd > startTs) {
            val curStart = maxOf(startTs, curEnd - chunkSpan)
            var nextKey = ""
            for (page in 0 until 8) {
                if (reqIdx > 0 && delayMs > 0) delay(delayMs)
                reqIdx++
                val params = JSONObject().apply {
                    put("start_time", curStart)
                    put("end_time", curEnd)
                    put("limit", 50)
                    if (nextKey.isNotEmpty()) put("next_key", nextKey)
                }
                val res = postEncrypted("/app/v1/data/get_sport_records_by_time", params)
                val data = res.optJSONObject("result") ?: res.optJSONObject("data") ?: break
                val recs = data.optJSONArray("sport_records") ?: break
                for (i in 0 until recs.length()) {
                    val rec = recs.optJSONObject(i) ?: continue
                    val v = runCatching { JSONObject(rec.optString("value", "{}")) }.getOrNull() ?: JSONObject()
                    val st = v.optLong("start_time", rec.optLong("time"))
                    if (st <= 0 || st < startTs || st > endTs) continue
                    val key = rec.optString("key").ifBlank { v.optString("sport_type", "sport") }
                    val id = "${st}_$key"
                    if (!seen.add(id)) continue
                    val dur = v.optInt("duration")
                    val et = v.optLong("end_time", st + dur)
                    val dStr = dateStr(st) ?: continue
                    val zones = HrZones(
                        warmUp = v.optInt("hrm_warm_up_duration"),
                        fatBurn = v.optInt("hrm_fat_burning_duration"),
                        aerobic = v.optInt("hrm_aerobic_duration"),
                        anaerobic = v.optInt("hrm_anaerobic_duration"),
                        extreme = v.optInt("hrm_extreme_duration")
                    ).takeIf { it.total > 0 }
                    out.add(
                        WorkoutRecord(
                            id = id,
                            key = key,
                            category = rec.optString("category", key),
                            startTime = st,
                            endTime = et,
                            date = dStr,
                            month = dStr.take(7),
                            startStr = timeStr(st),
                            endStr = timeStr(et),
                            duration = dur,
                            calories = v.optInt("calories"),
                            distance = v.optInt("distance"),
                            steps = v.optInt("steps"),
                            avgHr = v.optInt("avg_hrm").takeIf { it > 0 },
                            maxHr = v.optInt("max_hrm").takeIf { it > 0 },
                            avgPace = v.optInt("avg_pace").takeIf { it > 0 },
                            avgSpeed = if (v.has("avg_speed")) v.optDouble("avg_speed") else null,
                            skipCount = v.optInt("skip_count").takeIf { it > 0 },
                            trainLoad = v.optInt("train_load").takeIf { it > 0 },
                            hrZones = zones
                        )
                    )
                }
                if (!data.optBoolean("has_more", false)) break
                nextKey = data.optString("next_key")
                if (nextKey.isBlank()) break
            }
            curEnd = curStart
        }
        return out.sortedByDescending { it.startTime }
    }

    private fun mergeWorkouts(existing: List<WorkoutRecord>, incoming: List<WorkoutRecord>): List<WorkoutRecord> {
        val map = LinkedHashMap<String, WorkoutRecord>()
        for (w in existing) map[w.id] = w
        for (w in incoming) map[w.id] = w
        return map.values.sortedByDescending { it.startTime }
    }
}
