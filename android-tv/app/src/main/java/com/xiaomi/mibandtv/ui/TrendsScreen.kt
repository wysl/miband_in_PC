package com.xiaomi.mibandtv.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.xiaomi.mibandtv.UiState

@Composable
fun TrendsScreen(state: UiState) {
    var rangeDays by remember { mutableIntStateOf(7) }
    val slice = state.health.daily.takeLast(rangeDays)
    val avgSteps = slice.mapNotNull { it.steps }.takeIf { it.isNotEmpty() }?.average()?.toInt() ?: 0
    val avgCal = slice.mapNotNull { it.activeCalories ?: it.calories }.takeIf { it.isNotEmpty() }?.average()?.toInt() ?: 0
    val avgRhr = slice.mapNotNull { it.hrResting ?: it.hrAvg }.takeIf { it.isNotEmpty() }?.average()?.toInt()
    val avgSleep = state.health.sleep.take(7).map { it.total }.takeIf { it.isNotEmpty() }?.average()?.toInt()
    val latestWeight = state.health.weight.lastOrNull()

    Column(
        modifier = Modifier
            .fillMaxSize()
            .padding(horizontal = 26.dp, vertical = 22.dp),
        verticalArrangement = Arrangement.spacedBy(14.dp)
    ) {
        Row(
            modifier = Modifier.fillMaxWidth(),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.SpaceBetween
        ) {
            Column {
                Text("健康趋势看板", color = TvColors.TextPrimary, fontSize = 26.sp, fontWeight = FontWeight.Bold)
                Text(
                    text = "近 $rangeDays 天综合数据概览" + (latestWeight?.let { " · 最新体重 ${it.weight} kg" } ?: ""),
                    color = TvColors.TextSecondary,
                    fontSize = 13.sp
                )
            }
            Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                TvButton(label = "近 7 天", onClick = { rangeDays = 7 }, selected = rangeDays == 7, accent = TvColors.Gold, compact = true)
                TvButton(label = "近 30 天", onClick = { rangeDays = 30 }, selected = rangeDays == 30, accent = TvColors.Gold, compact = true)
            }
        }

        // KPI Summary Strip
        Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            KpiMiniCard("日均步数", "%,d 步".format(avgSteps), TvColors.Gold, Modifier.weight(1f))
            KpiMiniCard("日均消耗", "$avgCal kcal", TvColors.Orange, Modifier.weight(1f))
            KpiMiniCard("静息/均心率", "${avgRhr ?: "--"} BPM", TvColors.HeartRed, Modifier.weight(1f))
            KpiMiniCard("平均睡眠", avgSleep?.let { "${it / 60}h ${it % 60}m" } ?: "--", TvColors.Purple, Modifier.weight(1f))
        }

        // Row 1: Steps + Calories
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .weight(1f),
            horizontalArrangement = Arrangement.spacedBy(16.dp)
        ) {
            TvCard(modifier = Modifier.weight(1f).fillMaxHeight(), accent = TvColors.Gold, padding = 18.dp) {
                Column(Modifier.fillMaxSize()) {
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                        Text("每日步数", color = TvColors.TextPrimary, fontSize = 15.sp, fontWeight = FontWeight.SemiBold)
                        Text("目标 ${state.settings.stepGoal}", color = TvColors.Gold, fontSize = 12.sp)
                    }
                    Spacer(Modifier.height(10.dp))
                    DailyBarChart(
                        items = slice.map { it.date to (it.steps ?: 0) },
                        barColor = TvColors.Gold,
                        goalLine = state.settings.stepGoal,
                        modifier = Modifier.fillMaxWidth().weight(1f)
                    )
                }
            }

            TvCard(modifier = Modifier.weight(1f).fillMaxHeight(), accent = TvColors.Orange, padding = 18.dp) {
                Column(Modifier.fillMaxSize()) {
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                        Text("每日活动热量", color = TvColors.TextPrimary, fontSize = 15.sp, fontWeight = FontWeight.SemiBold)
                        Text("日均 $avgCal kcal", color = TvColors.Orange, fontSize = 12.sp)
                    }
                    Spacer(Modifier.height(10.dp))
                    DailyBarChart(
                        items = slice.map { it.date to (it.activeCalories ?: it.calories ?: 0) },
                        barColor = TvColors.Orange,
                        modifier = Modifier.fillMaxWidth().weight(1f)
                    )
                }
            }
        }

        // Row 2: Resting HR + Sleep
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .weight(1f),
            horizontalArrangement = Arrangement.spacedBy(16.dp)
        ) {
            TvCard(modifier = Modifier.weight(1f).fillMaxHeight(), accent = TvColors.HeartRed, padding = 18.dp) {
                Column(Modifier.fillMaxSize()) {
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                        Text("静息 / 日均心率", color = TvColors.TextPrimary, fontSize = 15.sp, fontWeight = FontWeight.SemiBold)
                        Text("均值 ${avgRhr ?: "--"} BPM", color = TvColors.HeartRed, fontSize = 12.sp)
                    }
                    Spacer(Modifier.height(10.dp))
                    DailyBarChart(
                        items = slice.mapNotNull { d -> (d.hrResting ?: d.hrAvg)?.let { d.date to it } },
                        barColor = TvColors.HeartRed,
                        modifier = Modifier.fillMaxWidth().weight(1f)
                    )
                }
            }

            TvCard(modifier = Modifier.weight(1f).fillMaxHeight(), accent = TvColors.Purple, padding = 18.dp) {
                Column(Modifier.fillMaxSize()) {
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                        Text("近 7 天睡眠结构", color = TvColors.TextPrimary, fontSize = 15.sp, fontWeight = FontWeight.SemiBold)
                        Text(
                            avgSleep?.let { "平均 ${it / 60}h ${it % 60}m" } ?: "--",
                            color = TvColors.Purple,
                            fontSize = 12.sp
                        )
                    }
                    Spacer(Modifier.height(10.dp))
                    SleepStackedChart(
                        records = state.health.sleep,
                        modifier = Modifier.fillMaxWidth().weight(1f)
                    )
                }
            }
        }
    }
}

@Composable
private fun KpiMiniCard(label: String, value: String, accent: Color, modifier: Modifier = Modifier) {
    TvCard(modifier = modifier, accent = accent, padding = 12.dp) {
        Column(verticalArrangement = Arrangement.spacedBy(2.dp)) {
            Text(label, color = TvColors.TextMuted, fontSize = 11.sp)
            Text(value, color = accent, fontSize = 17.sp, fontWeight = FontWeight.Bold)
        }
    }
}
