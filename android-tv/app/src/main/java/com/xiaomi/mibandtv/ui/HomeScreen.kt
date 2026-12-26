package com.xiaomi.mibandtv.ui

import androidx.compose.foundation.Canvas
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
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Bluetooth
import androidx.compose.material.icons.rounded.BluetoothConnected
import androidx.compose.material.icons.rounded.CloudSync
import androidx.compose.material.icons.rounded.Favorite
import androidx.compose.material.icons.rounded.NightsStay
import androidx.compose.material.icons.rounded.Palette
import androidx.compose.material.icons.rounded.PictureInPictureAlt
import androidx.compose.material.icons.rounded.Vibration
import androidx.compose.material.icons.rounded.WaterDrop
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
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
        hour < 14 -> "午安，适当起身活动"
        hour < 18 -> "下午好，保持良好节律"
        else -> "晚上好，今日健康状态"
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
            .padding(horizontal = 26.dp, vertical = 22.dp),
        verticalArrangement = Arrangement.spacedBy(16.dp)
    ) {
        // Modern Top Header
        Row(
            modifier = Modifier.fillMaxWidth(),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.SpaceBetween
        ) {
            Column(verticalArrangement = Arrangement.spacedBy(5.dp)) {
                Text(
                    text = greeting,
                    color = TvColors.TextPrimary,
                    fontSize = 26.sp,
                    fontWeight = FontWeight.Bold,
                    letterSpacing = (-0.3).sp
                )
                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(10.dp)
                ) {
                    val dotCol = when (state.connectionState) {
                        ConnectionState.CONNECTED -> TvColors.Green
                        ConnectionState.CLOUD_ONLY -> TvColors.Cyan
                        ConnectionState.CONNECTING, ConnectionState.AUTHENTICATING -> TvColors.Gold
                        ConnectionState.DISCONNECTED -> TvColors.TextMuted
                    }
                    StatusPill(
                        text = state.statusText,
                        dotColor = dotCol,
                        pulsing = isConnected || isBusy
                    )
                    Text(
                        text = state.deviceInfo.name + (state.deviceInfo.batteryLevel?.let { " · 电量 $it%" } ?: ""),
                        color = TvColors.TextSecondary,
                        fontSize = 13.sp
                    )
                }
            }

            Row(horizontalArrangement = Arrangement.spacedBy(9.dp)) {
                if (isConnected) {
                    TvButton(
                        label = "断开",
                        icon = Icons.Rounded.BluetoothConnected,
                        onClick = onDisconnectClick,
                        accent = TvColors.HeartRed,
                        compact = true
                    )
                } else {
                    TvButton(
                        label = if (isBusy) "连接中" else "蓝牙直连",
                        icon = Icons.Rounded.Bluetooth,
                        onClick = if (state.bandKeys.isEmpty() && state.settings.bandAddress.isBlank() && state.settings.transport !in listOf("auto", "hr_broadcast")) onOpenDeviceTab else onConnectClick,
                        accent = accent,
                        enabled = !isBusy,
                        compact = true
                    )
                }
                TvButton(
                    label = if (state.settings.overlayEnabled) "悬浮窗 开" else "悬浮窗 关",
                    icon = Icons.Rounded.PictureInPictureAlt,
                    onClick = onToggleOverlay,
                    accent = TvColors.HeartRed,
                    selected = state.settings.overlayEnabled,
                    compact = true
                )
                TvButton(
                    label = if (state.isSyncingCloud) "同步中" else "同步",
                    icon = Icons.Rounded.CloudSync,
                    onClick = if (state.token == null) onOpenDeviceTab else onSyncCloud,
                    accent = TvColors.Cyan,
                    enabled = !state.isSyncingCloud,
                    compact = true
                )
                TvButton(
                    label = if (isSpectrum) "光谱" else "暖金",
                    icon = Icons.Rounded.Palette,
                    onClick = onToggleTheme,
                    accent = TvColors.Purple,
                    compact = true
                )
            }
        }

        // Main Bento Grid
        Row(
            modifier = Modifier.fillMaxSize(),
            horizontalArrangement = Arrangement.spacedBy(18.dp)
        ) {
            // Left Hero Card: Live Heart Rate + Smooth Bezier Waveform
            TvCard(
                modifier = Modifier
                    .weight(1.12f)
                    .fillMaxHeight(),
                accent = TvColors.HeartRed,
                padding = 22.dp
            ) {
                Column(modifier = Modifier.fillMaxSize()) {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            Icon(
                                imageVector = Icons.Rounded.Favorite,
                                contentDescription = null,
                                tint = TvColors.HeartRed,
                                modifier = Modifier.size(18.dp)
                            )
                            Text("实时心率", color = TvColors.TextPrimary, fontSize = 15.sp, fontWeight = FontWeight.SemiBold)
                        }
                        StatusPill(
                            text = hrSource,
                            dotColor = if (liveHr != null) TvColors.Green else TvColors.Cyan,
                            pulsing = liveHr != null
                        )
                    }

                    Spacer(Modifier.height(10.dp))

                    val (zoneLabel, zoneCol) = when {
                        displayHr == null -> "未检测" to TvColors.TextMuted
                        displayHr >= 170 -> "极限区间" to Color(0xFFEF4444)
                        displayHr >= 152 -> "无氧耐力" to TvColors.Orange
                        displayHr >= 133 -> "有氧燃脂" to TvColors.Gold
                        displayHr >= 114 -> "热身燃脂" to TvColors.Green
                        else -> "静息放松" to TvColors.HeartGlow
                    }

                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        verticalAlignment = Alignment.Bottom,
                        horizontalArrangement = Arrangement.SpaceBetween
                    ) {
                        Row(verticalAlignment = Alignment.Bottom) {
                            Text(
                                text = displayHr?.toString() ?: "--",
                                color = TvColors.TextPrimary,
                                fontSize = 72.sp,
                                fontWeight = FontWeight.Bold,
                                letterSpacing = (-2).sp
                            )
                            Spacer(Modifier.width(10.dp))
                            Column(modifier = Modifier.padding(bottom = 14.dp)) {
                                Text("BPM", color = TvColors.HeartRed, fontSize = 16.sp, fontWeight = FontWeight.Bold)
                                Text(zoneLabel, color = zoneCol, fontSize = 13.sp, fontWeight = FontWeight.Medium)
                            }
                        }

                        // Compact stat pills
                        Row(horizontalArrangement = Arrangement.spacedBy(14.dp), modifier = Modifier.padding(bottom = 14.dp)) {
                            MiniStat("静息", todayDaily?.hrResting?.toString() ?: "--")
                            MiniStat("日均", todayDaily?.hrAvg?.toString() ?: "--")
                            MiniStat("峰值", todayDaily?.hrMax?.toString() ?: "--")
                        }
                    }

                    Spacer(Modifier.height(10.dp))

                    HrWaveformChart(
                        points = hrSeries,
                        modifier = Modifier
                            .fillMaxWidth()
                            .weight(1f),
                        lineColor = if (isSpectrum) TvColors.Cyan else TvColors.HeartRed
                    )
                }
            }

            // Right Bento Column
            Column(
                modifier = Modifier
                    .weight(1f)
                    .fillMaxHeight(),
                verticalArrangement = Arrangement.spacedBy(16.dp)
            ) {
                // Top Card: Activity Ring + Steps / Calories / Distance
                TvCard(modifier = Modifier.fillMaxWidth(), accent = accent, padding = 20.dp) {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(20.dp)
                    ) {
                        ActivityRingGauge(
                            progress = stepProgress,
                            color = accent,
                            secondaryColor = if (isSpectrum) TvColors.Purple else TvColors.Orange,
                            size = 98.dp,
                            strokeWidth = 10.dp,
                            centerTop = "${(stepProgress * 100).toInt()}%",
                            centerBottom = "目标达成"
                        )
                        Column(
                            modifier = Modifier.weight(1f),
                            verticalArrangement = Arrangement.spacedBy(10.dp)
                        ) {
                            Row(
                                modifier = Modifier.fillMaxWidth(),
                                horizontalArrangement = Arrangement.SpaceBetween,
                                verticalAlignment = Alignment.Bottom
                            ) {
                                Column {
                                    Text("今日步数", color = TvColors.TextSecondary, fontSize = 12.sp)
                                    Text(
                                        text = if (steps > 0) "%,d".format(steps) else "--",
                                        color = TvColors.TextPrimary,
                                        fontSize = 34.sp,
                                        fontWeight = FontWeight.Bold,
                                        letterSpacing = (-0.5).sp
                                    )
                                }
                                Text("目标 $stepGoal", color = TvColors.TextMuted, fontSize = 11.sp, modifier = Modifier.padding(bottom = 6.dp))
                            }
                            Row(
                                modifier = Modifier.fillMaxWidth(),
                                horizontalArrangement = Arrangement.SpaceBetween
                            ) {
                                MiniColorStat("活动热量", "$calories kcal", TvColors.Orange)
                                MiniColorStat("步行距离", "%.2f km".format(distanceKm), TvColors.Cyan)
                                MiniColorStat("中高强度", "${todayDaily?.intensityMin ?: 0} min", TvColors.Green)
                            }
                        }
                    }
                }

                // Middle Dual Bento Cards: SpO2 + Sleep
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .weight(1f),
                    horizontalArrangement = Arrangement.spacedBy(14.dp)
                ) {
                    // SpO2 Card
                    TvCard(modifier = Modifier.weight(1f).fillMaxHeight(), accent = TvColors.Cyan, padding = 18.dp) {
                        Column(
                            modifier = Modifier.fillMaxSize(),
                            verticalArrangement = Arrangement.SpaceBetween
                        ) {
                            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                                Icon(Icons.Rounded.WaterDrop, null, tint = TvColors.Cyan, modifier = Modifier.size(16.dp))
                                Text("血氧 SpO2", color = TvColors.TextSecondary, fontSize = 13.sp, fontWeight = FontWeight.Medium)
                            }
                            val spo2Val = todayDaily?.spo2Latest ?: todayDaily?.spo2Avg
                            Row(verticalAlignment = Alignment.Bottom) {
                                Text(
                                    text = spo2Val?.toString() ?: "--",
                                    color = TvColors.TextPrimary,
                                    fontSize = 42.sp,
                                    fontWeight = FontWeight.Bold
                                )
                                Text("%", color = TvColors.Cyan, fontSize = 16.sp, fontWeight = FontWeight.Bold, modifier = Modifier.padding(bottom = 8.dp, start = 2.dp))
                            }
                            Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                                // Subtle SpO2 gauge bar (85%..100%)
                                val frac = if (spo2Val != null) ((spo2Val - 85f) / 15f).coerceIn(0.05f, 1f) else 0f
                                Canvas(Modifier.fillMaxWidth().height(6.dp)) {
                                    drawRoundRect(
                                        color = TvColors.BorderSubtle.copy(alpha = 0.6f),
                                        size = size,
                                        cornerRadius = CornerRadius(3f, 3f)
                                    )
                                    if (frac > 0f) {
                                        drawRoundRect(
                                            brush = Brush.horizontalGradient(listOf(TvColors.Teal, TvColors.Cyan)),
                                            size = Size(size.width * frac, size.height),
                                            cornerRadius = CornerRadius(3f, 3f)
                                        )
                                    }
                                }
                                Text(
                                    text = "均值 ${todayDaily?.spo2Avg ?: "--"}% · 最低 ${todayDaily?.spo2Min ?: "--"}%",
                                    color = TvColors.TextSecondary,
                                    fontSize = 11.sp
                                )
                            }
                        }
                    }

                    // Sleep Card
                    TvCard(modifier = Modifier.weight(1f).fillMaxHeight(), accent = TvColors.Purple, padding = 18.dp) {
                        Column(
                            modifier = Modifier.fillMaxSize(),
                            verticalArrangement = Arrangement.SpaceBetween
                        ) {
                            Row(
                                modifier = Modifier.fillMaxWidth(),
                                horizontalArrangement = Arrangement.SpaceBetween,
                                verticalAlignment = Alignment.CenterVertically
                            ) {
                                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                                    Icon(Icons.Rounded.NightsStay, null, tint = TvColors.Purple, modifier = Modifier.size(16.dp))
                                    Text("最近睡眠", color = TvColors.TextSecondary, fontSize = 13.sp, fontWeight = FontWeight.Medium)
                                }
                                lastSleep?.quality?.let {
                                    Text("${it}分", color = TvColors.Purple, fontSize = 12.sp, fontWeight = FontWeight.Bold)
                                }
                            }
                            val sleepText = lastSleep?.let { "${it.total / 60}h ${it.total % 60}m" } ?: "--"
                            Text(sleepText, color = TvColors.TextPrimary, fontSize = 34.sp, fontWeight = FontWeight.Bold)
                            Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                                // Mini sleep ratio bar
                                if (lastSleep != null && lastSleep.total > 0) {
                                    val tot = lastSleep.total.toFloat()
                                    val dW = (lastSleep.deep ?: 0) / tot
                                    val rW = (lastSleep.rem ?: 0) / tot
                                    Canvas(Modifier.fillMaxWidth().height(6.dp).clip(RoundedCornerShape(3.dp))) {
                                        drawRect(Color(0xFFC084FC), size = size)
                                        drawRect(Color(0xFF6366F1), size = Size(size.width * dW, size.height))
                                        drawRect(Color(0xFF38BDF8), topLeft = Offset(size.width * dW, 0f), size = Size(size.width * rW, size.height))
                                    }
                                }
                                Text(
                                    text = lastSleep?.let { "深睡 ${it.deep ?: "--"}m · REM ${it.rem ?: "--"}m" } ?: "同步云端后显示",
                                    color = TvColors.TextSecondary,
                                    fontSize = 11.sp
                                )
                            }
                        }
                    }
                }

                // Bottom Action Strip
                Box(
                    modifier = Modifier
                        .fillMaxWidth()
                        .clip(RoundedCornerShape(16.dp))
                        .background(
                            Brush.horizontalGradient(
                                listOf(TvColors.BgCardTop.copy(alpha = 0.8f), accent.copy(alpha = 0.14f))
                            )
                        )
                        .padding(horizontal = 16.dp, vertical = 11.dp)
                ) {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.SpaceBetween
                    ) {
                        Text(
                            text = if (state.token == null) {
                                "前往「设备」页扫码登录小米账号，解锁 30 天趋势与自动密钥"
                            } else {
                                "累计缓存运动 ${state.health.workouts.size} 次 · 支持手环「心率广播」不断手机直连"
                            },
                            color = TvColors.TextSecondary,
                            fontSize = 12.sp,
                            modifier = Modifier.weight(1f)
                        )
                        Spacer(Modifier.width(10.dp))
                        if (isConnected && state.activeTransport != "hr_broadcast") {
                            TvButton("查找手环", icon = Icons.Rounded.Vibration, onClick = onFindBand, accent = TvColors.Gold, compact = true)
                        } else if (state.token == null) {
                            TvButton("去扫码", onClick = onOpenDeviceTab, accent = TvColors.Gold, compact = true)
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun MiniStat(label: String, value: String) {
    Column(horizontalAlignment = Alignment.CenterHorizontally) {
        Text(value, color = TvColors.TextPrimary, fontSize = 15.sp, fontWeight = FontWeight.SemiBold)
        Text(label, color = TvColors.TextMuted, fontSize = 10.sp)
    }
}

@Composable
private fun MiniColorStat(label: String, value: String, color: Color) {
    Column {
        Text(value, color = color, fontSize = 14.sp, fontWeight = FontWeight.Bold)
        Text(label, color = TvColors.TextMuted, fontSize = 10.sp)
    }
}
