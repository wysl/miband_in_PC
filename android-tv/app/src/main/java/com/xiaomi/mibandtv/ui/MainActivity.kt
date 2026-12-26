package com.xiaomi.mibandtv.ui

import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.Settings
import androidx.activity.ComponentActivity
import androidx.activity.OnBackPressedCallback
import androidx.activity.compose.setContent
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.Canvas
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
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.AutoGraph
import androidx.compose.material.icons.rounded.DirectionsRun
import androidx.compose.material.icons.rounded.Favorite
import androidx.compose.material.icons.rounded.Home
import androidx.compose.material.icons.rounded.Watch
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusProperties
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.core.content.ContextCompat
import com.xiaomi.mibandtv.AppController
import com.xiaomi.mibandtv.MiBandTvApp
import com.xiaomi.mibandtv.data.ConnectionState

class MainActivity : ComponentActivity() {

    private lateinit var controller: AppController

    private val permLauncher = registerForActivityResult(
        ActivityResultContracts.RequestMultiplePermissions()
    ) {
        controller.refreshPairedBtDevices()
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        controller = (application as MiBandTvApp).controller
        requestNeededPermissions()

        // Pressing Back moves task to background instead of finish(),
        // preventing Xiaomi TV from force-stopping our overlay ForegroundService!
        onBackPressedDispatcher.addCallback(this, object : OnBackPressedCallback(true) {
            override fun handleOnBackPressed() {
                moveTaskToBack(true)
            }
        })

        setContent {
            MiBandTvTheme {
                TvRootApp(
                    controller = controller,
                    onRequestOverlayPerm = { requestOverlayPermission() }
                )
            }
        }
    }

    override fun onResume() {
        super.onResume()
        controller.setAppInForeground(true)
    }

    override fun onPause() {
        super.onPause()
        controller.setAppInForeground(false)
    }

    private fun requestNeededPermissions() {
        val perms = mutableListOf(Manifest.permission.ACCESS_FINE_LOCATION)
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            perms.add(Manifest.permission.BLUETOOTH_CONNECT)
            perms.add(Manifest.permission.BLUETOOTH_SCAN)
        }
        val missing = perms.filter {
            ContextCompat.checkSelfPermission(this, it) != PackageManager.PERMISSION_GRANTED
        }
        if (missing.isNotEmpty()) {
            permLauncher.launch(missing.toTypedArray())
        }
    }

    private fun requestOverlayPermission() {
        if (!Settings.canDrawOverlays(this)) {
            runCatching {
                startActivity(
                    Intent(
                        Settings.ACTION_MANAGE_OVERLAY_PERMISSION,
                        Uri.parse("package:$packageName")
                    )
                )
            }
        }
    }
}

@Composable
private fun TvRootApp(
    controller: AppController,
    onRequestOverlayPerm: () -> Unit
) {
    val state by controller.state.collectAsState()
    var selectedTab by remember { mutableIntStateOf(0) }
    val isSpectrum = state.settings.heroTheme == "spectrum"
    val accent = if (isSpectrum) TvColors.Cyan else TvColors.Gold

    val tabs = listOf(
        "首页" to Icons.Rounded.Home,
        "趋势" to Icons.Rounded.AutoGraph,
        "运动" to Icons.Rounded.DirectionsRun,
        "设备" to Icons.Rounded.Watch
    )
    val devicePrimaryFocus = remember { FocusRequester() }

    Box(
        modifier = Modifier
            .fillMaxSize()
            .background(TvColors.BgDeep)
    ) {
        // Subtle ambient Mini-LED atmospheric glow backdrop
        Canvas(modifier = Modifier.fillMaxSize()) {
            drawCircle(
                brush = Brush.radialGradient(
                    colors = listOf(
                        (if (isSpectrum) TvColors.Cyan else TvColors.Gold).copy(alpha = 0.10f),
                        Color.Transparent
                    ),
                    center = Offset(size.width * 0.25f, size.height * 0.12f),
                    radius = size.width * 0.45f
                ),
                center = Offset(size.width * 0.25f, size.height * 0.12f),
                radius = size.width * 0.45f
            )
            drawCircle(
                brush = Brush.radialGradient(
                    colors = listOf(
                        (if (isSpectrum) TvColors.Purple else TvColors.HeartRed).copy(alpha = 0.08f),
                        Color.Transparent
                    ),
                    center = Offset(size.width * 0.85f, size.height * 0.85f),
                    radius = size.width * 0.42f
                ),
                center = Offset(size.width * 0.85f, size.height * 0.85f),
                radius = size.width * 0.42f
            )
        }

        Row(modifier = Modifier.fillMaxSize()) {
            // Modern Floating Glass Navigation Rail
            Column(
                modifier = Modifier
                    .padding(start = 16.dp, top = 16.dp, bottom = 16.dp)
                    .width(146.dp)
                    .fillMaxHeight()
                    .clip(RoundedCornerShape(24.dp))
                    .background(
                        Brush.verticalGradient(
                            listOf(TvColors.BgCardTop.copy(alpha = 0.85f), TvColors.BgSurface.copy(alpha = 0.92f))
                        )
                    )
                    .border(1.dp, TvColors.BorderLight, RoundedCornerShape(24.dp))
                    .padding(horizontal = 12.dp, vertical = 20.dp),
                verticalArrangement = Arrangement.SpaceBetween
            ) {
                Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                    Row(
                        modifier = Modifier.padding(horizontal = 6.dp, vertical = 4.dp),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(8.dp)
                    ) {
                        Box(
                            modifier = Modifier
                                .size(30.dp)
                                .clip(RoundedCornerShape(10.dp))
                                .background(accent.copy(alpha = 0.18f)),
                            contentAlignment = Alignment.Center
                        ) {
                            Icon(Icons.Rounded.Favorite, null, tint = TvColors.HeartRed, modifier = Modifier.size(16.dp))
                        }
                        Column {
                            Text("小米手环", color = TvColors.TextPrimary, fontSize = 15.sp, fontWeight = FontWeight.Bold)
                            Text("TV 伴侣", color = accent, fontSize = 10.sp, fontWeight = FontWeight.Medium)
                        }
                    }

                    Spacer(Modifier.height(8.dp))

                    tabs.forEachIndexed { index, (title, icon) ->
                        val navMod = if (index == 3 && selectedTab == 3) {
                            Modifier.fillMaxWidth().focusProperties { right = devicePrimaryFocus }
                        } else {
                            Modifier.fillMaxWidth()
                        }
                        TvButton(
                            label = title,
                            icon = icon,
                            onClick = { selectedTab = index },
                            selected = selectedTab == index,
                            accent = accent,
                            modifier = navMod
                        )
                    }
                }

                // Bottom live HR mini card
                Column(
                    modifier = Modifier
                        .fillMaxWidth()
                        .clip(RoundedCornerShape(16.dp))
                        .background(TvColors.BgDeep.copy(alpha = 0.6f))
                        .border(1.dp, TvColors.BorderSubtle.copy(alpha = 0.5f), RoundedCornerShape(16.dp))
                        .padding(10.dp),
                    verticalArrangement = Arrangement.spacedBy(4.dp)
                ) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        val col = when (state.connectionState) {
                            ConnectionState.CONNECTED -> TvColors.Green
                            ConnectionState.CLOUD_ONLY -> TvColors.Cyan
                            ConnectionState.CONNECTING, ConnectionState.AUTHENTICATING -> TvColors.Gold
                            ConnectionState.DISCONNECTED -> TvColors.TextMuted
                        }
                        Box(Modifier.size(7.dp).clip(CircleShape).background(col))
                        Spacer(Modifier.width(6.dp))
                        Text(
                            text = when (state.connectionState) {
                                ConnectionState.CONNECTED -> if (state.activeTransport == "hr_broadcast") "心率广播" else "蓝牙直连"
                                ConnectionState.CLOUD_ONLY -> "云端在线"
                                ConnectionState.CONNECTING -> "连接中"
                                ConnectionState.AUTHENTICATING -> "鉴权中"
                                ConnectionState.DISCONNECTED -> "未连接"
                            },
                            color = TvColors.TextSecondary,
                            fontSize = 11.sp
                        )
                    }
                    val liveHr = state.realtime?.heartRate ?: state.health.cloudHrSeries.lastOrNull()?.bpm
                    Row(verticalAlignment = Alignment.Bottom) {
                        Text(
                            text = liveHr?.toString() ?: "--",
                            color = TvColors.TextPrimary,
                            fontSize = 20.sp,
                            fontWeight = FontWeight.Bold
                        )
                        Text(
                            " BPM",
                            color = TvColors.HeartRed,
                            fontSize = 10.sp,
                            fontWeight = FontWeight.SemiBold,
                            modifier = Modifier.padding(bottom = 3.dp)
                        )
                    }
                }
            }

            // Main Content Pane
            Box(modifier = Modifier.weight(1f).fillMaxHeight()) {
                when (selectedTab) {
                    0 -> HomeScreen(
                        state = state,
                        onConnectClick = { controller.connectBand() },
                        onDisconnectClick = { controller.disconnectBand() },
                        onToggleOverlay = {
                            val ok = controller.toggleOverlay(!state.settings.overlayEnabled)
                            if (!ok) onRequestOverlayPerm()
                        },
                        onFindBand = { controller.findBand() },
                        onSyncCloud = { controller.syncCloudNow() },
                        onToggleTheme = { controller.toggleHeroTheme() },
                        onOpenDeviceTab = { selectedTab = 3 }
                    )
                    1 -> TrendsScreen(state = state)
                    2 -> WorkoutsScreen(
                        state = state,
                        onSyncWorkouts = { scope -> controller.syncWorkouts(scope) }
                    )
                    3 -> DeviceScreen(
                        state = state,
                        firstFocusRequester = devicePrimaryFocus,
                        onStartQr = { controller.startQrLogin() },
                        onCancelQr = { controller.cancelQrLogin() },
                        onLogoutCloud = { controller.logoutCloud() },
                        onSyncCloud = { controller.syncCloudNow() },
                        onConnect = { controller.connectBand() },
                        onDisconnect = { controller.disconnectBand() },
                        onFindBand = { controller.findBand() },
                        onSyncTime = { controller.syncBandTime() },
                        onSetTransport = { t -> controller.updateSettings { it.copy(transport = t) } },
                        onRefreshBt = { controller.refreshPairedBtDevices() },
                        onSelectBtDevice = { mac, name -> controller.selectBandAddress(mac, name) },
                        onToggleOverlay = {
                            val ok = controller.toggleOverlay(!state.settings.overlayEnabled)
                            if (!ok) onRequestOverlayPerm()
                        },
                        onCycleOverlayPos = { controller.cycleOverlayPosition() },
                        onToggleOverlayTheme = {
                            controller.updateSettings {
                                it.copy(overlayTheme = if (it.overlayTheme == "moon") "dark" else "moon")
                            }
                        }
                    )
                }
            }
        }
    }
}
