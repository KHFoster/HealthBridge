package com.example.healthbridge.ui.theme

import android.os.Build
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.dynamicDarkColorScheme
import androidx.compose.material3.dynamicLightColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.platform.LocalContext

private val DarkColorScheme = darkColorScheme(
    primary = BurgundyPrimaryDark,
    onPrimary = BurgundyOnPrimaryDark,
    primaryContainer = BurgundyPrimaryContainerDark,
    onPrimaryContainer = BurgundyOnPrimaryContainerDark,
    secondary = IridiumSecondaryDark,
    onSecondary = IridiumOnSecondaryDark,
    secondaryContainer = IridiumSecondaryContainerDark,
    onSecondaryContainer = IridiumOnSecondaryContainerDark,
    tertiary = IridiumTertiaryDark,
    onTertiary = IridiumOnTertiaryDark,
    tertiaryContainer = IridiumTertiaryContainerDark,
    onTertiaryContainer = IridiumOnTertiaryContainerDark,
    background = ObsidianBackgroundDark,
    onBackground = WarmWhiteOnSurfaceDark,
    surface = ObsidianBackgroundDark,
    onSurface = WarmWhiteOnSurfaceDark,
    surfaceVariant = CarbonSurfaceHighDark,
    onSurfaceVariant = WarmStoneOnSurfaceVariantDark,
    surfaceContainerLowest = ObsidianBackgroundDark,
    surfaceContainerLow = CarbonSurfaceLowDark,
    surfaceContainer = CarbonSurfaceDark,
    surfaceContainerHigh = CarbonSurfaceHighDark,
    surfaceContainerHighest = BronzeOutlineVariantDark,
    outline = BronzeOutlineDark,
    outlineVariant = BronzeOutlineVariantDark
)

private val LightColorScheme = lightColorScheme(
    primary = BurgundyPrimaryLight,
    onPrimary = BurgundyOnPrimaryLight,
    primaryContainer = BurgundyPrimaryContainerLight,
    onPrimaryContainer = BurgundyOnPrimaryContainerLight,
    secondary = IridiumSecondaryLight,
    onSecondary = IridiumOnSecondaryLight,
    secondaryContainer = IridiumSecondaryContainerLight,
    onSecondaryContainer = IridiumOnSecondaryContainerLight,
    tertiary = BronzeTertiaryLight,
    onTertiary = BronzeOnTertiaryLight,
    tertiaryContainer = BronzeTertiaryContainerLight,
    onTertiaryContainer = BronzeOnTertiaryContainerLight,
    background = AlabasterBackgroundLight,
    onBackground = CharcoalOnSurfaceLight,
    surface = AlabasterBackgroundLight,
    onSurface = CharcoalOnSurfaceLight,
    surfaceVariant = AlabasterSurfaceHighLight,
    onSurfaceVariant = StoneOnSurfaceVariantLight,
    surfaceContainerLow = AlabasterSurfaceLowLight,
    surfaceContainer = AlabasterSurfaceLight,
    surfaceContainerHigh = AlabasterSurfaceHighLight,
    outline = StoneOutlineLight,
    outlineVariant = StoneOutlineVariantLight
)

/**
 * Root Material 3 theme for HealthBridge.
 *
 * Defaults to the custom CF Burgundy & Iridium Gold brand palette (`dynamicColor = false`) so the
 * Android companion app visually matches the 4B Raspberry Pi matte charcoal dashboard theme.
 */
@Composable
fun HealthBridgeTheme(
    darkTheme: Boolean = isSystemInDarkTheme(),
    dynamicColor: Boolean = false,
    content: @Composable () -> Unit
) {
    val colorScheme = when {
        dynamicColor && Build.VERSION.SDK_INT >= Build.VERSION_CODES.S -> {
            val context = LocalContext.current
            if (darkTheme) dynamicDarkColorScheme(context) else dynamicLightColorScheme(context)
        }
        darkTheme -> DarkColorScheme
        else -> LightColorScheme
    }

    MaterialTheme(
        colorScheme = colorScheme,
        typography = Typography,
        content = content
    )
}
