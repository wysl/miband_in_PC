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
    val latestWeight = state.health.weight.lastOrNull()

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
                Text("健康趋势看板", color = TvColors.TextPrimary, fontSize = 24.sp, fontWeight = FontWeight.Bold)
                Text(
                    text = "近 ${rangeDays} 天日均：%,d 步 · $avgCal 千卡 · 静息心率 ${avgRhr ?: "--"} BPM".format(avgSteps) +
                        (latestWeight?.let { " · 体重 ${it.weight}kg" } ?: ""),
                    color = TvColors.TextSecondary,
                    fontSize = 13.sp
                )
            }
            Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                TvButton(label = "近 7 天", onClick = { rangeDays = 7 }, selected = rangeDays == 7, accent = TvColors.Gold)
                TvButton(label = "近 30 天", onClick = { rangeDays = 30 }, selected = rangeDays == 30, accent = TvColors.Gold)
            }
        }

        // Row 1: Steps + Calories
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .weight(1f),
            horizontalArrangement = Arrangement.spacedBy(16.dp)
        ) {
            TvCard(modifier = Modifier.weight(1f).fillMaxHeight(), accent = TvColors.Gold) {
                Column(Modifier.fillMaxSize()) {
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                        Text("每日步数", color = TvColors.TextPrimary, fontSize = 15.sp, fontWeight = FontWeight.SemiBold)
                        Text("日均 %,d 步".format(avgSteps), color = TvColors.Gold, fontSize = 13.sp)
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

            TvCard(modifier = Modifier.weight(1f).fillMaxHeight(), accent = TvColors.Orange) {
                Column(Modifier.fillMaxSize()) {
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                        Text("每日消耗热量", color = TvColors.TextPrimary, fontSize = 15.sp, fontWeight = FontWeight.SemiBold)
                        Text("日均 $avgCal 千卡", color = TvColors.Orange, fontSize = 13.sp)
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
            TvCard(modifier = Modifier.weight(1f).fillMaxHeight(), accent = TvColors.HeartRed) {
                Column(Modifier.fillMaxSize()) {
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                        Text("静息 / 日均心率", color = TvColors.TextPrimary, fontSize = 15.sp, fontWeight = FontWeight.SemiBold)
                        Text("均值 ${avgRhr ?: "--"} BPM", color = TvColors.HeartRed, fontSize = 13.sp)
                    }
                    Spacer(Modifier.height(10.dp))
                    DailyBarChart(
                        items = slice.mapNotNull { d -> (d.hrResting ?: d.hrAvg)?.let { d.date to it } },
                        barColor = TvColors.HeartRed,
                        modifier = Modifier.fillMaxWidth().weight(1f)
                    )
                }
            }

            TvCard(modifier = Modifier.weight(1f).fillMaxHeight(), accent = TvColors.Purple) {
                Column(Modifier.fillMaxSize()) {
                    val avgSleep = state.health.sleep.take(7).map { it.total }.takeIf { it.isNotEmpty() }?.average()?.toInt()
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                        Text("近 7 天睡眠结构", color = TvColors.TextPrimary, fontSize = 15.sp, fontWeight = FontWeight.SemiBold)
                        Text(
                            avgSleep?.let { "平均 ${it / 60}h ${it % 60}m" } ?: "--",
                            color = TvColors.Purple,
                            fontSize = 13.sp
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
