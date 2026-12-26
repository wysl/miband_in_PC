package com.xiaomi.mibandtv.ui

import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color

object TvColors {
    val BgDeep = Color(0xFF0B0E14)
    val BgSurface = Color(0xFF131824)
    val BgCard = Color(0xFF181E2D)
    val BgCardFocused = Color(0xFF21293D)
    val BorderSubtle = Color(0xFF273046)

    val Gold = Color(0xFFE5B869)
    val GoldSoft = Color(0x33E5B869)
    val Cyan = Color(0xFF4FD1E8)
    val Purple = Color(0xFFA78BFA)
    val HeartRed = Color(0xFFFF5A6E)
    val Green = Color(0xFF34D399)
    val Orange = Color(0xFFFB923C)
    val Blue = Color(0xFF60A5FA)

    val TextPrimary = Color(0xFFF3F5F9)
    val TextSecondary = Color(0xFF9AA5BC)
    val TextMuted = Color(0xFF68738A)
}

private val DarkScheme = darkColorScheme(
    primary = TvColors.Gold,
    secondary = TvColors.Cyan,
    tertiary = TvColors.HeartRed,
    background = TvColors.BgDeep,
    surface = TvColors.BgSurface,
    onPrimary = Color(0xFF111318),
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
