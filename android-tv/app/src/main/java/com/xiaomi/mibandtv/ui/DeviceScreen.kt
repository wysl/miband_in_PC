package com.xiaomi.mibandtv.ui

import androidx.compose.foundation.Image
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
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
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

    Row(
        modifier = Modifier
            .fillMaxSize()
            .padding(24.dp),
        horizontalArrangement = Arrangement.spacedBy(18.dp)
    ) {
        // Left Column: Xiaomi Cloud QR Login + Band Key Info
        Column(
            modifier = Modifier
                .weight(0.95f)
                .fillMaxHeight(),
            verticalArrangement = Arrangement.spacedBy(14.dp)
        ) {
            TvCard(modifier = Modifier.fillMaxWidth().weight(1f), accent = TvColors.Gold) {
                Column(
                    modifier = Modifier.fillMaxSize(),
                    verticalArrangement = Arrangement.SpaceBetween
                ) {
                    Column {
                        Text("小米账号与云端同步", color = TvColors.TextPrimary, fontSize = 18.sp, fontWeight = FontWeight.Bold)
                        Spacer(Modifier.height(4.dp))
                        Text(
                            text = if (state.token != null) {
                                "已登录 UID: ${state.token.userId} · 已保存 ${state.bandKeys.size} 台设备密钥"
                            } else {
                                "扫码登录后将自动读取手环 Auth Key、MAC 与近 30 天云端趋势"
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
                                    modifier = Modifier.focusRequester(firstFocusRequester)
                                )
                            } else {
                                TvButton(
                                    label = if (state.token != null) "重新扫码" else "扫码登录小米账号",
                                    onClick = onStartQr,
                                    accent = TvColors.Gold,
                                    modifier = Modifier.focusRequester(firstFocusRequester)
                                )
                            }
                            if (state.token != null) {
                                TvButton(
                                    label = if (state.isSyncingCloud) "同步中…" else "立即同步",
                                    onClick = onSyncCloud,
                                    accent = TvColors.Cyan,
                                    enabled = !state.isSyncingCloud
                                )
                                TvButton("退出账号", onClick = onLogoutCloud, accent = TvColors.HeartRed)
                            }
                        }
                    }

                    // QR Display Area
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
                                        .size(168.dp)
                                        .clip(RoundedCornerShape(12.dp))
                                        .background(Color.White)
                                        .padding(8.dp),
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
                            Column(horizontalAlignment = Alignment.CenterHorizontally) {
                                val hint = state.qrHint.ifBlank {
                                    if (state.token != null) "云端同步已就绪，可随时手动刷新或蓝牙直连" else "点击上方按钮在电视屏幕生成登录二维码"
                                }
                                Text(hint, color = TvColors.TextSecondary, fontSize = 13.sp)
                                Spacer(Modifier.height(8.dp))
                                val keyRec = state.bandKeys.firstOrNull { it.key.length == 32 }
                                if (keyRec != null) {
                                    Text(
                                        "设备: ${keyRec.name} (${keyRec.model})",
                                        color = TvColors.Cyan,
                                        fontSize = 12.sp
                                    )
                                    Text(
                                        "MAC: ${state.settings.bandAddress.ifBlank { keyRec.mac }} · Key: ${keyRec.key.take(6)}***",
                                        color = TvColors.TextMuted,
                                        fontSize = 12.sp
                                    )
                                }
                            }
                        }
                    }
                }
            }

            // Overlay Settings Card
            TvCard(modifier = Modifier.fillMaxWidth(), accent = TvColors.HeartRed) {
                Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                    Text("电视全局悬浮心率挂件", color = TvColors.TextPrimary, fontSize = 16.sp, fontWeight = FontWeight.Bold)
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        TvButton(
                            label = if (state.settings.overlayEnabled) "悬浮: 开" else "悬浮: 关",
                            onClick = onToggleOverlay,
                            accent = TvColors.HeartRed,
                            selected = state.settings.overlayEnabled
                        )
                        TvButton(posLabel, onClick = onCycleOverlayPos, accent = TvColors.Gold)
                        TvButton(
                            label = if (state.settings.overlayTheme == "moon") "月白" else "暗夜",
                            onClick = onToggleOverlayTheme,
                            accent = TvColors.Cyan
                        )
                    }
                }
            }
        }

        // Right Column: Bluetooth Connection + Paired Devices + Live Logs
        Column(
            modifier = Modifier
                .weight(1.05f)
                .fillMaxHeight(),
            verticalArrangement = Arrangement.spacedBy(14.dp)
        ) {
            // Bluetooth Controls
            TvCard(modifier = Modifier.fillMaxWidth(), accent = TvColors.Cyan) {
                Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                        Text("电视蓝牙直连控制", color = TvColors.TextPrimary, fontSize = 16.sp, fontWeight = FontWeight.Bold)
                        Text(
                            text = state.settings.bandAddress.ifBlank { "未选择 MAC" },
                            color = TvColors.Cyan,
                            fontSize = 12.sp
                        )
                    }
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        if (isConnected) {
                            TvButton("断开连接", onClick = onDisconnect, accent = TvColors.HeartRed)
                            TvButton("查找手环", onClick = onFindBand, accent = TvColors.Gold)
                            TvButton("同步时间", onClick = onSyncTime, accent = TvColors.Green)
                        } else {
                            TvButton("连接手环", onClick = onConnect, accent = TvColors.Cyan)
                            TvButton("刷新已配对蓝牙", onClick = onRefreshBt, accent = TvColors.Gold)
                        }
                    }
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                        Text("通道:", color = TvColors.TextSecondary, fontSize = 13.sp)
                        TvButton("自动", onClick = { onSetTransport("auto") }, selected = state.settings.transport == "auto", accent = TvColors.Cyan)
                        TvButton("心率广播", onClick = { onSetTransport("hr_broadcast") }, selected = state.settings.transport == "hr_broadcast", accent = TvColors.HeartRed)
                        TvButton("SPP", onClick = { onSetTransport("spp") }, selected = state.settings.transport == "spp", accent = TvColors.Cyan)
                        TvButton("BLE", onClick = { onSetTransport("ble") }, selected = state.settings.transport == "ble", accent = TvColors.Cyan)
                    }
                }
            }

            // Paired BT Devices
            TvCard(modifier = Modifier.fillMaxWidth().height(135.dp), accent = TvColors.Gold) {
                Column(Modifier.fillMaxSize()) {
                    Text(
                        "电视已配对蓝牙设备（点击选为手环）",
                        color = TvColors.TextSecondary,
                        fontSize = 13.sp,
                        fontWeight = FontWeight.Medium
                    )
                    Spacer(Modifier.height(6.dp))
                    if (state.btDevices.isEmpty()) {
                        Text("暂无已配对蓝牙设备（请先在小米电视「设置 → 遥控器与配件」中配对手环）", color = TvColors.TextMuted, fontSize = 12.sp)
                    } else {
                        LazyColumn(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                            items(state.btDevices) { dev ->
                                val selected = dev.address.equals(state.settings.bandAddress, ignoreCase = true)
                                TvButton(
                                    label = "${dev.name}  [${dev.address}]" + if (selected) " ✓" else "",
                                    onClick = { onSelectBtDevice(dev.address, dev.name) },
                                    selected = selected,
                                    accent = TvColors.Gold,
                                    modifier = Modifier.fillMaxWidth()
                                )
                            }
                        }
                    }
                }
            }

            // Live Logs
            TvCard(modifier = Modifier.fillMaxWidth().weight(1f), accent = TvColors.BorderSubtle) {
                Column(Modifier.fillMaxSize()) {
                    Text("运行与蓝牙调试日志", color = TvColors.TextSecondary, fontSize = 13.sp, fontWeight = FontWeight.Medium)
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
