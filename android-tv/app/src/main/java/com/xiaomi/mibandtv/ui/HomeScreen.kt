package com.xiaomi.mibandtv.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.xiaomi.mibandtv.UiState
import com.xiaomi.mibandtv.data.ConnectionState
import java.util.Calendar

@Composable
fun HomeScreen(
    state: UiState,
    onConnectClick: () -> Unit,
    onDisconnectClick: () -> Unit,
    onToggleOverlay: () -> Unit,
    onFindBand: () -> Unit,
    onSyncCloud: () -> Unit,
    onToggleTheme: () -> Unit,
    onOpenDeviceTab: () -> Unit
) {
    val isSpectrum = state.settings.heroTheme == "spectrum"
    val accent = if (isSpectrum) TvColors.Cyan else TvColors.Gold

    val hour = Calendar.getInstance().get(Calendar.HOUR_OF_DAY)
    val greeting = when {
        hour < 6 -> "夜深了，注意休息"
        hour < 11 -> "早安，开启活力一天"
        hour < 14 -> "午安，记得适当起身活动"
        hour < 18 -> "下午好，保持良好节律"
        else -> "晚上好，查看今日健康状态"
    }

    val todayDaily = state.health.daily.lastOrNull()
    val liveHr = state.realtime?.heartRate?.takeIf { it in 25..240 }
    val cloudHr = state.health.cloudHrSeries.lastOrNull()?.bpm
    val displayHr = liveHr ?: cloudHr
    val hrSource = when {
        liveHr != null && state.activeTransport == "hr_broadcast" -> "心率广播实时"
        liveHr != null -> "蓝牙秒级实时"
        cloudHr != null -> "云端 ${state.health.cloudHrSeries.lastOrNull()?.time ?: ""}"
        else -> "等待数据"
    }
    val hrSeries = if (state.liveHrSeries.size >= 2) state.liveHrSeries else state.health.cloudHrSeries

    val steps = state.realtime?.steps ?: todayDaily?.steps ?: 0
    val stepGoal = state.settings.stepGoal
    val stepProgress = (steps.toFloat() / stepGoal.coerceAtLeast(1)).coerceIn(0f, 1f)
    val calories = state.realtime?.calories ?: todayDaily?.activeCalories ?: todayDaily?.calories ?: 0
    val distanceKm = (todayDaily?.distance ?: 0) / 1000.0
    val lastSleep = state.health.sleep.firstOrNull()

    val isConnected = state.connectionState == ConnectionState.CONNECTED
    val isBusy = state.connectionState == ConnectionState.CONNECTING || state.connectionState == ConnectionState.AUTHENTICATING

    Column(
        modifier = Modifier
            .fillMaxSize()
            .padding(24.dp),
        verticalArrangement = Arrangement.spacedBy(16.dp)
    ) {
        // Header Row
        Row(
            modifier = Modifier.fillMaxWidth(),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.SpaceBetween
        ) {
            Column {
                Text(
                    text = greeting,
                    color = accent,
                    fontSize = 24.sp,
                    fontFamily = FontFamily.Serif,
                    fontWeight = FontWeight.Bold
                )
                Spacer(Modifier.height(4.dp))
                Row(verticalAlignment = Alignment.CenterVertically) {
                    val dotCol = when (state.connectionState) {
                        ConnectionState.CONNECTED -> TvColors.Green
                        ConnectionState.CLOUD_ONLY -> TvColors.Cyan
                        ConnectionState.CONNECTING, ConnectionState.AUTHENTICATING -> TvColors.Gold
                        ConnectionState.DISCONNECTED -> TvColors.TextMuted
                    }
                    Box(Modifier.size(8.dp).clip(CircleShape).background(dotCol))
                    Spacer(Modifier.width(8.dp))
                    Text(
                        text = "${state.deviceInfo.name} · ${state.statusText}" +
                            (state.deviceInfo.batteryLevel?.let { " · 电量 $it%" } ?: ""),
                        color = TvColors.TextSecondary,
                        fontSize = 13.sp
                    )
                }
            }

            Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                if (isConnected) {
                    TvButton(label = "断开蓝牙", onClick = onDisconnectClick, accent = TvColors.HeartRed)
                } else {
                    TvButton(
                        label = if (isBusy) "连接中…" else "蓝牙直连",
                        onClick = if (state.bandKeys.isEmpty() && state.settings.bandAddress.isBlank()) onOpenDeviceTab else onConnectClick,
                        accent = accent,
                        enabled = !isBusy
                    )
                }
                TvButton(
                    label = if (state.settings.overlayEnabled) "悬浮心率: 开" else "悬浮心率: 关",
                    onClick = onToggleOverlay,
                    accent = TvColors.HeartRed,
                    selected = state.settings.overlayEnabled
                )
                TvButton(
                    label = if (state.isSyncingCloud) "同步中…" else "同步云端",
                    onClick = if (state.token == null) onOpenDeviceTab else onSyncCloud,
                    accent = TvColors.Cyan,
                    enabled = !state.isSyncingCloud
                )
                TvButton(label = "主题", onClick = onToggleTheme, accent = TvColors.Purple)
            }
        }

        // Main Content Grid (2 columns)
        Row(
            modifier = Modifier.fillMaxSize(),
            horizontalArrangement = Arrangement.spacedBy(18.dp)
        ) {
            // Left: Live HR Hero Card
            TvCard(
                modifier = Modifier
                    .weight(1.15f)
                    .fillMaxHeight(),
                accent = TvColors.HeartRed
            ) {
                Column(modifier = Modifier.fillMaxSize()) {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        Text("实时心率", color = TvColors.TextSecondary, fontSize = 15.sp, fontWeight = FontWeight.Medium)
                        Text(hrSource, color = TvColors.TextMuted, fontSize = 12.sp)
                    }
                    Spacer(Modifier.height(10.dp))
                    Row(verticalAlignment = Alignment.Bottom) {
                        Text(
                            text = displayHr?.toString() ?: "--",
                            color = TvColors.TextPrimary,
                            fontSize = 68.sp,
                            fontWeight = FontWeight.Bold
                        )
                        Spacer(Modifier.width(10.dp))
                        Column(modifier = Modifier.padding(bottom = 12.dp)) {
                            Text("BPM", color = TvColors.HeartRed, fontSize = 18.sp, fontWeight = FontWeight.Bold)
                            val zoneLabel = when {
                                displayHr == null -> "未检测"
                                displayHr >= 170 -> "极限区间"
                                displayHr >= 152 -> "无氧耐力"
                                displayHr >= 133 -> "有氧燃脂"
                                displayHr >= 114 -> "燃脂热身"
                                else -> "静息放松"
                            }
                            Text(zoneLabel, color = TvColors.TextSecondary, fontSize = 13.sp)
                        }
                    }
                    Spacer(Modifier.height(12.dp))
                    HrWaveformChart(
                        points = hrSeries,
                        modifier = Modifier
                            .fillMaxWidth()
                            .weight(1f),
                        lineColor = if (isSpectrum) TvColors.Cyan else TvColors.HeartRed
                    )
                    Spacer(Modifier.height(8.dp))
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween
                    ) {
                        Text("静息 ${todayDaily?.hrResting ?: "--"} BPM", color = TvColors.TextSecondary, fontSize = 12.sp)
                        Text("日均 ${todayDaily?.hrAvg ?: "--"} BPM", color = TvColors.TextSecondary, fontSize = 12.sp)
                        Text("范围 ${todayDaily?.hrMin ?: "--"}–${todayDaily?.hrMax ?: "--"}", color = TvColors.TextSecondary, fontSize = 12.sp)
                    }
                }
            }

            // Right: Steps + SpO2/Sleep + Quick Actions
            Column(
                modifier = Modifier
                    .weight(1f)
                    .fillMaxHeight(),
                verticalArrangement = Arrangement.spacedBy(16.dp)
            ) {
                // Steps & Calories Card
                TvCard(modifier = Modifier.fillMaxWidth(), accent = accent) {
                    Column(modifier = Modifier.fillMaxWidth()) {
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.SpaceBetween,
                            verticalAlignment = Alignment.CenterVertically
                        ) {
                            Text("今日活动", color = TvColors.TextSecondary, fontSize = 15.sp)
                            Text("目标 $stepGoal 步 (${(stepProgress * 100).toInt()}%)", color = accent, fontSize = 13.sp)
                        }
                        Spacer(Modifier.height(10.dp))
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.SpaceBetween,
                            verticalAlignment = Alignment.Bottom
                        ) {
                            Row(verticalAlignment = Alignment.Bottom) {
                                Text(
                                    text = if (steps > 0) "%,d".format(steps) else "--",
                                    color = TvColors.TextPrimary,
                                    fontSize = 38.sp,
                                    fontWeight = FontWeight.Bold
                                )
                                Text(" 步", color = TvColors.TextSecondary, fontSize = 14.sp, modifier = Modifier.padding(bottom = 6.dp))
                            }
                            Row(horizontalArrangement = Arrangement.spacedBy(20.dp)) {
                                Column(horizontalAlignment = Alignment.End) {
                                    Text("$calories", color = TvColors.Orange, fontSize = 22.sp, fontWeight = FontWeight.Bold)
                                    Text("活动千卡", color = TvColors.TextMuted, fontSize = 11.sp)
                                }
                                Column(horizontalAlignment = Alignment.End) {
                                    Text("%.2f".format(distanceKm), color = TvColors.Cyan, fontSize = 22.sp, fontWeight = FontWeight.Bold)
                                    Text("公里", color = TvColors.TextMuted, fontSize = 11.sp)
                                }
                            }
                        }
                        Spacer(Modifier.height(12.dp))
                        LinearProgressIndicator(
                            progress = { stepProgress },
                            modifier = Modifier
                                .fillMaxWidth()
                                .height(8.dp)
                                .clip(RoundedCornerShape(4.dp)),
                            color = accent,
                            trackColor = TvColors.BorderSubtle
                        )
                    }
                }

                // SpO2 + Sleep Dual Cards
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .weight(1f),
                    horizontalArrangement = Arrangement.spacedBy(14.dp)
                ) {
                    // SpO2 Card
                    TvCard(modifier = Modifier.weight(1f).fillMaxHeight(), accent = TvColors.Cyan) {
                        Column(
                            modifier = Modifier.fillMaxSize(),
                            verticalArrangement = Arrangement.SpaceBetween
                        ) {
                            Text("血氧饱和度 SpO2", color = TvColors.TextSecondary, fontSize = 14.sp)
                            Row(verticalAlignment = Alignment.Bottom) {
                                Text(
                                    text = todayDaily?.spo2Latest?.toString() ?: todayDaily?.spo2Avg?.toString() ?: "--",
                                    color = TvColors.Cyan,
                                    fontSize = 42.sp,
                                    fontWeight = FontWeight.Bold
                                )
                                Text("%", color = TvColors.TextSecondary, fontSize = 16.sp, modifier = Modifier.padding(bottom = 8.dp))
                            }
                            Column(verticalArrangement = Arrangement.spacedBy(2.dp)) {
                                Text("均值 ${todayDaily?.spo2Avg ?: "--"}% · 最低 ${todayDaily?.spo2Min ?: "--"}%", color = TvColors.TextSecondary, fontSize = 12.sp)
                                Text(
                                    text = todayDaily?.spo2LatestTime?.let { "最近检测 $it" } ?: "云端同步后显示",
                                    color = TvColors.TextMuted,
                                    fontSize = 11.sp
                                )
                            }
                        }
                    }

                    // Sleep Card
                    TvCard(modifier = Modifier.weight(1f).fillMaxHeight(), accent = TvColors.Purple) {
                        Column(
                            modifier = Modifier.fillMaxSize(),
                            verticalArrangement = Arrangement.SpaceBetween
                        ) {
                            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                                Text("最近睡眠", color = TvColors.TextSecondary, fontSize = 14.sp)
                                lastSleep?.quality?.let {
                                    Text("${it}分", color = TvColors.Purple, fontSize = 13.sp, fontWeight = FontWeight.SemiBold)
                                }
                            }
                            val sleepText = lastSleep?.let {
                                val h = it.total / 60
                                val m = it.total % 60
                                "${h}h ${m}m"
                            } ?: "--"
                            Text(sleepText, color = TvColors.TextPrimary, fontSize = 34.sp, fontWeight = FontWeight.Bold)
                            Column(verticalArrangement = Arrangement.spacedBy(2.dp)) {
                                Text(
                                    text = lastSleep?.let {
                                        "深睡 ${it.deep ?: "--"}m · REM ${it.rem ?: "--"}m"
                                    } ?: "暂无睡眠数据",
                                    color = TvColors.TextSecondary,
                                    fontSize = 12.sp
                                )
                                Text(
                                    text = lastSleep?.date?.ifBlank { "云端同步后显示" } ?: "点击上方同步云端",
                                    color = TvColors.TextMuted,
                                    fontSize = 11.sp
                                )
                            }
                        }
                    }
                }

                // Bottom quick bar (Find band / Prompt to login)
                Box(
                    modifier = Modifier
                        .fillMaxWidth()
                        .clip(RoundedCornerShape(14.dp))
                        .background(
                            Brush.horizontalGradient(
                                listOf(TvColors.BgCard, accent.copy(alpha = 0.14f))
                            )
                        )
                        .padding(horizontal = 16.dp, vertical = 12.dp)
                ) {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.SpaceBetween
                    ) {
                        Text(
                            text = if (state.token == null) {
                                "提示：前往「设备」页扫码登录小米账号，自动获取密钥与 30 天云端趋势"
                            } else {
                                "中高强度 ${todayDaily?.intensityMin ?: 0} 分钟 · 累计运动记录 ${state.health.workouts.size} 条"
                            },
                            color = TvColors.TextSecondary,
                            fontSize = 12.sp,
                            modifier = Modifier.weight(1f)
                        )
                        Spacer(Modifier.width(12.dp))
                        if (isConnected) {
                            TvButton(label = "查找手环", onClick = onFindBand, accent = TvColors.Gold)
                        } else if (state.token == null) {
                            TvButton(label = "去扫码登录", onClick = onOpenDeviceTab, accent = TvColors.Gold)
                        }
                    }
                }
            }
        }
    }
}
