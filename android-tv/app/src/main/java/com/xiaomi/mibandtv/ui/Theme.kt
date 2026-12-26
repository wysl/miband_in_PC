package com.xiaomi.mibandtv.ui

import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color

object TvColors {
    // Deep Mini-LED obsidian canvas & layered glass surfaces
    val BgDeep = Color(0xFF06080D)
    val BgSurface = Color(0xFF0E131D)
    val BgCard = Color(0xFF131926)
    val BgCardTop = Color(0xFF1A2233)
    val BgCardFocused = Color(0xFF1E273B)
    val BorderSubtle = Color(0xFF253047)
    val BorderLight = Color(0x24FFFFFF)

    // Accents
    val Gold = Color(0xFFE9C074)
    val GoldDeep = Color(0xFFC59646)
    val GoldSoft = Color(0x2EE9C074)
    val Cyan = Color(0xFF38BDF8)
    val Teal = Color(0xFF2DD4BF)
    val Purple = Color(0xFFA78BFA)
    val Indigo = Color(0xFF818CF8)
    val HeartRed = Color(0xFFFF4D6D)
    val HeartGlow = Color(0xFFFF758F)
    val Green = Color(0xFF34D399)
    val Orange = Color(0xFFFB923C)
    val Blue = Color(0xFF60A5FA)

    // Typography hierarchy
    val TextPrimary = Color(0xFFF8FAFC)
    val TextSecondary = Color(0xFF94A3B8)
    val TextMuted = Color(0xFF64748B)
}

private val DarkScheme = darkColorScheme(
    primary = TvColors.Gold,
    secondary = TvColors.Cyan,
    tertiary = TvColors.HeartRed,
    background = TvColors.BgDeep,
    surface = TvColors.BgSurface,
    onPrimary = Color(0xFF0B0E14),
    onBackground = TvColors.TextPrimary,
    onSurface = TvColors.TextPrimary
)

@Composable
fun MiBandTvTheme(content: @Composable () -> Unit) {
    MaterialTheme(
        colorScheme = DarkScheme,
        content = content
    )
}
