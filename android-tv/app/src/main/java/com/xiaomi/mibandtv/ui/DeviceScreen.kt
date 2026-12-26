package com.xiaomi.mibandtv.ui

import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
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
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Bluetooth
import androidx.compose.material.icons.rounded.QrCode2
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.xiaomi.mibandtv.UiState
import com.xiaomi.mibandtv.data.ConnectionState

@Composable
fun DeviceScreen(
    state: UiState,
    firstFocusRequester: FocusRequester,
    onStartQr: () -> Unit,
    onCancelQr: () -> Unit,
    onLogoutCloud: () -> Unit,
    onSyncCloud: () -> Unit,
    onConnect: () -> Unit,
    onDisconnect: () -> Unit,
    onFindBand: () -> Unit,
    onSyncTime: () -> Unit,
    onSetTransport: (String) -> Unit,
    onRefreshBt: () -> Unit,
    onSelectBtDevice: (String, String) -> Unit,
    onToggleOverlay: () -> Unit,
    onCycleOverlayPos: () -> Unit,
    onToggleOverlayTheme: () -> Unit
) {
    val isConnected = state.connectionState == ConnectionState.CONNECTED
    val posLabel = when (state.settings.overlayPosition) {
        "top_left" -> "左上角"
        "bottom_right" -> "右下角"
        "bottom_left" -> "左下角"
        else -> "右上角"
    }
    val previewHr = state.realtime?.heartRate ?: state.health.cloudHrSeries.lastOrNull()?.bpm ?: 78

    Row(
        modifier = Modifier
            .fillMaxSize()
            .padding(horizontal = 26.dp, vertical = 22.dp),
        horizontalArrangement = Arrangement.spacedBy(18.dp)
    ) {
        // Left Column: Xiaomi Account QR + Overlay Card with Live Pill Preview
        Column(
            modifier = Modifier
                .weight(0.95f)
                .fillMaxHeight(),
            verticalArrangement = Arrangement.spacedBy(14.dp)
        ) {
            TvCard(modifier = Modifier.fillMaxWidth().weight(1f), accent = TvColors.Gold, padding = 18.dp) {
                Column(
                    modifier = Modifier.fillMaxSize(),
                    verticalArrangement = Arrangement.SpaceBetween
                ) {
                    Column {
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.SpaceBetween,
                            verticalAlignment = Alignment.CenterVertically
                        ) {
                            Text("小米账号与云端", color = TvColors.TextPrimary, fontSize = 17.sp, fontWeight = FontWeight.Bold)
                            StatusPill(
                                text = if (state.token != null) "已登录" else "未登录",
                                dotColor = if (state.token != null) TvColors.Green else TvColors.TextMuted
                            )
                        }
                        Spacer(Modifier.height(4.dp))
                        Text(
                            text = if (state.token != null) {
                                "UID ${state.token.userId} · 已读取 ${state.bandKeys.size} 台设备密钥"
                            } else {
                                "扫码登录后自动获取手环 Auth Key、MAC 与 30 天云端趋势"
                            },
                            color = TvColors.TextSecondary,
                            fontSize = 12.sp
                        )
                        Spacer(Modifier.height(10.dp))
                        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            if (state.qrState == "loading" || state.qrState == "ready") {
                                TvButton(
                                    label = "取消扫码",
                                    onClick = onCancelQr,
                                    accent = TvColors.HeartRed,
                                    compact = true,
                                    modifier = Modifier.focusRequester(firstFocusRequester)
                                )
                            } else {
                                TvButton(
                                    label = if (state.token != null) "重新扫码" else "扫码登录",
                                    icon = Icons.Rounded.QrCode2,
                                    onClick = onStartQr,
                                    accent = TvColors.Gold,
                                    compact = true,
                                    modifier = Modifier.focusRequester(firstFocusRequester)
                                )
                            }
                            if (state.token != null) {
                                TvButton(
                                    label = if (state.isSyncingCloud) "同步中" else "立即同步",
                                    onClick = onSyncCloud,
                                    accent = TvColors.Cyan,
                                    enabled = !state.isSyncingCloud,
                                    compact = true
                                )
                                TvButton("退出", onClick = onLogoutCloud, accent = TvColors.HeartRed, compact = true)
                            }
                        }
                    }

                    // QR Pedestal Area
                    Box(
                        modifier = Modifier
                            .fillMaxWidth()
                            .weight(1f)
                            .padding(top = 8.dp),
                        contentAlignment = Alignment.Center
                    ) {
                        val bmp = state.qrBitmap
                        if (bmp != null) {
                            Column(horizontalAlignment = Alignment.CenterHorizontally) {
                                Box(
                                    modifier = Modifier
                                        .size(164.dp)
                                        .clip(RoundedCornerShape(16.dp))
                                        .background(Color.White)
                                        .padding(10.dp),
                                    contentAlignment = Alignment.Center
                                ) {
                                    Image(
                                        bitmap = bmp.asImageBitmap(),
                                        contentDescription = "小米账号登录二维码",
                                        modifier = Modifier.fillMaxSize()
                                    )
                                }
                                Spacer(Modifier.height(6.dp))
                                Text(state.qrHint, color = TvColors.Gold, fontSize = 11.sp)
                            }
                        } else {
                            Column(horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(4.dp)) {
                                val hint = state.qrHint.ifBlank {
                                    if (state.token != null) "云端同步就绪，支持随时刷新或直连手环" else "点击上方「扫码登录」在屏幕生成二维码"
                                }
                                Text(hint, color = TvColors.TextSecondary, fontSize = 12.sp)
                                val keyRec = state.bandKeys.firstOrNull { it.key.length == 32 }
                                if (keyRec != null) {
                                    Text(
                                        "${keyRec.name} (${keyRec.model})",
                                        color = TvColors.Cyan,
                                        fontSize = 12.sp,
                                        fontWeight = FontWeight.Medium
                                    )
                                    Text(
                                        "MAC ${state.settings.bandAddress.ifBlank { keyRec.mac }} · Key ${keyRec.key.take(6)}***",
                                        color = TvColors.TextMuted,
                                        fontSize = 11.sp
                                    )
                                }
                            }
                        }
                    }
                }
            }

            // Overlay Settings Card with live mini preview pill
            TvCard(modifier = Modifier.fillMaxWidth(), accent = TvColors.HeartRed, padding = 16.dp) {
                Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        Text("全局悬浮心率挂件", color = TvColors.TextPrimary, fontSize = 15.sp, fontWeight = FontWeight.Bold)
                        // Mini live preview of the overlay pill!
                        val isMoon = state.settings.overlayTheme == "moon"
                        Row(
                            modifier = Modifier
                                .clip(RoundedCornerShape(50))
                                .background(if (isMoon) Color(0xE8F4F6FA) else Color(0xCC0C0F16))
                                .border(1.dp, if (isMoon) Color(0x5594A3B8) else TvColors.Gold.copy(alpha = 0.4f), RoundedCornerShape(50))
                                .padding(horizontal = 10.dp, vertical = 4.dp),
                            verticalAlignment = Alignment.CenterVertically
                        ) {
                            Box(Modifier.size(6.dp).clip(CircleShape).background(TvColors.HeartRed))
                            Spacer(Modifier.width(5.dp))
                            Text(
                                "$previewHr",
                                color = if (isMoon) Color(0xFF111827) else Color.White,
                                fontSize = 13.sp,
                                fontWeight = FontWeight.Bold
                            )
                            Text(
                                " BPM",
                                color = if (isMoon) Color(0xFF64748B) else TvColors.TextSecondary,
                                fontSize = 9.sp
                            )
                        }
                    }
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        TvButton(
                            label = if (state.settings.overlayEnabled) "悬浮: 开" else "悬浮: 关",
                            onClick = onToggleOverlay,
                            accent = TvColors.HeartRed,
                            selected = state.settings.overlayEnabled,
                            compact = true
                        )
                        TvButton(posLabel, onClick = onCycleOverlayPos, accent = TvColors.Gold, compact = true)
                        TvButton(
                            label = if (state.settings.overlayTheme == "moon") "月白" else "暗夜",
                            onClick = onToggleOverlayTheme,
                            accent = TvColors.Cyan,
                            compact = true
                        )
                    }
                }
            }
        }

        // Right Column: Bluetooth Controls + Paired List + Console Log
        Column(
            modifier = Modifier
                .weight(1.05f)
                .fillMaxHeight(),
            verticalArrangement = Arrangement.spacedBy(14.dp)
        ) {
            TvCard(modifier = Modifier.fillMaxWidth(), accent = TvColors.Cyan, padding = 16.dp) {
                Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.CenterVertically) {
                        Text("蓝牙直连与通道", color = TvColors.TextPrimary, fontSize = 15.sp, fontWeight = FontWeight.Bold)
                        Text(
                            text = state.settings.bandAddress.ifBlank { "未选择 MAC" },
                            color = TvColors.Cyan,
                            fontSize = 12.sp,
                            fontFamily = FontFamily.Monospace
                        )
                    }
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        if (isConnected) {
                            TvButton("断开", onClick = onDisconnect, accent = TvColors.HeartRed, compact = true)
                            if (state.activeTransport != "hr_broadcast") {
                                TvButton("查找手环", onClick = onFindBand, accent = TvColors.Gold, compact = true)
                                TvButton("对时", onClick = onSyncTime, accent = TvColors.Green, compact = true)
                            }
                        } else {
                            TvButton("连接手环", icon = Icons.Rounded.Bluetooth, onClick = onConnect, accent = TvColors.Cyan, compact = true)
                            TvButton("刷新蓝牙", icon = Icons.Rounded.Refresh, onClick = onRefreshBt, accent = TvColors.Gold, compact = true)
                        }
                    }
                    Row(horizontalArrangement = Arrangement.spacedBy(7.dp), verticalAlignment = Alignment.CenterVertically) {
                        Text("通道", color = TvColors.TextMuted, fontSize = 12.sp)
                        TvButton("自动", onClick = { onSetTransport("auto") }, selected = state.settings.transport == "auto", accent = TvColors.Cyan, compact = true)
                        TvButton("心率广播", onClick = { onSetTransport("hr_broadcast") }, selected = state.settings.transport == "hr_broadcast", accent = TvColors.HeartRed, compact = true)
                        TvButton("SPP", onClick = { onSetTransport("spp") }, selected = state.settings.transport == "spp", accent = TvColors.Cyan, compact = true)
                        TvButton("BLE", onClick = { onSetTransport("ble") }, selected = state.settings.transport == "ble", accent = TvColors.Cyan, compact = true)
                    }
                }
            }

            TvCard(modifier = Modifier.fillMaxWidth().height(132.dp), accent = TvColors.Gold, padding = 14.dp) {
                Column(Modifier.fillMaxSize()) {
                    Text(
                        "已配对蓝牙设备（点击选为目标手环）",
                        color = TvColors.TextSecondary,
                        fontSize = 12.sp,
                        fontWeight = FontWeight.Medium
                    )
                    Spacer(Modifier.height(6.dp))
                    if (state.btDevices.isEmpty()) {
                        Text("暂无已配对蓝牙设备", color = TvColors.TextMuted, fontSize = 12.sp)
                    } else {
                        LazyColumn(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                            items(state.btDevices) { dev ->
                                val selected = dev.address.equals(state.settings.bandAddress, ignoreCase = true)
                                TvButton(
                                    label = "${dev.name}  [${dev.address}]" + if (selected) " ✓" else "",
                                    onClick = { onSelectBtDevice(dev.address, dev.name) },
                                    selected = selected,
                                    accent = TvColors.Gold,
                                    compact = true,
                                    modifier = Modifier.fillMaxWidth()
                                )
                            }
                        }
                    }
                }
            }

            TvCard(modifier = Modifier.fillMaxWidth().weight(1f), accent = TvColors.BorderSubtle, padding = 14.dp) {
                Column(Modifier.fillMaxSize()) {
                    Text("实时调试日志", color = TvColors.TextSecondary, fontSize = 12.sp, fontWeight = FontWeight.Medium)
                    Spacer(Modifier.height(6.dp))
                    LazyColumn(modifier = Modifier.fillMaxSize(), verticalArrangement = Arrangement.spacedBy(3.dp)) {
                        items(state.logs.reversed()) { line ->
                            val col = when (line.level) {
                                "ok" -> TvColors.Green
                                "warn" -> TvColors.Gold
                                "err" -> TvColors.HeartRed
                                else -> TvColors.TextSecondary
                            }
                            Text(
                                text = "[${line.time}] ${line.message}",
                                color = col,
                                fontSize = 11.sp,
                                fontFamily = FontFamily.Monospace
                            )
                        }
                    }
                }
            }
        }
    }
}
