package com.xiaomi.mibandtv.data

import android.content.Context
import org.json.JSONArray
import org.json.JSONObject
import java.io.File

class StorageRepo(context: Context) {
    private val rootDir = File(context.filesDir, "miband_state").apply { mkdirs() }
    private val tokenFile = File(rootDir, "token.json")
    private val keysFile = File(rootDir, "band_key.json")
    private val settingsFile = File(rootDir, "settings.json")
    private val healthFile = File(rootDir, "health.json")

    @Synchronized
    fun loadToken(): AuthToken? {
        if (!tokenFile.exists()) return null
        return runCatching {
            val o = JSONObject(tokenFile.readText())
            val tok = AuthToken(
                userId = o.optString("user_id"),
                cUserId = o.optString("c_user_id"),
                ssecurity = o.optString("ssecurity"),
                serviceToken = o.optString("service_token"),
                passToken = o.optString("pass_token")
            )
            if (tok.isValid) tok else null
        }.getOrNull()
    }

    @Synchronized
    fun saveToken(token: AuthToken) {
        val o = JSONObject().apply {
            put("user_id", token.userId)
            put("c_user_id", token.cUserId)
            put("ssecurity", token.ssecurity)
            put("service_token", token.serviceToken)
            put("pass_token", token.passToken)
        }
        tokenFile.writeText(o.toString(2))
    }

    @Synchronized
    fun clearToken() {
        if (tokenFile.exists()) tokenFile.delete()
    }

    @Synchronized
    fun loadBandKeys(): List<BandKeyRecord> {
        if (!keysFile.exists()) return emptyList()
        return runCatching {
            val arr = JSONArray(keysFile.readText())
            List(arr.length()) { i ->
                val o = arr.getJSONObject(i)
                BandKeyRecord(
                    name = o.optString("name", "Xiaomi Smart Band"),
                    model = o.optString("model"),
                    did = o.optString("did"),
                    mac = o.optString("mac"),
                    key = o.optString("key"),
                    phoneId = o.optString("phone_id")
                )
            }
        }.getOrDefault(emptyList())
    }

    @Synchronized
    fun saveBandKeys(records: List<BandKeyRecord>) {
        val arr = JSONArray()
        for (r in records) {
            arr.put(JSONObject().apply {
                put("name", r.name)
                put("model", r.model)
                put("did", r.did)
                put("mac", r.mac)
                put("key", r.key)
                put("phone_id", r.phoneId)
            })
        }
        keysFile.writeText(arr.toString(2))
    }

    fun pickBestBandKey(targetMac: String? = null): BandKeyRecord? {
        val list = loadBandKeys().filter { it.key.trim().length == 32 }
        if (list.isEmpty()) return null
        if (!targetMac.isNullOrBlank()) {
            val norm = normalizeMac(targetMac)
            list.firstOrNull { normalizeMac(it.mac) == norm }?.let { return it }
        }
        return list.firstOrNull { it.model.startsWith("miwear") } ?: list.first()
    }

    @Synchronized
    fun loadSettings(): AppSettings {
        if (!settingsFile.exists()) return AppSettings()
        return runCatching {
            val o = JSONObject(settingsFile.readText())
            AppSettings(
                stepGoal = o.optInt("stepGoal", 8000).coerceIn(1000, 100000),
                transport = o.optString("transport", "auto"),
                autoSyncTime = o.optBoolean("autoSyncTime", true),
                autoReconnect = o.optBoolean("autoReconnect", true),
                overlayEnabled = o.optBoolean("overlayEnabled", false),
                overlayPosition = o.optString("overlayPosition", "top_right"),
                overlayTheme = o.optString("overlayTheme", "dark"),
                heroTheme = o.optString("heroTheme", "gold"),
                bandAddress = o.optString("bandAddress", "")
            )
        }.getOrDefault(AppSettings())
    }

    @Synchronized
    fun saveSettings(s: AppSettings) {
        val o = JSONObject().apply {
            put("stepGoal", s.stepGoal)
            put("transport", s.transport)
            put("autoSyncTime", s.autoSyncTime)
            put("autoReconnect", s.autoReconnect)
            put("overlayEnabled", s.overlayEnabled)
            put("overlayPosition", s.overlayPosition)
            put("overlayTheme", s.overlayTheme)
            put("heroTheme", s.heroTheme)
            put("bandAddress", s.bandAddress)
        }
        settingsFile.writeText(o.toString(2))
    }

    @Synchronized
    fun loadHealth(): HealthStore {
        if (!healthFile.exists()) return HealthStore()
        return runCatching {
            val o = JSONObject(healthFile.readText())
            val dailyArr = o.optJSONArray("daily") ?: JSONArray()
            val daily = List(dailyArr.length()) { i ->
                val d = dailyArr.getJSONObject(i)
                val zObj = d.optJSONObject("hrZones")
                DailySummary(
                    date = d.optString("date"),
                    origin = d.optString("origin", "cloud"),
                    steps = d.optIntOrNull("steps"),
                    distance = d.optIntOrNull("distance"),
                    activeCalories = d.optIntOrNull("activeCalories"),
                    calories = d.optIntOrNull("calories"),
                    hrResting = d.optIntOrNull("hrResting"),
                    hrAvg = d.optIntOrNull("hrAvg"),
                    hrMin = d.optIntOrNull("hrMin"),
                    hrMax = d.optIntOrNull("hrMax"),
                    hrZones = zObj?.let {
                        HrZones(
                            it.optInt("warmUp"),
                            it.optInt("fatBurn"),
                            it.optInt("aerobic"),
                            it.optInt("anaerobic"),
                            it.optInt("extreme")
                        )
                    },
                    spo2Avg = d.optIntOrNull("spo2Avg"),
                    spo2Min = d.optIntOrNull("spo2Min"),
                    spo2Max = d.optIntOrNull("spo2Max"),
                    spo2Latest = d.optIntOrNull("spo2Latest"),
                    spo2LatestTime = d.optString("spo2LatestTime").ifBlank { null },
                    intensityMin = d.optIntOrNull("intensityMin"),
                    trainingLoadDay = d.optIntOrNull("trainingLoadDay"),
                    trainingLoadWeek = d.optIntOrNull("trainingLoadWeek"),
                    vitalityCurrent = d.optIntOrNull("vitalityCurrent")
                )
            }
            val sleepArr = o.optJSONArray("sleep") ?: JSONArray()
            val sleep = List(sleepArr.length()) { i ->
                val s = sleepArr.getJSONObject(i)
                SleepRecord(
                    start = s.optLong("start"),
                    end = s.optLong("end"),
                    total = s.optInt("total"),
                    deep = s.optIntOrNull("deep"),
                    light = s.optIntOrNull("light"),
                    rem = s.optIntOrNull("rem"),
                    awake = s.optIntOrNull("awake"),
                    quality = s.optIntOrNull("quality"),
                    avgHr = s.optIntOrNull("avgHr"),
                    avgSpo2 = s.optIntOrNull("avgSpo2"),
                    date = s.optString("date"),
                    origin = s.optString("origin", "cloud")
                )
            }
            val weightArr = o.optJSONArray("weight") ?: JSONArray()
            val weight = List(weightArr.length()) { i ->
                val w = weightArr.getJSONObject(i)
                WeightRecord(
                    date = w.optString("date"),
                    weight = w.optDouble("weight"),
                    bmi = if (w.has("bmi") && !w.isNull("bmi")) w.optDouble("bmi") else null,
                    ts = w.optLong("ts")
                )
            }
            val woArr = o.optJSONArray("workouts") ?: JSONArray()
            val workouts = List(woArr.length()) { i ->
                val w = woArr.getJSONObject(i)
                val zObj = w.optJSONObject("hrZones")
                WorkoutRecord(
                    id = w.optString("id"),
                    key = w.optString("key"),
                    category = w.optString("category"),
                    startTime = w.optLong("startTime"),
                    endTime = w.optLong("endTime"),
                    date = w.optString("date"),
                    month = w.optString("month"),
                    startStr = w.optString("startStr"),
                    endStr = w.optString("endStr"),
                    duration = w.optInt("duration"),
                    calories = w.optInt("calories"),
                    distance = w.optInt("distance"),
                    steps = w.optInt("steps"),
                    avgHr = w.optIntOrNull("avgHr"),
                    maxHr = w.optIntOrNull("maxHr"),
                    avgPace = w.optIntOrNull("avgPace"),
                    avgSpeed = if (w.has("avgSpeed") && !w.isNull("avgSpeed")) w.optDouble("avgSpeed") else null,
                    skipCount = w.optIntOrNull("skipCount"),
                    trainLoad = w.optIntOrNull("trainLoad"),
                    hrZones = zObj?.let {
                        HrZones(
                            it.optInt("warmUp"),
                            it.optInt("fatBurn"),
                            it.optInt("aerobic"),
                            it.optInt("anaerobic"),
                            it.optInt("extreme")
                        )
                    }
                )
            }
            val hrArr = o.optJSONArray("cloudHrSeries") ?: JSONArray()
            val hrSeries = List(hrArr.length()) { i ->
                val p = hrArr.getJSONObject(i)
                HrPoint(p.optString("t"), p.optInt("v"), p.optLong("ts"))
            }
            HealthStore(
                daily = daily,
                sleep = sleep,
                weight = weight,
                workouts = workouts,
                cloudHrSeries = hrSeries,
                updatedAt = o.optLong("updatedAt")
            )
        }.getOrDefault(HealthStore())
    }

    @Synchronized
    fun saveHealth(store: HealthStore) {
        val o = JSONObject().apply {
            put("updatedAt", store.updatedAt)
            put("daily", JSONArray().apply {
                for (d in store.daily) {
                    put(JSONObject().apply {
                        put("date", d.date)
                        put("origin", d.origin)
                        d.steps?.let { put("steps", it) }
                        d.distance?.let { put("distance", it) }
                        d.activeCalories?.let { put("activeCalories", it) }
                        d.calories?.let { put("calories", it) }
                        d.hrResting?.let { put("hrResting", it) }
                        d.hrAvg?.let { put("hrAvg", it) }
                        d.hrMin?.let { put("hrMin", it) }
                        d.hrMax?.let { put("hrMax", it) }
                        d.hrZones?.let { z ->
                            put("hrZones", JSONObject().apply {
                                put("warmUp", z.warmUp)
                                put("fatBurn", z.fatBurn)
                                put("aerobic", z.aerobic)
                                put("anaerobic", z.anaerobic)
                                put("extreme", z.extreme)
                            })
                        }
                        d.spo2Avg?.let { put("spo2Avg", it) }
                        d.spo2Min?.let { put("spo2Min", it) }
                        d.spo2Max?.let { put("spo2Max", it) }
                        d.spo2Latest?.let { put("spo2Latest", it) }
                        d.spo2LatestTime?.let { put("spo2LatestTime", it) }
                        d.intensityMin?.let { put("intensityMin", it) }
                        d.trainingLoadDay?.let { put("trainingLoadDay", it) }
                        d.trainingLoadWeek?.let { put("trainingLoadWeek", it) }
                        d.vitalityCurrent?.let { put("vitalityCurrent", it) }
                    })
                }
            })
            put("sleep", JSONArray().apply {
                for (s in store.sleep) {
                    put(JSONObject().apply {
                        put("start", s.start)
                        put("end", s.end)
                        put("total", s.total)
                        s.deep?.let { put("deep", it) }
                        s.light?.let { put("light", it) }
                        s.rem?.let { put("rem", it) }
                        s.awake?.let { put("awake", it) }
                        s.quality?.let { put("quality", it) }
                        s.avgHr?.let { put("avgHr", it) }
                        s.avgSpo2?.let { put("avgSpo2", it) }
                        put("date", s.date)
                        put("origin", s.origin)
                    })
                }
            })
            put("weight", JSONArray().apply {
                for (w in store.weight) {
                    put(JSONObject().apply {
                        put("date", w.date)
                        put("weight", w.weight)
                        w.bmi?.let { put("bmi", it) }
                        put("ts", w.ts)
                    })
                }
            })
            put("workouts", JSONArray().apply {
                for (w in store.workouts) {
                    put(JSONObject().apply {
                        put("id", w.id)
                        put("key", w.key)
                        put("category", w.category)
                        put("startTime", w.startTime)
                        put("endTime", w.endTime)
                        put("date", w.date)
                        put("month", w.month)
                        put("startStr", w.startStr)
                        put("endStr", w.endStr)
                        put("duration", w.duration)
                        put("calories", w.calories)
                        put("distance", w.distance)
                        put("steps", w.steps)
                        w.avgHr?.let { put("avgHr", it) }
                        w.maxHr?.let { put("maxHr", it) }
                        w.avgPace?.let { put("avgPace", it) }
                        w.avgSpeed?.let { put("avgSpeed", it) }
                        w.skipCount?.let { put("skipCount", it) }
                        w.trainLoad?.let { put("trainLoad", it) }
                        w.hrZones?.let { z ->
                            put("hrZones", JSONObject().apply {
                                put("warmUp", z.warmUp)
                                put("fatBurn", z.fatBurn)
                                put("aerobic", z.aerobic)
                                put("anaerobic", z.anaerobic)
                                put("extreme", z.extreme)
                            })
                        }
                    })
                }
            })
            put("cloudHrSeries", JSONArray().apply {
                for (p in store.cloudHrSeries) {
                    put(JSONObject().apply {
                        put("t", p.time)
                        put("v", p.bpm)
                        put("ts", p.ts)
                    })
                }
            })
        }
        healthFile.writeText(o.toString())
    }

    private fun JSONObject.optIntOrNull(key: String): Int? =
        if (has(key) && !isNull(key)) optInt(key) else null

    companion object {
        fun normalizeMac(raw: String): String {
            val clean = raw.trim().replace("-", "").replace(":", "").uppercase()
            if (clean.length == 12 && clean.all { it in "0123456789ABCDEF" }) {
                return clean.chunked(2).joinToString(":")
            }
            return raw.trim().uppercase()
        }
    }
}
