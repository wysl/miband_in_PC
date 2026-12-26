package com.xiaomi.mibandtv.service

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Context
import android.content.Intent
import android.graphics.Color
import android.graphics.PixelFormat
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.os.Build
import android.os.IBinder
import android.provider.Settings
import android.util.TypedValue
import android.view.Gravity
import android.view.View
import android.view.WindowManager
import android.widget.LinearLayout
import android.widget.TextView
import com.xiaomi.mibandtv.MiBandTvApp
import com.xiaomi.mibandtv.R
import com.xiaomi.mibandtv.data.ConnectionState
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.collectLatest
import kotlinx.coroutines.launch

class BandForegroundService : Service() {

    private val serviceScope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
    private var collectJob: Job? = null
    private var windowManager: WindowManager? = null
    private var overlayView: LinearLayout? = null
    private var dotView: View? = null
    private var bpmText: TextView? = null
    private var unitText: TextView? = null
    private var subText: TextView? = null
    private var lastPosition: String = ""
    private var lastTheme: String = ""

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        windowManager = getSystemService(Context.WINDOW_SERVICE) as WindowManager
        createChannel()
    }

    private fun createChannel() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val ch = NotificationChannel(
                CHANNEL_ID,
                "小米手环 TV 悬浮心率",
                NotificationManager.IMPORTANCE_LOW
            )
            val nm = getSystemService(NotificationManager::class.java)
            nm.createNotificationChannel(ch)
        }
    }

    private fun buildNotification(): Notification {
        val builder = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            Notification.Builder(this, CHANNEL_ID)
        } else {
            @Suppress("DEPRECATION")
            Notification.Builder(this)
        }
        return builder
            .setContentTitle("小米手环 TV 悬浮心率运行中")
            .setContentText("实时显示心率与步数")
            .setSmallIcon(R.drawable.ic_launcher)
            .build()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        when (intent?.action) {
            ACTION_HIDE_OVERLAY -> {
                removeOverlay()
                stopForeground(STOP_FOREGROUND_REMOVE)
                stopSelf()
                return START_NOT_STICKY
            }
            ACTION_SHOW_OVERLAY, null -> {
                startForeground(NOTIF_ID, buildNotification())
                val ctrl = (application as MiBandTvApp).controller
                if (Settings.canDrawOverlays(this) && !ctrl.state.value.appInForeground) {
                    ensureOverlay()
                } else {
                    removeOverlay()
                }
                if (collectJob?.isActive != true) {
                    startObserving()
                }
            }
        }
        return START_STICKY
    }

    private fun dp(v: Int): Int =
        TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, v.toFloat(), resources.displayMetrics).toInt()

    private fun ensureOverlay() {
        val ctrl = (application as MiBandTvApp).controller
        val settings = ctrl.state.value.settings
        if (overlayView != null && lastPosition == settings.overlayPosition && lastTheme == settings.overlayTheme) {
            return
        }
        removeOverlay()
        lastPosition = settings.overlayPosition
        lastTheme = settings.overlayTheme

        val isMoon = settings.overlayTheme == "moon"
        val bgColor = if (isMoon) Color.argb(195, 244, 245, 248) else Color.argb(178, 12, 15, 22)
        val strokeColor = if (isMoon) Color.argb(70, 180, 188, 204) else Color.argb(75, 229, 184, 105)
        val primaryText = if (isMoon) Color.rgb(20, 24, 34) else Color.rgb(248, 250, 252)
        val secondaryText = if (isMoon) Color.rgb(90, 98, 114) else Color.rgb(180, 190, 206)

        val container = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(dp(10), dp(5), dp(12), dp(5))
            background = GradientDrawable().apply {
                shape = GradientDrawable.RECTANGLE
                cornerRadius = dp(16).toFloat()
                setColor(bgColor)
                setStroke(dp(1), strokeColor)
            }
            elevation = dp(4).toFloat()
        }

        val dot = View(this).apply {
            layoutParams = LinearLayout.LayoutParams(dp(7), dp(7)).apply {
                marginEnd = dp(6)
            }
            background = GradientDrawable().apply {
                shape = GradientDrawable.OVAL
                setColor(Color.rgb(255, 90, 110))
            }
        }

        val bpm = TextView(this).apply {
            text = "--"
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 16f)
            setTextColor(primaryText)
            typeface = Typeface.create("sans-serif-medium", Typeface.BOLD)
        }

        val unit = TextView(this).apply {
            text = " BPM"
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 10f)
            setTextColor(secondaryText)
            setPadding(dp(1), dp(2), 0, 0)
        }

        container.addView(dot)
        container.addView(bpm)
        container.addView(unit)

        val gravity = when (settings.overlayPosition) {
            "top_left" -> Gravity.TOP or Gravity.START
            "bottom_right" -> Gravity.BOTTOM or Gravity.END
            "bottom_left" -> Gravity.BOTTOM or Gravity.START
            else -> Gravity.TOP or Gravity.END
        }

        val params = WindowManager.LayoutParams(
            WindowManager.LayoutParams.WRAP_CONTENT,
            WindowManager.LayoutParams.WRAP_CONTENT,
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY
            } else {
                @Suppress("DEPRECATION")
                WindowManager.LayoutParams.TYPE_PHONE
            },
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or
                WindowManager.LayoutParams.FLAG_NOT_TOUCHABLE or
                WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN,
            PixelFormat.TRANSLUCENT
        ).apply {
            this.gravity = gravity
            x = dp(18)
            y = dp(14)
        }

        runCatching {
            windowManager?.addView(container, params)
            overlayView = container
            dotView = dot
            bpmText = bpm
            unitText = unit
            subText = null
        }
    }

    private fun startObserving() {
        collectJob?.cancel()
        val ctrl = (application as MiBandTvApp).controller
        collectJob = serviceScope.launch {
            ctrl.state.collectLatest { st ->
                if (!st.settings.overlayEnabled || st.appInForeground) {
                    removeOverlay()
                    return@collectLatest
                }
                ensureOverlay()
                val liveHr = st.realtime?.heartRate?.takeIf { it in 25..240 }
                val cloudHr = st.health.cloudHrSeries.lastOrNull()?.bpm
                val hr = liveHr ?: cloudHr

                bpmText?.text = hr?.toString() ?: "--"
                val zoneColor = when {
                    hr == null -> Color.rgb(148, 163, 184)
                    hr >= 170 -> Color.rgb(239, 68, 68)
                    hr >= 152 -> Color.rgb(249, 115, 22)
                    hr >= 133 -> Color.rgb(234, 179, 8)
                    hr >= 114 -> Color.rgb(34, 197, 94)
                    else -> Color.rgb(255, 90, 110)
                }
                (dotView?.background as? GradientDrawable)?.setColor(zoneColor)
            }
        }
    }

    private fun removeOverlay() {
        overlayView?.let { v ->
            runCatching { windowManager?.removeView(v) }
        }
        overlayView = null
        dotView = null
        bpmText = null
        unitText = null
        subText = null
    }

    override fun onDestroy() {
        collectJob?.cancel()
        removeOverlay()
        serviceScope.cancel()
        super.onDestroy()
    }

    companion object {
        const val CHANNEL_ID = "miband_tv_overlay"
        const val NOTIF_ID = 1001
        const val ACTION_SHOW_OVERLAY = "com.xiaomi.mibandtv.SHOW_OVERLAY"
        const val ACTION_HIDE_OVERLAY = "com.xiaomi.mibandtv.HIDE_OVERLAY"
    }
}
