package com.xiaomi.mibandtv.ui

import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.AccountCircle
import androidx.compose.material.icons.rounded.Bluetooth
import androidx.compose.material.icons.rounded.BluetoothConnected
import androidx.compose.material.icons.rounded.DevicesOther
import androidx.compose.material.icons.rounded.PictureInPictureAlt
import androidx.compose.material.icons.rounded.QrCode2
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material.icons.rounded.Terminal
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.vector.ImageVector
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
    val keyRec = state.bandKeys.firstOrNull { it.key.length == 32 }

    LazyColumn(
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(horizontal = 28.dp, vertical = 22.dp),
        verticalArrangement = Arrangement.spacedBy(14.dp)
    ) {
        // Page Header
        item {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically
            ) {
                Column {
                    Text("设备与设置", color = TvColors.TextPrimary, fontSize = 26.sp, fontWeight = FontWeight.Bold)
                    Text(
                        text = "单列遥控器布局 · 上下切换分组，左右选择操作",
                        color = TvColors.TextSecondary,
                        fontSize = 12.sp
                    )
                }
                StatusPill(
                    text = state.statusText,
                    dotColor = when (state.connectionState) {
                        ConnectionState.CONNECTED -> TvColors.Green
                        ConnectionState.CLOUD_ONLY -> TvColors.Cyan
                        ConnectionState.CONNECTING, ConnectionState.AUTHENTICATING -> TvColors.Gold
                        ConnectionState.DISCONNECTED -> TvColors.TextMuted
                    },
                    pulsing = isConnected
                )
            }
        }

        // 1. Xiaomi Account & Cloud Sync (single horizontal row + expandable QR pedestal)
        item {
            TvCard(modifier = Modifier.fillMaxWidth(), accent = TvColors.Gold, padding = 18.dp) {
                Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.SpaceBetween
                    ) {
                        SectionTitle(
                            icon = Icons.Rounded.AccountCircle,
                            tint = TvColors.Gold,
                            title = "小米账号与云端同步",
                            subtitle = if (state.token != null) {
                                "UID ${state.token.userId} · " + (keyRec?.let { "${it.name} (密钥已就绪)" } ?: "云端已登录")
                            } else {
                                "扫码登录后自动读取手环密钥与近 30 天云端趋势"
                            },
                            modifier = Modifier.weight(1f)
                        )
                        Spacer(Modifier.width(16.dp))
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

                    // Expandable QR Code Box (only shown when actively scanning)
                    val bmp = state.qrBitmap
                    if (bmp != null || state.qrState == "loading" || state.qrState == "syncing") {
                        Row(
                            modifier = Modifier
                                .fillMaxWidth()
                                .clip(RoundedCornerShape(16.dp))
                                .background(TvColors.BgDeep.copy(alpha = 0.65f))
                                .padding(16.dp),
                            verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.spacedBy(20.dp)
                        ) {
                            if (bmp != null) {
                                Box(
                                    modifier = Modifier
                                        .size(148.dp)
                                        .clip(RoundedCornerShape(14.dp))
                                        .background(Color.White)
                                        .padding(8.dp)
                                ) {
                                    Image(
                                        bitmap = bmp.asImageBitmap(),
                                        contentDescription = "小米账号登录二维码",
                                        modifier = Modifier.fillMaxSize()
                                    )
                                }
                            }
                            Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                                Text("手机扫码确认登录", color = TvColors.TextPrimary, fontSize = 16.sp, fontWeight = FontWeight.Bold)
                                Text(state.qrHint, color = TvColors.Gold, fontSize = 13.sp)
                            }
                        }
                    }
                }
            }
        }

        // 2. Bluetooth Direct Connect & Transport Mode
        item {
            TvCard(modifier = Modifier.fillMaxWidth(), accent = TvColors.Cyan, padding = 18.dp) {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.SpaceBetween
                ) {
                    SectionTitle(
                        icon = if (isConnected) Icons.Rounded.BluetoothConnected else Icons.Rounded.Bluetooth,
                        tint = TvColors.Cyan,
                        title = "蓝牙直连与通道",
                        subtitle = "目标 MAC：${state.settings.bandAddress.ifBlank { "未选择（心率广播可自动扫描）" }}",
                        modifier = Modifier.weight(1f)
                    )
                    Spacer(Modifier.width(12.dp))
                    Row(horizontalArrangement = Arrangement.spacedBy(7.dp), verticalAlignment = Alignment.CenterVertically) {
                        if (isConnected) {
                            TvButton("断开", onClick = onDisconnect, accent = TvColors.HeartRed, compact = true)
                            if (state.activeTransport != "hr_broadcast") {
                                TvButton("查找", onClick = onFindBand, accent = TvColors.Gold, compact = true)
                                TvButton("对时", onClick = onSyncTime, accent = TvColors.Green, compact = true)
                            }
                        } else {
                            TvButton("连接", icon = Icons.Rounded.Bluetooth, onClick = onConnect, accent = TvColors.Cyan, compact = true)
                        }
                        Spacer(Modifier.width(4.dp))
                        TvButton("自动", onClick = { onSetTransport("auto") }, selected = state.settings.transport == "auto", accent = TvColors.Cyan, compact = true)
                        TvButton("心率广播", onClick = { onSetTransport("hr_broadcast") }, selected = state.settings.transport == "hr_broadcast", accent = TvColors.HeartRed, compact = true)
                        TvButton("SPP", onClick = { onSetTransport("spp") }, selected = state.settings.transport == "spp", accent = TvColors.Cyan, compact = true)
                        TvButton("BLE", onClick = { onSetTransport("ble") }, selected = state.settings.transport == "ble", accent = TvColors.Cyan, compact = true)
                    }
                }
            }
        }

        // 3. Global Floating HR Overlay (with live mini pill preview)
        item {
            TvCard(modifier = Modifier.fillMaxWidth(), accent = TvColors.HeartRed, padding = 18.dp) {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.SpaceBetween
                ) {
                    Row(
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(14.dp),
                        modifier = Modifier.weight(1f)
                    ) {
                        SectionTitle(
                            icon = Icons.Rounded.PictureInPictureAlt,
                            tint = TvColors.HeartRed,
                            title = "全局悬浮心率挂件",
                            subtitle = "看剧/B站时角落常驻，返回本应用自动隐藏"
                        )
                        // Mini live preview pill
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
                            Text(" BPM", color = if (isMoon) Color(0xFF64748B) else TvColors.TextSecondary, fontSize = 9.sp)
                        }
                    }

                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        TvButton(
                            label = if (state.settings.overlayEnabled) "已开启" else "已关闭",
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

        // 4. Paired Bluetooth Devices (single horizontal strip)
        item {
            TvCard(modifier = Modifier.fillMaxWidth(), accent = TvColors.Gold, padding = 18.dp) {
                Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.SpaceBetween
                    ) {
                        SectionTitle(
                            icon = Icons.Rounded.DevicesOther,
                            tint = TvColors.Gold,
                            title = "已配对蓝牙设备",
                            subtitle = "点击选择要优先匹配的手环设备"
                        )
                        TvButton("刷新列表", icon = Icons.Rounded.Refresh, onClick = onRefreshBt, accent = TvColors.Gold, compact = true)
                    }
                    if (state.btDevices.isEmpty()) {
                        Text("暂无已配对蓝牙设备", color = TvColors.TextMuted, fontSize = 12.sp)
                    } else {
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.spacedBy(10.dp)
                        ) {
                            state.btDevices.take(3).forEach { dev ->
                                val selected = dev.address.equals(state.settings.bandAddress, ignoreCase = true)
                                TvButton(
                                    label = "${dev.name} [${dev.address.takeLast(5)}]" + if (selected) " ✓" else "",
                                    onClick = { onSelectBtDevice(dev.address, dev.name) },
                                    selected = selected,
                                    accent = TvColors.Gold,
                                    compact = true,
                                    modifier = Modifier.weight(1f)
                                )
                            }
                        }
                    }
                }
            }
        }

        // 5. Compact Debug Log Footer
        item {
            TvCard(modifier = Modifier.fillMaxWidth(), accent = TvColors.BorderSubtle, padding = 14.dp) {
                Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                        Icon(Icons.Rounded.Terminal, null, tint = TvColors.TextMuted, modifier = Modifier.size(14.dp))
                        Text("最近日志", color = TvColors.TextSecondary, fontSize = 12.sp, fontWeight = FontWeight.Medium)
                    }
                    state.logs.takeLast(4).reversed().forEach { line ->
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
                            fontFamily = FontFamily.Monospace,
                            maxLines = 1
                        )
                    }
                }
            }
        }
    }
}

@Composable
private fun SectionTitle(
    icon: ImageVector,
    tint: Color,
    title: String,
    subtitle: String,
    modifier: Modifier = Modifier
) {
    Row(
        modifier = modifier,
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(12.dp)
    ) {
        Box(
            modifier = Modifier
                .size(36.dp)
                .clip(RoundedCornerShape(11.dp))
                .background(tint.copy(alpha = 0.15f)),
            contentAlignment = Alignment.Center
        ) {
            Icon(icon, null, tint = tint, modifier = Modifier.size(20.dp))
        }
        Column {
            Text(title, color = TvColors.TextPrimary, fontSize = 15.sp, fontWeight = FontWeight.Bold)
            Text(subtitle, color = TvColors.TextSecondary, fontSize = 11.sp, maxLines = 1)
        }
    }
}
