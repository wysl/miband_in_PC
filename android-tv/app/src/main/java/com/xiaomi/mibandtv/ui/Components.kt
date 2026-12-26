package com.xiaomi.mibandtv.ui

import androidx.compose.animation.animateColorAsState
import androidx.compose.animation.core.FastOutSlowInEasing
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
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
import androidx.compose.material3.Icon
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
import androidx.compose.ui.graphics.PathEffect
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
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
    padding: Dp = 18.dp,
    onClick: (() -> Unit)? = null,
    content: @Composable BoxScope.() -> Unit
) {
    var focused by remember { mutableStateOf(false) }
    val scale by animateFloatAsState(
        targetValue = if (focused && onClick != null) 1.022f else 1f,
        animationSpec = tween(160, easing = FastOutSlowInEasing),
        label = "cardScale"
    )
    val shape = RoundedCornerShape(22.dp)
    val bgBrush = if (focused) {
        Brush.verticalGradient(listOf(TvColors.BgCardFocused, TvColors.BgCard))
    } else {
        Brush.verticalGradient(listOf(TvColors.BgCardTop.copy(alpha = 0.88f), TvColors.BgCard.copy(alpha = 0.94f)))
    }
    val borderBrush = if (focused) {
        Brush.linearGradient(listOf(accent, Color.White.copy(alpha = 0.7f), accent))
    } else {
        Brush.verticalGradient(listOf(TvColors.BorderLight, TvColors.BorderSubtle.copy(alpha = 0.35f)))
    }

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
            .background(bgBrush)
            .border(BorderStroke(if (focused) 2.dp else 1.dp, borderBrush), shape)
            .then(interactive)
            .padding(padding),
        content = content
    )
}

@Composable
fun TvButton(
    label: String,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    accent: Color = TvColors.Gold,
    icon: ImageVector? = null,
    selected: Boolean = false,
    enabled: Boolean = true,
    compact: Boolean = false
) {
    var focused by remember { mutableStateOf(false) }
    val scale by animateFloatAsState(
        targetValue = if (focused) 1.045f else 1f,
        animationSpec = tween(140, easing = FastOutSlowInEasing),
        label = "btnScale"
    )
    val bg by animateColorAsState(
        targetValue = when {
            !enabled -> Color(0xFF141925)
            focused -> accent
            selected -> accent.copy(alpha = 0.18f)
            else -> Color(0xFF161D2C)
        },
        label = "btnBg"
    )
    val fg = when {
        !enabled -> TvColors.TextMuted
        focused -> Color(0xFF0A0D14)
        selected -> accent
        else -> TvColors.TextPrimary
    }
    val border = when {
        focused -> Color.White.copy(alpha = 0.92f)
        selected -> accent.copy(alpha = 0.75f)
        else -> TvColors.BorderSubtle.copy(alpha = 0.7f)
    }
    val shape = RoundedCornerShape(14.dp)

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
        Row(
            modifier = Modifier.padding(
                horizontal = if (compact) 12.dp else 15.dp,
                vertical = if (compact) 7.dp else 9.dp
            ),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.Center
        ) {
            if (icon != null) {
                Icon(
                    imageVector = icon,
                    contentDescription = null,
                    tint = fg,
                    modifier = Modifier.size(if (compact) 15.dp else 17.dp)
                )
                Spacer(Modifier.width(7.dp))
            }
            Text(
                text = label,
                color = fg,
                fontSize = if (compact) 12.sp else 13.sp,
                fontWeight = FontWeight.SemiBold,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis
            )
        }
    }
}

@Composable
fun StatusPill(
    text: String,
    dotColor: Color,
    pulsing: Boolean = false
) {
    val inf = rememberInfiniteTransition(label = "pulse")
    val alpha by inf.animateFloat(
        initialValue = if (pulsing) 0.35f else 1f,
        targetValue = 1f,
        animationSpec = infiniteRepeatable(tween(900), RepeatMode.Reverse),
        label = "dotAlpha"
    )
    Row(
        modifier = Modifier
            .clip(RoundedCornerShape(50))
            .background(dotColor.copy(alpha = 0.12f))
            .border(1.dp, dotColor.copy(alpha = 0.35f), RoundedCornerShape(50))
            .padding(horizontal = 11.dp, vertical = 4.dp),
        verticalAlignment = Alignment.CenterVertically
    ) {
        Box(
            Modifier
                .size(7.dp)
                .clip(CircleShape)
                .background(dotColor.copy(alpha = alpha))
        )
        Spacer(Modifier.width(6.dp))
        Text(text, color = dotColor, fontSize = 11.sp, fontWeight = FontWeight.SemiBold, maxLines = 1)
    }
}

@Composable
fun ActivityRingGauge(
    progress: Float,
    color: Color,
    secondaryColor: Color = TvColors.Orange,
    size: Dp = 96.dp,
    strokeWidth: Dp = 10.dp,
    centerTop: String,
    centerBottom: String
) {
    val clamped = progress.coerceIn(0f, 1f)
    Box(modifier = Modifier.size(size), contentAlignment = Alignment.Center) {
        Canvas(modifier = Modifier.size(size)) {
            val stroke = strokeWidth.toPx()
            val inset = stroke / 2f
            val arcSize = Size(this.size.width - stroke, this.size.height - stroke)
            val topLeft = Offset(inset, inset)

            // Track
            drawArc(
                color = TvColors.BorderSubtle.copy(alpha = 0.55f),
                startAngle = -90f,
                sweepAngle = 360f,
                useCenter = false,
                topLeft = topLeft,
                size = arcSize,
                style = Stroke(width = stroke, cap = StrokeCap.Round)
            )
            // Glow + Sweep
            if (clamped > 0f) {
                drawArc(
                    brush = Brush.sweepGradient(listOf(color, secondaryColor, color)),
                    startAngle = -90f,
                    sweepAngle = 360f * clamped,
                    useCenter = false,
                    topLeft = topLeft,
                    size = arcSize,
                    style = Stroke(width = stroke, cap = StrokeCap.Round)
                )
            }
        }
        Column(horizontalAlignment = Alignment.CenterHorizontally) {
            Text(centerTop, color = TvColors.TextPrimary, fontSize = 18.sp, fontWeight = FontWeight.Bold)
            Text(centerBottom, color = TvColors.TextMuted, fontSize = 10.sp)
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
            Text("等待心率波形数据…", color = TvColors.TextMuted, fontSize = 13.sp)
        }
        return
    }
    val minV = (points.minOf { it.bpm } - 8).coerceAtLeast(35)
    val maxV = (points.maxOf { it.bpm } + 8).coerceAtMost(210)
    val span = (maxV - minV).coerceAtLeast(15).toFloat()

    val inf = rememberInfiniteTransition(label = "hrHead")
    val haloRadius by inf.animateFloat(
        initialValue = 8f,
        targetValue = 16f,
        animationSpec = infiniteRepeatable(tween(950, easing = FastOutSlowInEasing), RepeatMode.Reverse),
        label = "halo"
    )

    Column(modifier = modifier) {
        Canvas(
            modifier = Modifier
                .fillMaxWidth()
                .weight(1f)
        ) {
            val w = size.width
            val h = size.height
            val stepX = w / (points.size - 1).coerceAtLeast(1)
            val dash = PathEffect.dashPathEffect(floatArrayOf(6f, 8f), 0f)

            for (i in 0..2) {
                val y = h * i / 2f
                drawLine(
                    color = TvColors.BorderSubtle.copy(alpha = 0.5f),
                    start = Offset(0f, y),
                    end = Offset(w, y),
                    strokeWidth = 1f,
                    pathEffect = dash
                )
            }

            val coords = points.mapIndexed { idx, pt ->
                Offset(idx * stepX, h - ((pt.bpm - minV) / span) * h)
            }

            val linePath = Path().apply {
                moveTo(coords.first().x, coords.first().y)
                for (i in 1 until coords.size) {
                    val prev = coords[i - 1]
                    val curr = coords[i]
                    val midX = (prev.x + curr.x) / 2f
                    cubicTo(midX, prev.y, midX, curr.y, curr.x, curr.y)
                }
            }
            val fillPath = Path().apply {
                addPath(linePath)
                lineTo(coords.last().x, h)
                lineTo(coords.first().x, h)
                close()
            }

            drawPath(
                path = fillPath,
                brush = Brush.verticalGradient(
                    colors = listOf(
                        lineColor.copy(alpha = 0.34f),
                        lineColor.copy(alpha = 0.08f),
                        Color.Transparent
                    )
                )
            )
            // Soft outer glow stroke
            drawPath(
                path = linePath,
                color = lineColor.copy(alpha = 0.25f),
                style = Stroke(width = 8f, cap = StrokeCap.Round)
            )
            // Crisp main stroke
            drawPath(
                path = linePath,
                brush = Brush.horizontalGradient(listOf(lineColor.copy(alpha = 0.85f), TvColors.HeartGlow, lineColor)),
                style = Stroke(width = 3.2f, cap = StrokeCap.Round)
            )

            val last = coords.last()
            drawCircle(color = lineColor.copy(alpha = 0.25f), radius = haloRadius, center = last)
            drawCircle(color = Color.White, radius = 4.5f, center = last)
            drawCircle(color = lineColor, radius = 3f, center = last)
        }
        Spacer(Modifier.height(8.dp))
        Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
            Text(points.first().time, color = TvColors.TextMuted, fontSize = 11.sp)
            Text(
                "波段 ${points.minOf { it.bpm }}–${points.maxOf { it.bpm }} BPM",
                color = TvColors.TextSecondary,
                fontSize = 11.sp
            )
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
            val barW = (slot * 0.54f).coerceIn(5f, 26f)
            val dash = PathEffect.dashPathEffect(floatArrayOf(6f, 6f), 0f)

            if (goalLine != null && goalLine > 0) {
                val gy = h - (goalLine / maxVal) * h
                drawLine(
                    color = TvColors.Gold.copy(alpha = 0.55f),
                    start = Offset(0f, gy),
                    end = Offset(w, gy),
                    strokeWidth = 1.5f,
                    pathEffect = dash
                )
            }

            items.forEachIndexed { idx, (_, v) ->
                val bh = (v / maxVal) * h
                val x = idx * slot + (slot - barW) / 2f
                val y = h - bh
                val isLast = idx == items.lastIndex
                val brush = Brush.verticalGradient(
                    colors = if (isLast) {
                        listOf(barColor, barColor.copy(alpha = 0.55f))
                    } else {
                        listOf(barColor.copy(alpha = 0.72f), barColor.copy(alpha = 0.25f))
                    },
                    startY = y,
                    endY = h
                )
                drawRoundRect(
                    brush = brush,
                    topLeft = Offset(x, y),
                    size = Size(barW, bh.coerceAtLeast(3f)),
                    cornerRadius = CornerRadius(6f, 6f)
                )
            }
        }
        Spacer(Modifier.height(6.dp))
        Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
            Text(items.first().first.takeLast(5), color = TvColors.TextMuted, fontSize = 11.sp)
            Text("峰值 ${items.maxOf { it.second }}", color = TvColors.TextSecondary, fontSize = 11.sp)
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
            val barW = (slot * 0.48f).coerceIn(12f, 30f)
            recent.forEachIndexed { idx, r ->
                val x = idx * slot + (slot - barW) / 2f
                val deep = (r.deep ?: 0).toFloat()
                val rem = (r.rem ?: 0).toFloat()
                val light = (r.light ?: (r.total - deep.toInt() - rem.toInt()).coerceAtLeast(0)).toFloat()
                var curY = h
                val segs = listOf(
                    deep to Color(0xFF6366F1),
                    rem to Color(0xFF38BDF8),
                    light to Color(0xFFC084FC)
                )
                for ((mins, color) in segs) {
                    if (mins <= 0f) continue
                    val sh = (mins / maxMins) * h
                    curY -= sh
                    drawRoundRect(
                        color = color,
                        topLeft = Offset(x, curY),
                        size = Size(barW, sh),
                        cornerRadius = CornerRadius(4f, 4f)
                    )
                }
            }
        }
        Spacer(Modifier.height(6.dp))
        Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(14.dp)) {
            LegendDot(Color(0xFF6366F1), "深睡")
            LegendDot(Color(0xFF38BDF8), "REM")
            LegendDot(Color(0xFFC084FC), "浅睡")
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
            .height(8.dp)
            .clip(RoundedCornerShape(4.dp))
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
