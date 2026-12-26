package com.xiaomi.mibandtv.data

data class AuthToken(
    val userId: String = "",
    val cUserId: String = "",
    val ssecurity: String = "",
    val serviceToken: String = "",
    val passToken: String = ""
) {
    val isValid: Boolean get() = serviceToken.isNotBlank() && ssecurity.isNotBlank()
}

data class BandKeyRecord(
    val name: String = "Xiaomi Smart Band",
    val model: String = "",
    val did: String = "",
    val mac: String = "",
    val key: String = "",
    val phoneId: String = ""
)

data class BandDeviceInfo(
    val name: String = "小米手环",
    val model: String = "",
    val firmware: String = "",
    val serial: String = "",
    val address: String = "",
    val batteryLevel: Int? = null,
    val batteryState: Int? = null
)

data class RealtimeSample(
    val timestampMs: Long = System.currentTimeMillis(),
    val timeLabel: String = "",
    val heartRate: Int? = null,
    val steps: Int? = null,
    val calories: Int? = null,
    val standingHours: Int? = null
)

data class HrPoint(
    val time: String,
    val bpm: Int,
    val ts: Long
)

data class HrZones(
    val warmUp: Int = 0,
    val fatBurn: Int = 0,
    val aerobic: Int = 0,
    val anaerobic: Int = 0,
    val extreme: Int = 0
) {
    val total: Int get() = warmUp + fatBurn + aerobic + anaerobic + extreme
}

data class DailySummary(
    val date: String,
    val origin: String = "cloud",
    val steps: Int? = null,
    val distance: Int? = null,
    val activeCalories: Int? = null,
    val calories: Int? = null,
    val hrResting: Int? = null,
    val hrAvg: Int? = null,
    val hrMin: Int? = null,
    val hrMax: Int? = null,
    val hrZones: HrZones? = null,
    val spo2Avg: Int? = null,
    val spo2Min: Int? = null,
    val spo2Max: Int? = null,
    val spo2Latest: Int? = null,
    val spo2LatestTime: String? = null,
    val intensityMin: Int? = null,
    val trainingLoadDay: Int? = null,
    val trainingLoadWeek: Int? = null,
    val vitalityCurrent: Int? = null
)

data class SleepRecord(
    val start: Long,
    val end: Long,
    val total: Int,
    val deep: Int? = null,
    val light: Int? = null,
    val rem: Int? = null,
    val awake: Int? = null,
    val quality: Int? = null,
    val avgHr: Int? = null,
    val avgSpo2: Int? = null,
    val date: String = "",
    val origin: String = "cloud"
)

data class WeightRecord(
    val date: String,
    val weight: Double,
    val bmi: Double? = null,
    val ts: Long = 0L
)

data class WorkoutRecord(
    val id: String,
    val key: String,
    val category: String,
    val startTime: Long,
    val endTime: Long,
    val date: String,
    val month: String,
    val startStr: String,
    val endStr: String,
    val duration: Int,
    val calories: Int,
    val distance: Int = 0,
    val steps: Int = 0,
    val avgHr: Int? = null,
    val maxHr: Int? = null,
    val avgPace: Int? = null,
    val avgSpeed: Double? = null,
    val skipCount: Int? = null,
    val trainLoad: Int? = null,
    val hrZones: HrZones? = null
)

data class HealthStore(
    val daily: List<DailySummary> = emptyList(),
    val sleep: List<SleepRecord> = emptyList(),
    val weight: List<WeightRecord> = emptyList(),
    val workouts: List<WorkoutRecord> = emptyList(),
    val cloudHrSeries: List<HrPoint> = emptyList(),
    val updatedAt: Long = 0L
)

data class AppSettings(
    val stepGoal: Int = 8000,
    val transport: String = "auto", // spp | ble | auto
    val autoSyncTime: Boolean = true,
    val autoReconnect: Boolean = true,
    val overlayEnabled: Boolean = false,
    val overlayPosition: String = "top_right", // top_right | top_left | bottom_right | bottom_left
    val overlayTheme: String = "dark", // dark | moon
    val heroTheme: String = "gold", // gold | spectrum
    val bandAddress: String = ""
)

data class LogLine(
    val time: String,
    val level: String, // info | ok | warn | err
    val message: String
)

enum class ConnectionState {
    DISCONNECTED, CONNECTING, AUTHENTICATING, CONNECTED, CLOUD_ONLY
}

data class ScannedBtDevice(
    val name: String,
    val address: String,
    val bonded: Boolean,
    val rssi: Int? = null
)
