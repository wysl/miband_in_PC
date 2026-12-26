package com.xiaomi.mibandtv.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.xiaomi.mibandtv.UiState
import com.xiaomi.mibandtv.data.WorkoutRecord

private fun sportNameZh(key: String): String = when (key.lowercase()) {
    "outdoor_running", "run" -> "户外跑步"
    "indoor_running", "treadmill" -> "室内跑步机"
    "walking", "outdoor_walking" -> "户外健走"
    "outdoor_cycling", "cycling" -> "户外骑行"
    "indoor_cycling" -> "室内单车"
    "rope_skipping" -> "跳绳"
    "swimming", "pool_swimming" -> "泳池游泳"
    "badminton" -> "羽毛球"
    "basketball" -> "篮球"
    "table_tennis" -> "乒乓球"
    "hiking" -> "徒步登山"
    "yoga" -> "瑜伽"
    "elliptical" -> "椭圆机"
    "rowing" -> "划船机"
    "free_training", "strength_training" -> "自由训练"
    else -> key.replace("_", " ").replaceFirstChar { it.uppercase() }
}

private fun formatDuration(sec: Int): String {
    val h = sec / 3600
    val m = (sec % 3600) / 60
    val s = sec % 60
    return if (h > 0) "${h}h ${m}m" else if (m > 0) "${m}分${s}秒" else "${s}秒"
}

@Composable
fun WorkoutsScreen(
    state: UiState,
    onSyncWorkouts: (String) -> Unit
) {
    val workouts = state.health.workouts
    val totalMin = workouts.sumOf { it.duration } / 60
    val totalCal = workouts.sumOf { it.calories }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .padding(24.dp),
        verticalArrangement = Arrangement.spacedBy(16.dp)
    ) {
        Row(
            modifier = Modifier.fillMaxWidth(),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.SpaceBetween
        ) {
            Column {
                Text("运动记录", color = TvColors.TextPrimary, fontSize = 24.sp, fontWeight = FontWeight.Bold)
                Text(
                    text = "已缓存 ${workouts.size} 次运动 · 累计 ${totalMin} 分钟 · 消耗 %,d 千卡".format(totalCal),
                    color = TvColors.TextSecondary,
                    fontSize = 13.sp
                )
            }
            Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                TvButton("同步本月", onClick = { onSyncWorkouts("month") }, accent = TvColors.Gold, enabled = !state.isSyncingCloud)
                TvButton("同步今年", onClick = { onSyncWorkouts("year") }, accent = TvColors.Cyan, enabled = !state.isSyncingCloud)
                TvButton("同步往年", onClick = { onSyncWorkouts("past") }, accent = TvColors.Purple, enabled = !state.isSyncingCloud)
            }
        }

        if (workouts.isEmpty()) {
            Box(modifier = Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                Text(
                    text = if (state.token == null) "请先在「设备」页扫码登录小米账号" else "暂无运动记录，点击右上角「同步本月 / 今年」拉取",
                    color = TvColors.TextSecondary,
                    fontSize = 16.sp
                )
            }
        } else {
            LazyColumn(
                modifier = Modifier.fillMaxSize(),
                verticalArrangement = Arrangement.spacedBy(12.dp)
            ) {
                items(workouts, key = { it.id }) { w ->
                    WorkoutItemCard(w)
                }
            }
        }
    }
}

@Composable
private fun WorkoutItemCard(w: WorkoutRecord) {
    TvCard(modifier = Modifier.fillMaxWidth(), accent = TvColors.Cyan, onClick = {}) {
        Column(modifier = Modifier.fillMaxWidth()) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically
            ) {
                Row(horizontalArrangement = Arrangement.spacedBy(12.dp), verticalAlignment = Alignment.CenterVertically) {
                    Text(sportNameZh(w.key), color = TvColors.TextPrimary, fontSize = 18.sp, fontWeight = FontWeight.Bold)
                    Text("${w.date} ${w.startStr}–${w.endStr}", color = TvColors.TextSecondary, fontSize = 13.sp)
                }
                Row(horizontalArrangement = Arrangement.spacedBy(20.dp)) {
                    MetricPill("时长", formatDuration(w.duration), TvColors.Gold)
                    MetricPill("热量", "${w.calories} 千卡", TvColors.Orange)
                    if (w.distance > 0) {
                        MetricPill("距离", "%.2f km".format(w.distance / 1000.0), TvColors.Cyan)
                    }
                    if (w.skipCount != null && w.skipCount > 0) {
                        MetricPill("跳绳", "${w.skipCount} 次", TvColors.Green)
                    }
                    if (w.avgHr != null) {
                        MetricPill("均/高心率", "${w.avgHr}/${w.maxHr ?: "--"}", TvColors.HeartRed)
                    }
                }
            }
            if (w.hrZones != null) {
                Spacer(Modifier.height(10.dp))
                HrZonesBar(zones = w.hrZones)
            }
        }
    }
}

@Composable
private fun MetricPill(label: String, value: String, color: androidx.compose.ui.graphics.Color) {
    Column(horizontalAlignment = Alignment.End) {
        Text(value, color = color, fontSize = 15.sp, fontWeight = FontWeight.SemiBold)
        Text(label, color = TvColors.TextMuted, fontSize = 11.sp)
    }
}
