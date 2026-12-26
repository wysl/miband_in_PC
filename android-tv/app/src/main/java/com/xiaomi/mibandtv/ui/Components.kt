package com.xiaomi.mibandtv.ui

import androidx.compose.animation.animateColorAsState
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.focusable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxScope
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.scale
import androidx.compose.ui.focus.onFocusChanged
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.xiaomi.mibandtv.data.HrPoint
import com.xiaomi.mibandtv.data.HrZones
import com.xiaomi.mibandtv.data.SleepRecord

@Composable
fun TvCard(
    modifier: Modifier = Modifier,
    accent: Color = TvColors.Gold,
    onClick: (() -> Unit)? = null,
    content: @Composable BoxScope.() -> Unit
) {
    var focused by remember { mutableStateOf(false) }
    val scale by animateFloatAsState(if (focused && onClick != null) 1.02f else 1f, label = "cardScale")
    val borderColor by animateColorAsState(
        if (focused) accent else TvColors.BorderSubtle,
        label = "cardBorder"
    )
    val bgColor by animateColorAsState(
        if (focused) TvColors.BgCardFocused else TvColors.BgCard,
        label = "cardBg"
    )

    val shape = RoundedCornerShape(18.dp)
    val interactive = if (onClick != null) {
        Modifier
            .onFocusChanged { focused = it.isFocused }
            .focusable()
            .clickable(onClick = onClick)
    } else Modifier

    Box(
        modifier = modifier
            .scale(scale)
            .clip(shape)
            .background(bgColor)
            .border(BorderStroke(if (focused) 2.dp else 1.dp, borderColor), shape)
            .then(interactive)
            .padding(18.dp),
        content = content
    )
}

@Composable
fun TvButton(
    label: String,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    accent: Color = TvColors.Gold,
    selected: Boolean = false,
    enabled: Boolean = true
) {
    var focused by remember { mutableStateOf(false) }
    val scale by animateFloatAsState(if (focused) 1.04f else 1f, label = "btnScale")
    val bg = when {
        !enabled -> Color(0xFF1A1F2B)
        focused -> accent
        selected -> accent.copy(alpha = 0.22f)
        else -> TvColors.BgCard
    }
    val fg = when {
        !enabled -> TvColors.TextMuted
        focused -> Color(0xFF0E1117)
        selected -> accent
        else -> TvColors.TextPrimary
    }
    val border = if (focused) Color.White else if (selected) accent else TvColors.BorderSubtle
    val shape = RoundedCornerShape(12.dp)

    Surface(
        modifier = modifier
            .scale(scale)
            .clip(shape)
            .onFocusChanged { focused = it.isFocused }
            .focusable(enabled)
            .clickable(enabled = enabled, onClick = onClick),
        color = bg,
        shape = shape,
        border = BorderStroke(if (focused) 2.dp else 1.dp, border)
    ) {
        Box(
            modifier = Modifier.padding(horizontal = 14.dp, vertical = 9.dp),
            contentAlignment = Alignment.Center
        ) {
            Text(
                text = label,
                color = fg,
                fontSize = 13.sp,
                fontWeight = FontWeight.SemiBold,
                maxLines = 1
            )
        }
    }
}

@Composable
fun HrWaveformChart(
    points: List<HrPoint>,
    modifier: Modifier = Modifier,
    lineColor: Color = TvColors.HeartRed
) {
    if (points.size < 2) {
        Box(modifier = modifier, contentAlignment = Alignment.Center) {
            Text("等待心率数据点…", color = TvColors.TextMuted, fontSize = 13.sp)
        }
        return
    }
    val minV = (points.minOf { it.bpm } - 8).coerceAtLeast(35)
    val maxV = (points.maxOf { it.bpm } + 8).coerceAtMost(210)
    val span = (maxV - minV).coerceAtLeast(15).toFloat()

    Column(modifier = modifier) {
        Canvas(
            modifier = Modifier
                .fillMaxWidth()
                .weight(1f)
        ) {
            val w = size.width
            val h = size.height
            val stepX = w / (points.size - 1).coerceAtLeast(1)

            // subtle horizontal grid lines
            for (i in 0..2) {
                val y = h * i / 2f
                drawLine(
                    color = TvColors.BorderSubtle.copy(alpha = 0.55f),
                    start = Offset(0f, y),
                    end = Offset(w, y),
                    strokeWidth = 1f
                )
            }

            val linePath = Path()
            val fillPath = Path()
            points.forEachIndexed { idx, pt ->
                val x = idx * stepX
                val y = h - ((pt.bpm - minV) / span) * h
                if (idx == 0) {
                    linePath.moveTo(x, y)
                    fillPath.moveTo(x, h)
                    fillPath.lineTo(x, y)
                } else {
                    linePath.lineTo(x, y)
                    fillPath.lineTo(x, y)
                }
            }
            fillPath.lineTo(w, h)
            fillPath.close()

            drawPath(
                path = fillPath,
                brush = Brush.verticalGradient(
                    colors = listOf(lineColor.copy(alpha = 0.32f), Color.Transparent)
                )
            )
            drawPath(
                path = linePath,
                color = lineColor,
                style = Stroke(width = 3.2f, cap = StrokeCap.Round)
            )

            val last = points.last()
            val lx = (points.size - 1) * stepX
            val ly = h - ((last.bpm - minV) / span) * h
            drawCircle(color = lineColor.copy(alpha = 0.35f), radius = 10f, center = Offset(lx, ly))
            drawCircle(color = lineColor, radius = 5f, center = Offset(lx, ly))
        }
        Spacer(Modifier.height(6.dp))
        Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
            Text(points.first().time, color = TvColors.TextMuted, fontSize = 11.sp)
            Text("区间 ${points.minOf { it.bpm }}–${points.maxOf { it.bpm }} BPM", color = TvColors.TextSecondary, fontSize = 11.sp)
            Text(points.last().time, color = TvColors.TextMuted, fontSize = 11.sp)
        }
    }
}

@Composable
fun DailyBarChart(
    items: List<Pair<String, Int>>,
    barColor: Color,
    modifier: Modifier = Modifier,
    goalLine: Int? = null
) {
    if (items.isEmpty()) {
        Box(modifier = modifier, contentAlignment = Alignment.Center) {
            Text("暂无数据", color = TvColors.TextMuted, fontSize = 13.sp)
        }
        return
    }
    val maxVal = maxOf(items.maxOf { it.second }, goalLine ?: 0, 1).toFloat()

    Column(modifier = modifier) {
        Canvas(
            modifier = Modifier
                .fillMaxWidth()
                .weight(1f)
        ) {
            val w = size.width
            val h = size.height
            val count = items.size
            val slot = w / count
            val barW = (slot * 0.56f).coerceIn(4f, 28f)

            if (goalLine != null && goalLine > 0) {
                val gy = h - (goalLine / maxVal) * h
                drawLine(
                    color = TvColors.Gold.copy(alpha = 0.5f),
                    start = Offset(0f, gy),
                    end = Offset(w, gy),
                    strokeWidth = 1.5f
                )
            }

            items.forEachIndexed { idx, (_, v) ->
                val bh = (v / maxVal) * h
                val x = idx * slot + (slot - barW) / 2f
                val y = h - bh
                drawRoundRect(
                    color = if (idx == items.lastIndex) barColor else barColor.copy(alpha = 0.65f),
                    topLeft = Offset(x, y),
                    size = Size(barW, bh.coerceAtLeast(2f)),
                    cornerRadius = CornerRadius(4f, 4f)
                )
            }
        }
        Spacer(Modifier.height(6.dp))
        Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
            Text(items.first().first.takeLast(5), color = TvColors.TextMuted, fontSize = 11.sp)
            Text("最高 ${items.maxOf { it.second }}", color = TvColors.TextSecondary, fontSize = 11.sp)
            Text(items.last().first.takeLast(5), color = TvColors.TextMuted, fontSize = 11.sp)
        }
    }
}

@Composable
fun SleepStackedChart(
    records: List<SleepRecord>,
    modifier: Modifier = Modifier
) {
    val recent = records.take(7).reversed()
    if (recent.isEmpty()) {
        Box(modifier = modifier, contentAlignment = Alignment.Center) {
            Text("暂无睡眠记录", color = TvColors.TextMuted, fontSize = 13.sp)
        }
        return
    }
    val maxMins = maxOf(recent.maxOf { it.total }, 480).toFloat()

    Column(modifier = modifier) {
        Canvas(
            modifier = Modifier
                .fillMaxWidth()
                .weight(1f)
        ) {
            val w = size.width
            val h = size.height
            val slot = w / recent.size
            val barW = (slot * 0.5f).coerceIn(12f, 34f)
            recent.forEachIndexed { idx, r ->
                val x = idx * slot + (slot - barW) / 2f
                val deep = (r.deep ?: 0).toFloat()
                val rem = (r.rem ?: 0).toFloat()
                val light = (r.light ?: (r.total - deep.toInt() - rem.toInt()).coerceAtLeast(0)).toFloat()
                var curY = h
                val segs = listOf(
                    deep to Color(0xFF6366F1),
                    rem to Color(0xFF38BDF8),
                    light to Color(0xFFA78BFA)
                )
                for ((mins, color) in segs) {
                    if (mins <= 0f) continue
                    val sh = (mins / maxMins) * h
                    curY -= sh
                    drawRoundRect(
                        color = color,
                        topLeft = Offset(x, curY),
                        size = Size(barW, sh),
                        cornerRadius = CornerRadius(3f, 3f)
                    )
                }
            }
        }
        Spacer(Modifier.height(6.dp))
        Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(14.dp)) {
            LegendDot(Color(0xFF6366F1), "深睡")
            LegendDot(Color(0xFF38BDF8), "REM")
            LegendDot(Color(0xFFA78BFA), "浅睡")
        }
    }
}

@Composable
fun LegendDot(color: Color, label: String, dotSize: Dp = 8.dp) {
    Row(verticalAlignment = Alignment.CenterVertically) {
        Box(modifier = Modifier.size(dotSize).clip(CircleShape).background(color))
        Spacer(Modifier.width(5.dp))
        Text(label, color = TvColors.TextSecondary, fontSize = 11.sp)
    }
}

@Composable
fun HrZonesBar(zones: HrZones, modifier: Modifier = Modifier) {
    val total = zones.total.coerceAtLeast(1).toFloat()
    val segs = listOf(
        zones.warmUp to Color(0xFF60A5FA),
        zones.fatBurn to Color(0xFF34D399),
        zones.aerobic to Color(0xFFFBBF24),
        zones.anaerobic to Color(0xFFFB923C),
        zones.extreme to Color(0xFFEF4444)
    )
    Canvas(
        modifier = modifier
            .fillMaxWidth()
            .height(10.dp)
            .clip(RoundedCornerShape(5.dp))
    ) {
        var x = 0f
        for ((v, col) in segs) {
            if (v <= 0) continue
            val w = (v / total) * size.width
            drawRect(color = col, topLeft = Offset(x, 0f), size = Size(w, size.height))
            x += w
        }
    }
}
