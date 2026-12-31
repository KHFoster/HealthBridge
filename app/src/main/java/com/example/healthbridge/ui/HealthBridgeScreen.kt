package com.example.healthbridge.ui

import com.example.healthbridge.BuildConfig
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.outlined.DirectionsRun
import androidx.compose.material.icons.automirrored.outlined.DirectionsWalk
import androidx.compose.material.icons.outlined.Add
import androidx.compose.material.icons.outlined.Alarm
import androidx.compose.material.icons.outlined.BatteryAlert
import androidx.compose.material.icons.outlined.Bedtime
import androidx.compose.material.icons.outlined.CalendarMonth
import androidx.compose.material.icons.outlined.CheckCircle
import androidx.compose.material.icons.outlined.CloudOff
import androidx.compose.material.icons.outlined.DeleteOutline
import androidx.compose.material.icons.outlined.ErrorOutline
import androidx.compose.material.icons.outlined.FavoriteBorder
import androidx.compose.material.icons.outlined.FitnessCenter
import androidx.compose.material.icons.outlined.HealthAndSafety
import androidx.compose.material.icons.outlined.LocalFireDepartment
import androidx.compose.material.icons.outlined.LocationOn
import androidx.compose.material.icons.outlined.Map
import androidx.compose.material.icons.outlined.MonitorWeight
import androidx.compose.material.icons.outlined.NetworkCheck
import androidx.compose.material.icons.outlined.Refresh
import androidx.compose.material.icons.outlined.Router
import androidx.compose.material.icons.outlined.Settings
import androidx.compose.material.icons.outlined.Sync
import androidx.compose.material.icons.outlined.Visibility
import androidx.compose.material.icons.outlined.VisibilityOff
import androidx.compose.material.icons.outlined.WifiFind
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilterChip
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.tooling.preview.Preview
import androidx.compose.ui.unit.dp
import com.example.healthbridge.data.health.HealthConnectAvailability
import com.example.healthbridge.data.health.PermissionStatus
import com.example.healthbridge.data.model.CalendarSource
import com.example.healthbridge.data.model.HealthSummary
import com.example.healthbridge.data.model.MetricCategory
import com.example.healthbridge.data.model.SyncResultSnapshot
import com.example.healthbridge.data.preferences.SyncSettings
import com.example.healthbridge.ui.theme.HealthBridgeTheme
import com.example.healthbridge.ui.theme.StatusSuccess
import com.example.healthbridge.ui.theme.StatusWarning
import java.text.NumberFormat
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.util.Locale

/** Bottom navigation destinations for the HealthBridge companion app. */
private enum class BridgeTab(val label: String, val icon: ImageVector) {
    BRIDGE("Bridge", Icons.Outlined.Sync),
    CALENDARS("Calendars", Icons.Outlined.CalendarMonth),
    SETTINGS("Settings", Icons.Outlined.Settings)
}

/**
 * Root scaffold hosting the top app bar, snackbar feedback, bottom navigation bar, and the
 * three primary screens: **Bridge**, **Calendars**, and **Settings**.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun HealthBridgeScreen(
    uiState: HealthBridgeUiState,
    onSyncNow: () -> Unit,
    onRefresh: () -> Unit,
    onRequestHealthPermissions: () -> Unit,
    onOpenHealthConnectSettings: () -> Unit,
    onInstallOrUpdateHealthConnect: () -> Unit,
    onRequestLocalNetworkPermission: () -> Unit,
    onRequestIgnoreBatteryOptimizations: () -> Unit,
    onRequestExactAlarmPermission: () -> Unit,
    onSaveServerConfig: (String, String) -> Unit,
    onTestConnection: (String, String) -> Unit,
    onToggleAutoSync: (Boolean) -> Unit,
    onSelectInterval: (Int) -> Unit,
    onSelectLookback: (Int) -> Unit,
    onToggleUnmeteredWifi: (Boolean) -> Unit,
    onToggleMetric: (MetricCategory, Boolean) -> Unit,
    onSaveYearlyStepGoal: (Long) -> Unit,
    onLoadCalendars: (Boolean) -> Unit,
    onAddCalendar: (String, String, () -> Unit) -> Unit,
    onRemoveCalendar: (CalendarSource) -> Unit,
    onLoadWeatherLocation: () -> Unit,
    onSaveWeatherLocation: (String, () -> Unit) -> Unit,
    onClearWeatherLocation: () -> Unit,
    onLoadTrafficMapConfig: () -> Unit,
    onSaveTrafficMapZoom: (Int) -> Unit,
    onLoadWorkoutConfig: () -> Unit,
    onSaveWorkoutConfig: (String, String, Int, () -> Unit) -> Unit,
    onRefreshWorkout: () -> Unit,
    onClearWorkoutConfig: () -> Unit,
    onClearSyncLog: () -> Unit,
    onDismissBanner: () -> Unit
) {
    var selectedTab by rememberSaveable { mutableStateOf(BridgeTab.BRIDGE) }
    val snackbarHostState = remember { SnackbarHostState() }

    LaunchedEffect(uiState.statusBanner) {
        val message = uiState.statusBanner
        if (message != null) {
            snackbarHostState.showSnackbar(message)
            onDismissBanner()
        }
    }

    LaunchedEffect(selectedTab, uiState.settings.serverUrl) {
        when (selectedTab) {
            BridgeTab.CALENDARS -> onLoadCalendars(false)
            BridgeTab.SETTINGS -> {
                onLoadWeatherLocation()
                onLoadTrafficMapConfig()
                onLoadWorkoutConfig()
            }
            BridgeTab.BRIDGE -> Unit
        }
    }

    Scaffold(
        topBar = {
            TopAppBar(
                title = {
                    Column {
                        Text(
                            text = "HealthBridge",
                            style = MaterialTheme.typography.titleLarge,
                            fontWeight = FontWeight.SemiBold
                        )
                        Text(
                            text = "Samsung Health & Calendars → Raspberry Pi",
                            style = MaterialTheme.typography.labelSmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant
                        )
                    }
                },
                actions = {
                    when (selectedTab) {
                        BridgeTab.BRIDGE -> IconButton(onClick = onRefresh) {
                            Icon(
                                imageVector = Icons.Outlined.NetworkCheck,
                                contentDescription = "Refresh status"
                            )
                        }
                        BridgeTab.CALENDARS -> IconButton(
                            onClick = { onLoadCalendars(true) },
                            enabled = !uiState.calendarControl.isLoading
                        ) {
                            Icon(
                                imageVector = Icons.Outlined.Refresh,
                                contentDescription = "Refresh calendars on Pi"
                            )
                        }
                        BridgeTab.SETTINGS -> Unit
                    }
                }
            )
        },
        snackbarHost = { SnackbarHost(snackbarHostState) },
        bottomBar = {
            NavigationBar {
                BridgeTab.entries.forEach { tab ->
                    NavigationBarItem(
                        selected = selectedTab == tab,
                        onClick = { selectedTab = tab },
                        icon = { Icon(tab.icon, contentDescription = tab.label) },
                        label = { Text(tab.label) }
                    )
                }
            }
        }
    ) { innerPadding ->
        when (selectedTab) {
            BridgeTab.BRIDGE -> DashboardContent(
                uiState = uiState,
                contentPadding = innerPadding,
                onSyncNow = onSyncNow,
                onRequestHealthPermissions = onRequestHealthPermissions,
                onInstallOrUpdateHealthConnect = onInstallOrUpdateHealthConnect,
                onRequestLocalNetworkPermission = onRequestLocalNetworkPermission,
                onRequestIgnoreBatteryOptimizations = onRequestIgnoreBatteryOptimizations,
                onRequestExactAlarmPermission = onRequestExactAlarmPermission,
                onTestConnection = {
                    onTestConnection(uiState.settings.serverUrl, uiState.settings.apiToken)
                },
                onOpenSettings = { selectedTab = BridgeTab.SETTINGS },
                onClearSyncLog = onClearSyncLog
            )
            BridgeTab.CALENDARS -> CalendarsContent(
                uiState = uiState,
                contentPadding = innerPadding,
                onRefreshCalendars = { onLoadCalendars(true) },
                onAddCalendar = onAddCalendar,
                onRemoveCalendar = onRemoveCalendar,
                onRequestLocalNetworkPermission = onRequestLocalNetworkPermission,
                onOpenSettings = { selectedTab = BridgeTab.SETTINGS }
            )

            BridgeTab.SETTINGS -> SettingsContent(
                uiState = uiState,
                contentPadding = innerPadding,
                onSaveServerConfig = onSaveServerConfig,
                onTestConnection = onTestConnection,
                onToggleAutoSync = onToggleAutoSync,
                onSelectInterval = onSelectInterval,
                onSelectLookback = onSelectLookback,
                onToggleUnmeteredWifi = onToggleUnmeteredWifi,
                onToggleMetric = onToggleMetric,
                onSaveYearlyStepGoal = onSaveYearlyStepGoal,
                onSaveWeatherLocation = onSaveWeatherLocation,
                onClearWeatherLocation = onClearWeatherLocation,
                onSaveTrafficMapZoom = onSaveTrafficMapZoom,
                onSaveWorkoutConfig = onSaveWorkoutConfig,
                onRefreshWorkout = onRefreshWorkout,
                onClearWorkoutConfig = onClearWorkoutConfig,
                onRequestHealthPermissions = onRequestHealthPermissions,
                onOpenHealthConnectSettings = onOpenHealthConnectSettings
            )
        }
    }
}

/**
 * Primary "Bridge" tab displaying sync status, actionable permission prompts (Health Connect
 * and Android 17 Local Network), the configured Pi endpoint card, today's metric snapshot,
 * and the recent sync attempt log.
 */
@Composable
private fun DashboardContent(
    uiState: HealthBridgeUiState,
    contentPadding: PaddingValues,
    onSyncNow: () -> Unit,
    onRequestHealthPermissions: () -> Unit,
    onInstallOrUpdateHealthConnect: () -> Unit,
    onRequestLocalNetworkPermission: () -> Unit,
    onRequestIgnoreBatteryOptimizations: () -> Unit,
    onRequestExactAlarmPermission: () -> Unit,
    onTestConnection: () -> Unit,
    onOpenSettings: () -> Unit,
    onClearSyncLog: () -> Unit
) {
    LazyColumn(
        modifier = Modifier
            .fillMaxSize()
            .padding(contentPadding),
        contentPadding = PaddingValues(16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp)
    ) {
        item {
            SyncHeroCard(
                uiState = uiState,
                onSyncNow = onSyncNow
            )
        }

        if (uiState.permissionStatus.availability != HealthConnectAvailability.AVAILABLE) {
            item {
                ActionCard(
                    icon = Icons.Outlined.HealthAndSafety,
                    title = if (uiState.permissionStatus.availability == HealthConnectAvailability.UPDATE_REQUIRED) {
                        "Update Health Connect"
                    } else {
                        "Health Connect Unavailable"
                    },
                    description = if (uiState.permissionStatus.availability == HealthConnectAvailability.UPDATE_REQUIRED) {
                        "Update Health Connect to read steps, heart rate, sleep, and body composition synced from Samsung Health."
                    } else {
                        "Install Health Connect on this device (Android 9+) and enable sync inside Samsung Health."
                    },
                    buttonLabel = "Open Play Store",
                    containerColor = MaterialTheme.colorScheme.errorContainer,
                    onClick = onInstallOrUpdateHealthConnect
                )
            }
        } else if (!uiState.permissionStatus.allRequiredGranted) {
            item {
                ActionCard(
                    icon = Icons.Outlined.HealthAndSafety,
                    title = "Grant Health Connect Access",
                    description = "${uiState.permissionStatus.missingCategoryPermissions.size} permission(s) needed to read your enabled Samsung Health metrics.",
                    buttonLabel = "Grant Permissions",
                    containerColor = MaterialTheme.colorScheme.tertiaryContainer,
                    onClick = onRequestHealthPermissions
                )
            }
        }

        if (uiState.requiresLocalNetworkPermission && !uiState.localNetworkPermissionGranted) {
            item {
                ActionCard(
                    icon = Icons.Outlined.WifiFind,
                    title = "Allow Local Network Access",
                    description = "Android 17 requires Local Network permission to reach a Raspberry Pi at a local IP or .local hostname.",
                    buttonLabel = "Allow Access",
                    containerColor = MaterialTheme.colorScheme.secondaryContainer,
                    onClick = onRequestLocalNetworkPermission
                )
            }
        }

        if (uiState.settings.autoSyncEnabled && !uiState.ignoringBatteryOptimizations) {
            item {
                ActionCard(
                    icon = Icons.Outlined.BatteryAlert,
                    title = "Disable Battery Optimization",
                    description = "Android / Samsung One UI is restricting HealthBridge in App Standby & Deep Doze, which can pause syncs for hours. Set battery to Unrestricted.",
                    buttonLabel = "Set Unrestricted",
                    containerColor = MaterialTheme.colorScheme.tertiaryContainer,
                    onClick = onRequestIgnoreBatteryOptimizations
                )
            }
        }

        if (uiState.settings.autoSyncEnabled && !uiState.canScheduleExactAlarms) {
            item {
                ActionCard(
                    icon = Icons.Outlined.Alarm,
                    title = "Allow Exact Sync Alarms",
                    description = "Exact alarms keep background syncs firing on schedule even when Samsung One UI throttles periodic jobs.",
                    buttonLabel = "Allow Alarms",
                    containerColor = MaterialTheme.colorScheme.secondaryContainer,
                    onClick = onRequestExactAlarmPermission
                )
            }
        }

        item {
            TargetServerCard(
                serverUrl = uiState.settings.serverUrl,
                hasToken = uiState.settings.apiToken.isNotBlank(),
                connectionTest = uiState.connectionTest,
                onTestConnection = onTestConnection,
                onOpenSettings = onOpenSettings
            )
        }

        item {
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(top = 4.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.SpaceBetween
            ) {
                Text(
                    text = "Today's Snapshot",
                    style = MaterialTheme.typography.titleMedium,
                    fontWeight = FontWeight.SemiBold
                )
                if (uiState.isLoadingPreview) {
                    CircularProgressIndicator(
                        modifier = Modifier.size(16.dp),
                        strokeWidth = 2.dp
                    )
                }
            }
        }

        item {
            MetricGrid(
                summary = uiState.latestSummary,
                enabledMetrics = uiState.settings.enabledMetrics
            )
        }

        item {
            SyncLogCard(
                history = uiState.settings.syncHistory,
                onClear = onClearSyncLog
            )
        }

        item {
            Spacer(modifier = Modifier.height(8.dp))
        }
    }
}

/** Reverse-chronological log of recent manual and background sync attempts for troubleshooting. */
@Composable
private fun SyncLogCard(
    history: List<SyncResultSnapshot>,
    onClear: () -> Unit
) {
    var expanded by rememberSaveable { mutableStateOf(false) }
    val previewLimit = 5
    val visibleEntries = if (expanded) history else history.take(previewLimit)

    Card(
        shape = RoundedCornerShape(16.dp),
        colors = CardDefaults.cardColors(
            containerColor = MaterialTheme.colorScheme.surfaceContainerLow
        ),
        modifier = Modifier.fillMaxWidth()
    ) {
        Column(
            modifier = Modifier.padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp)
        ) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.SpaceBetween
            ) {
                Column(modifier = Modifier.weight(1f)) {
                    Text(
                        text = "Sync Log",
                        style = MaterialTheme.typography.titleMedium,
                        fontWeight = FontWeight.SemiBold
                    )
                    Text(
                        text = if (history.isEmpty()) {
                            "Tracks manual & background attempts"
                        } else {
                            "${history.size} recent ${if (history.size == 1) "attempt" else "attempts"} (max ${SyncSettings.MAX_SYNC_HISTORY})"
                        },
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant
                    )
                }
                if (history.isNotEmpty()) {
                    TextButton(onClick = onClear) {
                        Text("Clear")
                    }
                }
            }

            if (history.isEmpty()) {
                Text(
                    text = "No sync attempts recorded yet.",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant
                )
            } else {
                visibleEntries.forEachIndexed { index, entry ->
                    if (index > 0) HorizontalDivider()
                    val isAutomatic = !entry.trigger.equals("Manual", ignoreCase = true)
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(vertical = 2.dp),
                        verticalAlignment = Alignment.Top,
                        horizontalArrangement = Arrangement.spacedBy(10.dp)
                    ) {
                        Icon(
                            imageVector = if (entry.success) {
                                Icons.Outlined.CheckCircle
                            } else {
                                Icons.Outlined.ErrorOutline
                            },
                            contentDescription = if (entry.success) "Succeeded" else "Failed",
                            tint = if (entry.success) StatusSuccess else MaterialTheme.colorScheme.error,
                            modifier = Modifier
                                .padding(top = 2.dp)
                                .size(18.dp)
                        )
                        Column(
                            modifier = Modifier.weight(1f),
                            verticalArrangement = Arrangement.spacedBy(2.dp)
                        ) {
                            Row(
                                modifier = Modifier.fillMaxWidth(),
                                verticalAlignment = Alignment.CenterVertically,
                                horizontalArrangement = Arrangement.SpaceBetween
                            ) {
                                Text(
                                    text = formatTimestamp(entry.timestampEpochMs),
                                    style = MaterialTheme.typography.labelMedium,
                                    fontWeight = FontWeight.SemiBold,
                                    color = MaterialTheme.colorScheme.onSurface
                                )
                                Surface(
                                    shape = RoundedCornerShape(999.dp),
                                    color = if (isAutomatic) {
                                        MaterialTheme.colorScheme.primaryContainer
                                    } else {
                                        MaterialTheme.colorScheme.surfaceContainerHigh
                                    }
                                ) {
                                    Text(
                                        text = entry.trigger,
                                        style = MaterialTheme.typography.labelSmall,
                                        color = if (isAutomatic) {
                                            MaterialTheme.colorScheme.onPrimaryContainer
                                        } else {
                                            MaterialTheme.colorScheme.onSurfaceVariant
                                        },
                                        modifier = Modifier.padding(horizontal = 8.dp, vertical = 2.dp)
                                    )
                                }
                            }
                            Text(
                                text = entry.message.ifBlank {
                                    if (entry.success) "Sync succeeded" else "Sync failed"
                                },
                                style = MaterialTheme.typography.bodySmall,
                                color = if (entry.success) {
                                    MaterialTheme.colorScheme.onSurfaceVariant
                                } else {
                                    MaterialTheme.colorScheme.error
                                }
                            )
                        }
                    }
                }

                if (history.size > previewLimit) {
                    TextButton(
                        onClick = { expanded = !expanded },
                        modifier = Modifier.align(Alignment.CenterHorizontally)
                    ) {
                        Text(if (expanded) "Show less" else "Show all (${history.size})")
                    }
                }
            }
        }
    }
}

/** Prominent status card summarizing the last sync result and exposing the manual "Sync Now" CTA. */
@Composable
private fun SyncHeroCard(
    uiState: HealthBridgeUiState,
    onSyncNow: () -> Unit
) {
    val lastSync = uiState.settings.lastSync
    val statusColor = when {
        uiState.isSyncing -> MaterialTheme.colorScheme.primary
        lastSync == null -> MaterialTheme.colorScheme.onSurfaceVariant
        lastSync.success -> StatusSuccess
        else -> MaterialTheme.colorScheme.error
    }

    Card(
        shape = RoundedCornerShape(20.dp),
        colors = CardDefaults.cardColors(
            containerColor = MaterialTheme.colorScheme.primaryContainer
        ),
        modifier = Modifier.fillMaxWidth()
    ) {
        Column(
            modifier = Modifier.padding(20.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp)
        ) {
            Row(
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(10.dp)
            ) {
                Icon(
                    imageVector = when {
                        lastSync == null -> Icons.Outlined.CloudOff
                        lastSync.success -> Icons.Outlined.CheckCircle
                        else -> Icons.Outlined.ErrorOutline
                    },
                    contentDescription = null,
                    tint = statusColor,
                    modifier = Modifier.size(28.dp)
                )
                Column(modifier = Modifier.weight(1f)) {
                    Text(
                        text = when {
                            uiState.isSyncing -> "Syncing to Raspberry Pi..."
                            lastSync == null -> "Ready to sync"
                            lastSync.success -> "Last sync succeeded"
                            else -> "Last sync failed"
                        },
                        style = MaterialTheme.typography.titleMedium,
                        fontWeight = FontWeight.SemiBold,
                        color = MaterialTheme.colorScheme.onPrimaryContainer
                    )
                    Text(
                        text = if (lastSync != null) {
                            "${formatTimestamp(lastSync.timestampEpochMs)} • ${lastSync.recordCount} records"
                        } else {
                            if (uiState.settings.autoSyncEnabled) {
                                "Auto-sync every ${uiState.settings.syncIntervalMinutes} min"
                            } else {
                                "Tap Sync Now or enable auto-sync in Settings"
                            }
                        },
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onPrimaryContainer.copy(alpha = 0.8f)
                    )
                }
            }

            if (lastSync != null && lastSync.message.isNotBlank()) {
                Surface(
                    shape = RoundedCornerShape(10.dp),
                    color = MaterialTheme.colorScheme.surface.copy(alpha = 0.65f)
                ) {
                    Text(
                        text = lastSync.message,
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurface,
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(horizontal = 12.dp, vertical = 8.dp)
                    )
                }
            }

            Button(
                onClick = onSyncNow,
                enabled = !uiState.isSyncing &&
                    uiState.permissionStatus.availability == HealthConnectAvailability.AVAILABLE,
                modifier = Modifier.fillMaxWidth()
            ) {
                if (uiState.isSyncing) {
                    CircularProgressIndicator(
                        modifier = Modifier.size(18.dp),
                        strokeWidth = 2.dp,
                        color = MaterialTheme.colorScheme.onPrimary
                    )
                    Spacer(modifier = Modifier.width(8.dp))
                    Text("Syncing...")
                } else {
                    Icon(
                        imageVector = Icons.Outlined.Sync,
                        contentDescription = null,
                        modifier = Modifier.size(18.dp)
                    )
                    Spacer(modifier = Modifier.width(8.dp))
                    Text("Sync Now")
                }
            }
        }
    }
}

/** Reusable callout card prompting the user to resolve missing permissions or provider updates. */
@Composable
private fun ActionCard(
    icon: ImageVector,
    title: String,
    description: String,
    buttonLabel: String,
    containerColor: Color,
    onClick: () -> Unit
) {
    Card(
        shape = RoundedCornerShape(16.dp),
        colors = CardDefaults.cardColors(containerColor = containerColor),
        modifier = Modifier.fillMaxWidth()
    ) {
        Column(
            modifier = Modifier.padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp)
        ) {
            Row(
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(8.dp)
            ) {
                Icon(icon, contentDescription = null)
                Text(
                    text = title,
                    style = MaterialTheme.typography.titleSmall,
                    fontWeight = FontWeight.SemiBold
                )
            }
            Text(
                text = description,
                style = MaterialTheme.typography.bodySmall
            )
            OutlinedButton(onClick = onClick) {
                Text(buttonLabel)
            }
        }
    }
}

/** Displays the active Raspberry Pi endpoint URL, auth indicator, and quick "Test" / "Edit" actions. */
@Composable
private fun TargetServerCard(
    serverUrl: String,
    hasToken: Boolean,
    connectionTest: ConnectionTestState,
    onTestConnection: () -> Unit,
    onOpenSettings: () -> Unit
) {
    Card(
        shape = RoundedCornerShape(16.dp),
        colors = CardDefaults.cardColors(
            containerColor = MaterialTheme.colorScheme.surfaceContainerLow
        ),
        modifier = Modifier.fillMaxWidth()
    ) {
        Column(
            modifier = Modifier.padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp)
        ) {
            Row(
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(8.dp),
                modifier = Modifier.fillMaxWidth()
            ) {
                Icon(
                    imageVector = Icons.Outlined.Router,
                    contentDescription = null,
                    tint = MaterialTheme.colorScheme.primary
                )
                Column(modifier = Modifier.weight(1f)) {
                    Text(
                        text = "Raspberry Pi Endpoint",
                        style = MaterialTheme.typography.labelMedium,
                        color = MaterialTheme.colorScheme.onSurfaceVariant
                    )
                    Text(
                        text = serverUrl,
                        style = MaterialTheme.typography.bodyMedium,
                        fontWeight = FontWeight.Medium,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis
                    )
                }
                TextButton(onClick = onOpenSettings) {
                    Text("Edit")
                }
            }

            Row(
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.SpaceBetween,
                modifier = Modifier.fillMaxWidth()
            ) {
                Text(
                    text = if (hasToken) "Bearer token configured" else "No auth token",
                    style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant
                )
                TextButton(
                    onClick = onTestConnection,
                    enabled = !connectionTest.isTesting
                ) {
                    if (connectionTest.isTesting) {
                        CircularProgressIndicator(
                            modifier = Modifier.size(14.dp),
                            strokeWidth = 2.dp
                        )
                        Spacer(modifier = Modifier.width(6.dp))
                    }
                    Text("Test")
                }
            }

            AnimatedVisibility(visible = connectionTest.message != null) {
                Text(
                    text = connectionTest.message.orEmpty(),
                    style = MaterialTheme.typography.bodySmall,
                    color = if (connectionTest.success == true) {
                        StatusSuccess
                    } else {
                        MaterialTheme.colorScheme.error
                    }
                )
            }
        }
    }
}

/** Two-column grid previewing today's aggregated Health Connect metrics before/after syncing. */
@Composable
private fun MetricGrid(
    summary: HealthSummary?,
    enabledMetrics: Set<MetricCategory>
) {
    val numberFormat = remember { NumberFormat.getIntegerInstance() }
    val stepsValue = summary?.steps?.let { numberFormat.format(it) } ?: "—"
    val distanceValue = summary?.distanceMeters?.let {
        String.format(Locale.getDefault(), "%.2f km", it / 1000.0)
    } ?: "No distance"

    val hrValue = summary?.latestHeartRateBpm?.let { "$it bpm" } ?: "—"
    val hrDetail = buildString {
        summary?.latestRestingHeartRateBpm?.let { append("Resting $it") }
        summary?.latestSpo2Percent?.let {
            if (isNotEmpty()) append(" • ")
            append("SpO2 ${String.format(Locale.getDefault(), "%.0f%%", it)}")
        }
        if (isEmpty()) append("No RHR / SpO2")
    }

    val sleepValue = summary?.lastSleepMinutes?.let { mins ->
        "${mins / 60}h ${mins % 60}m"
    } ?: "—"

    val caloriesValue = summary?.activeCaloriesKcal?.let {
        "${it.toInt()} kcal"
    } ?: "—"
    val totalCalDetail = summary?.totalCaloriesKcal?.let {
        "Total ${it.toInt()} kcal"
    } ?: "Active energy"

    val workoutsValue = summary?.workoutCount?.toString() ?: "—"

    val weightValue = summary?.latestWeightKg?.let {
        String.format(Locale.getDefault(), "%.1f kg", it)
    } ?: "—"
    val bodyFatDetail = summary?.latestBodyFatPercent?.let {
        String.format(Locale.getDefault(), "Body fat %.1f%%", it)
    } ?: "No body fat"

    Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.spacedBy(10.dp)
        ) {
            MetricTile(
                modifier = Modifier.weight(1f),
                icon = Icons.AutoMirrored.Outlined.DirectionsWalk,
                title = "Steps",
                value = stepsValue,
                subtitle = distanceValue,
                enabled = MetricCategory.STEPS_AND_DISTANCE in enabledMetrics
            )
            MetricTile(
                modifier = Modifier.weight(1f),
                icon = Icons.Outlined.FavoriteBorder,
                title = "Heart Rate",
                value = hrValue,
                subtitle = hrDetail,
                enabled = MetricCategory.HEART_RATE in enabledMetrics
            )
        }
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.spacedBy(10.dp)
        ) {
            MetricTile(
                modifier = Modifier.weight(1f),
                icon = Icons.Outlined.LocalFireDepartment,
                title = "Calories",
                value = caloriesValue,
                subtitle = totalCalDetail,
                enabled = MetricCategory.CALORIES in enabledMetrics
            )
            MetricTile(
                modifier = Modifier.weight(1f),
                icon = Icons.Outlined.Bedtime,
                title = "Sleep",
                value = sleepValue,
                subtitle = "Latest session",
                enabled = MetricCategory.SLEEP in enabledMetrics
            )
        }
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.spacedBy(10.dp)
        ) {
            MetricTile(
                modifier = Modifier.weight(1f),
                icon = Icons.AutoMirrored.Outlined.DirectionsRun,
                title = "Workouts",
                value = workoutsValue,
                subtitle = "In sync window",
                enabled = MetricCategory.EXERCISES in enabledMetrics
            )
            MetricTile(
                modifier = Modifier.weight(1f),
                icon = Icons.Outlined.MonitorWeight,
                title = "Weight",
                value = weightValue,
                subtitle = bodyFatDetail,
                enabled = MetricCategory.BODY_COMPOSITION in enabledMetrics
            )
        }
    }
}

/** Individual KPI tile inside [MetricGrid]; dims automatically when its category is disabled. */
@Composable
private fun MetricTile(
    modifier: Modifier = Modifier,
    icon: ImageVector,
    title: String,
    value: String,
    subtitle: String,
    enabled: Boolean
) {
    val alpha = if (enabled) 1f else 0.45f
    Card(
        modifier = modifier,
        shape = RoundedCornerShape(16.dp),
        colors = CardDefaults.cardColors(
            containerColor = MaterialTheme.colorScheme.surfaceContainerLow
        )
    ) {
        Column(
            modifier = Modifier.padding(14.dp),
            verticalArrangement = Arrangement.spacedBy(6.dp)
        ) {
            Row(
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(6.dp)
            ) {
                Icon(
                    imageVector = icon,
                    contentDescription = null,
                    tint = MaterialTheme.colorScheme.primary.copy(alpha = alpha),
                    modifier = Modifier.size(18.dp)
                )
                Text(
                    text = title,
                    style = MaterialTheme.typography.labelMedium,
                    color = MaterialTheme.colorScheme.onSurfaceVariant.copy(alpha = alpha)
                )
            }
            Text(
                text = if (enabled) value else "Off",
                style = MaterialTheme.typography.titleLarge,
                fontWeight = FontWeight.Bold,
                color = MaterialTheme.colorScheme.onSurface.copy(alpha = alpha)
            )
            Text(
                text = if (enabled) subtitle else "Disabled in Settings",
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant.copy(alpha = alpha),
                maxLines = 1,
                overflow = TextOverflow.Ellipsis
            )
        }
    }
}

/**
 * "Settings" tab managing Raspberry Pi server URL/token, automatic WorkManager schedule,
 * lookback window, yearly step goal, metric category toggles, and Health Connect permissions.
 */
@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun SettingsContent(
    uiState: HealthBridgeUiState,
    contentPadding: PaddingValues,
    onSaveServerConfig: (String, String) -> Unit,
    onTestConnection: (String, String) -> Unit,
    onToggleAutoSync: (Boolean) -> Unit,
    onSelectInterval: (Int) -> Unit,
    onSelectLookback: (Int) -> Unit,
    onToggleUnmeteredWifi: (Boolean) -> Unit,
    onToggleMetric: (MetricCategory, Boolean) -> Unit,
    onSaveYearlyStepGoal: (Long) -> Unit,
    onSaveWeatherLocation: (String, () -> Unit) -> Unit,
    onClearWeatherLocation: () -> Unit,
    onSaveTrafficMapZoom: (Int) -> Unit,
    onSaveWorkoutConfig: (String, String, Int, () -> Unit) -> Unit,
    onRefreshWorkout: () -> Unit,
    onClearWorkoutConfig: () -> Unit,
    onRequestHealthPermissions: () -> Unit,
    onOpenHealthConnectSettings: () -> Unit
) {
    var urlInput by remember(uiState.settings.serverUrl) {
        mutableStateOf(uiState.settings.serverUrl)
    }
    var weatherQueryInput by rememberSaveable { mutableStateOf("") }
    var workoutUrlInput by rememberSaveable { mutableStateOf("") }
    var workoutSheetNameInput by remember(uiState.workoutControl.config?.sheetName) {
        mutableStateOf(
            uiState.workoutControl.config?.sheetName
                ?.takeIf { it.isNotBlank() }
                ?: "Compound Progression and Cardio"
        )
    }
    var workoutRefreshSeconds by remember(uiState.workoutControl.config?.refreshSeconds) {
        mutableStateOf(uiState.workoutControl.config?.refreshSeconds ?: 600)
    }
    var tokenInput by remember(uiState.settings.apiToken) {
        mutableStateOf(uiState.settings.apiToken)
    }
    var stepGoalInput by remember(uiState.settings.yearlyStepGoal) {
        mutableStateOf(uiState.settings.yearlyStepGoal.toString())
    }
    var stepGoalError by remember(uiState.settings.yearlyStepGoal) {
        mutableStateOf<String?>(null)
    }
    var showToken by rememberSaveable { mutableStateOf(false) }

    LazyColumn(
        modifier = Modifier
            .fillMaxSize()
            .padding(contentPadding),
        contentPadding = PaddingValues(16.dp),
        verticalArrangement = Arrangement.spacedBy(16.dp)
    ) {
        item {
            Card(
                shape = RoundedCornerShape(16.dp),
                colors = CardDefaults.cardColors(
                    containerColor = MaterialTheme.colorScheme.surfaceContainerLow
                )
            ) {
                Column(
                    modifier = Modifier.padding(16.dp),
                    verticalArrangement = Arrangement.spacedBy(12.dp)
                ) {
                    Text(
                        text = "Raspberry Pi Server",
                        style = MaterialTheme.typography.titleMedium,
                        fontWeight = FontWeight.SemiBold
                    )
                    OutlinedTextField(
                        value = urlInput,
                        onValueChange = { urlInput = it },
                        label = { Text("Endpoint URL") },
                        placeholder = { Text("http://raspberrypi.local:8000/api/health") },
                        singleLine = true,
                        modifier = Modifier.fillMaxWidth()
                    )
                    OutlinedTextField(
                        value = tokenInput,
                        onValueChange = { tokenInput = it },
                        label = { Text("Bearer Token (optional)") },
                        singleLine = true,
                        visualTransformation = if (showToken) {
                            VisualTransformation.None
                        } else {
                            PasswordVisualTransformation()
                        },
                        trailingIcon = {
                            IconButton(onClick = { showToken = !showToken }) {
                                Icon(
                                    imageVector = if (showToken) {
                                        Icons.Outlined.VisibilityOff
                                    } else {
                                        Icons.Outlined.Visibility
                                    },
                                    contentDescription = "Toggle token visibility"
                                )
                            }
                        },
                        modifier = Modifier.fillMaxWidth()
                    )
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.spacedBy(10.dp)
                    ) {
                        Button(
                            onClick = { onSaveServerConfig(urlInput, tokenInput) },
                            modifier = Modifier.weight(1f)
                        ) {
                            Text("Save")
                        }
                        OutlinedButton(
                            onClick = { onTestConnection(urlInput, tokenInput) },
                            enabled = !uiState.connectionTest.isTesting,
                            modifier = Modifier.weight(1f)
                        ) {
                            if (uiState.connectionTest.isTesting) {
                                CircularProgressIndicator(
                                    modifier = Modifier.size(16.dp),
                                    strokeWidth = 2.dp
                                )
                            } else {
                                Text("Test")
                            }
                        }
                    }
                    AnimatedVisibility(visible = uiState.connectionTest.message != null) {
                        Text(
                            text = uiState.connectionTest.message.orEmpty(),
                            style = MaterialTheme.typography.bodySmall,
                            color = if (uiState.connectionTest.success == true) {
                                StatusSuccess
                            } else {
                                MaterialTheme.colorScheme.error
                            }
                        )
                    }
                }
            }
        }

        item {
            Card(
                shape = RoundedCornerShape(16.dp),
                colors = CardDefaults.cardColors(
                    containerColor = MaterialTheme.colorScheme.surfaceContainerLow
                )
            ) {
                Column(
                    modifier = Modifier.padding(16.dp),
                    verticalArrangement = Arrangement.spacedBy(12.dp)
                ) {
                    Text(
                        text = "Sync Schedule",
                        style = MaterialTheme.typography.titleMedium,
                        fontWeight = FontWeight.SemiBold
                    )
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.SpaceBetween
                    ) {
                        Column(modifier = Modifier.weight(1f)) {
                            Text("Automatic background sync", style = MaterialTheme.typography.bodyMedium)
                            Text(
                                text = "Uses WorkManager to push periodically",
                                style = MaterialTheme.typography.bodySmall,
                                color = MaterialTheme.colorScheme.onSurfaceVariant
                            )
                        }
                        Switch(
                            checked = uiState.settings.autoSyncEnabled,
                            onCheckedChange = onToggleAutoSync
                        )
                    }

                    if (uiState.permissionStatus.isBackgroundReadSupported &&
                        !uiState.permissionStatus.isBackgroundReadGranted
                    ) {
                        Text(
                            text = "Note: Grant Health Connect background read permission so scheduled syncs can run while the app is closed.",
                            style = MaterialTheme.typography.bodySmall,
                            color = StatusWarning
                        )
                    }

                    HorizontalDivider()

                    Text(
                        text = "Interval",
                        style = MaterialTheme.typography.labelLarge
                    )
                    FlowRow(
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                        verticalArrangement = Arrangement.spacedBy(4.dp)
                    ) {
                        SyncSettings.SUPPORTED_INTERVALS_MINUTES.forEach { minutes ->
                            val label = if (minutes < 60) "${minutes}m" else "${minutes / 60}h"
                            FilterChip(
                                selected = uiState.settings.syncIntervalMinutes == minutes,
                                onClick = { onSelectInterval(minutes) },
                                label = { Text(label) }
                            )
                        }
                    }

                    Text(
                        text = "Lookback window",
                        style = MaterialTheme.typography.labelLarge
                    )
                    FlowRow(
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                        verticalArrangement = Arrangement.spacedBy(4.dp)
                    ) {
                        SyncSettings.SUPPORTED_LOOKBACK_DAYS.forEach { days ->
                            FilterChip(
                                selected = uiState.settings.lookbackDays == days,
                                onClick = { onSelectLookback(days) },
                                label = { Text("${days}d") }
                            )
                        }
                    }

                    HorizontalDivider()

                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.SpaceBetween
                    ) {
                        Column(modifier = Modifier.weight(1f)) {
                            Text("Wi-Fi only", style = MaterialTheme.typography.bodyMedium)
                            Text(
                                text = "Only sync when connected to Wi-Fi",
                                style = MaterialTheme.typography.bodySmall,
                                color = MaterialTheme.colorScheme.onSurfaceVariant
                            )
                        }
                        Switch(
                            checked = uiState.settings.requireUnmeteredWifi,
                            onCheckedChange = onToggleUnmeteredWifi
                        )
                    }
                }
            }
        }

        item {
            Card(
                shape = RoundedCornerShape(16.dp),
                colors = CardDefaults.cardColors(
                    containerColor = MaterialTheme.colorScheme.surfaceContainerLow
                )
            ) {
                Column(
                    modifier = Modifier.padding(16.dp),
                    verticalArrangement = Arrangement.spacedBy(12.dp)
                ) {
                    Text(
                        text = "Yearly Step Goal",
                        style = MaterialTheme.typography.titleMedium,
                        fontWeight = FontWeight.SemiBold
                    )
                    Text(
                        text = "Shown as a progress bar on your Raspberry Pi display.",
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant
                    )
                    FlowRow(
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                        verticalArrangement = Arrangement.spacedBy(4.dp)
                    ) {
                        SyncSettings.SUPPORTED_YEARLY_STEP_GOALS.forEach { preset ->
                            FilterChip(
                                selected = uiState.settings.yearlyStepGoal == preset,
                                onClick = {
                                    stepGoalInput = preset.toString()
                                    stepGoalError = null
                                    onSaveYearlyStepGoal(preset)
                                },
                                label = { Text(formatGoalChipLabel(preset)) }
                            )
                        }
                    }
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(10.dp)
                    ) {
                        OutlinedTextField(
                            value = stepGoalInput,
                            onValueChange = { raw ->
                                stepGoalInput = raw.filter { it.isDigit() || it == ',' }
                                stepGoalError = null
                            },
                            label = { Text("Custom steps / year") },
                            singleLine = true,
                            isError = stepGoalError != null,
                            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number),
                            modifier = Modifier.weight(1f)
                        )
                        Button(
                            onClick = {
                                val parsed = stepGoalInput.replace(",", "").toLongOrNull()
                                if (parsed == null ||
                                    parsed < SyncSettings.MIN_YEARLY_STEP_GOAL ||
                                    parsed > SyncSettings.MAX_YEARLY_STEP_GOAL
                                ) {
                                    stepGoalError = "Enter 100,000 – 50,000,000"
                                } else {
                                    stepGoalError = null
                                    onSaveYearlyStepGoal(parsed)
                                }
                            }
                        ) {
                            Text("Save")
                        }
                    }
                    if (stepGoalError != null) {
                        Text(
                            text = stepGoalError.orEmpty(),
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.error
                        )
                    }
                    if (uiState.permissionStatus.isHistoryReadSupported &&
                        !uiState.permissionStatus.isHistoryReadGranted
                    ) {
                        Text(
                            text = "Note: Tap Request under Health Connect Permissions to grant historical data access for full-year YTD totals (beyond 30 days).",
                            style = MaterialTheme.typography.bodySmall,
                            color = StatusWarning
                        )
                    }
                }
            }
        }

        item {
            val weatherState = uiState.weatherControl
            Card(
                shape = RoundedCornerShape(16.dp),
                colors = CardDefaults.cardColors(
                    containerColor = MaterialTheme.colorScheme.surfaceContainerLow
                )
            ) {
                Column(
                    modifier = Modifier.padding(16.dp),
                    verticalArrangement = Arrangement.spacedBy(10.dp)
                ) {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.SpaceBetween
                    ) {
                        Column(modifier = Modifier.weight(1f)) {
                            Text(
                                text = "Weather Forecast Location",
                                style = MaterialTheme.typography.titleMedium,
                                fontWeight = FontWeight.SemiBold
                            )
                            Text(
                                text = "Shown on the Pi Clock Face and Calendar views",
                                style = MaterialTheme.typography.bodySmall,
                                color = MaterialTheme.colorScheme.onSurfaceVariant
                            )
                        }
                        if (weatherState.location != null) {
                            TextButton(
                                onClick = onClearWeatherLocation,
                                enabled = !weatherState.isSaving
                            ) {
                                Text("Clear")
                            }
                        }
                    }

                    if (weatherState.location != null) {
                        Surface(
                            shape = RoundedCornerShape(10.dp),
                            color = MaterialTheme.colorScheme.surfaceContainerHigh
                        ) {
                            Row(
                                modifier = Modifier
                                    .fillMaxWidth()
                                    .padding(horizontal = 12.dp, vertical = 10.dp),
                                verticalAlignment = Alignment.CenterVertically,
                                horizontalArrangement = Arrangement.spacedBy(8.dp)
                            ) {
                                Icon(
                                    imageVector = Icons.Outlined.LocationOn,
                                    contentDescription = null,
                                    tint = MaterialTheme.colorScheme.primary,
                                    modifier = Modifier.size(18.dp)
                                )
                                Column(modifier = Modifier.weight(1f)) {
                                    Text(
                                        text = weatherState.location.name,
                                        style = MaterialTheme.typography.bodyMedium,
                                        fontWeight = FontWeight.SemiBold
                                    )
                                    Text(
                                        text = String.format(
                                            Locale.US,
                                            "%.4f, %.4f • Open-Meteo (°F)",
                                            weatherState.location.latitude,
                                            weatherState.location.longitude
                                        ),
                                        style = MaterialTheme.typography.bodySmall,
                                        color = MaterialTheme.colorScheme.onSurfaceVariant
                                    )
                                }
                            }
                        }
                    }

                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(10.dp)
                    ) {
                        OutlinedTextField(
                            value = weatherQueryInput,
                            onValueChange = { weatherQueryInput = it },
                            label = { Text("City, State or ZIP") },
                            placeholder = { Text("e.g., Columbus, OH") },
                            singleLine = true,
                            modifier = Modifier.weight(1f)
                        )
                        Button(
                            onClick = {
                                onSaveWeatherLocation(weatherQueryInput) {
                                    weatherQueryInput = ""
                                }
                            },
                            enabled = !weatherState.isSaving && weatherQueryInput.isNotBlank()
                        ) {
                            if (weatherState.isSaving) {
                                CircularProgressIndicator(
                                    modifier = Modifier.size(16.dp),
                                    strokeWidth = 2.dp,
                                    color = MaterialTheme.colorScheme.onPrimary
                                )
                            } else {
                                Text("Save")
                            }
                        }
                    }

                    AnimatedVisibility(visible = weatherState.errorMessage != null) {
                        Text(
                            text = weatherState.errorMessage.orEmpty(),
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.error
                        )
                    }
                }
            }
        }

        item {
            val trafficState = uiState.trafficMapControl
            val currentZoom = trafficState.config.zoom
            val zoomOptions = listOf(
                9 to "z9 Regional",
                10 to "z10 Wide",
                11 to "z11 Metro",
                12 to "z12 City",
                13 to "z13 Local",
                14 to "z14 Street"
            )
            Card(
                shape = RoundedCornerShape(16.dp),
                colors = CardDefaults.cardColors(
                    containerColor = MaterialTheme.colorScheme.surfaceContainerLow
                )
            ) {
                Column(
                    modifier = Modifier.padding(16.dp),
                    verticalArrangement = Arrangement.spacedBy(10.dp)
                ) {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.SpaceBetween
                    ) {
                        Row(
                            verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.spacedBy(8.dp)
                        ) {
                            Icon(
                                imageVector = Icons.Outlined.Map,
                                contentDescription = null,
                                tint = MaterialTheme.colorScheme.primary,
                                modifier = Modifier.size(20.dp)
                            )
                            Text(
                                text = "Traffic Map Zoom",
                                style = MaterialTheme.typography.titleMedium,
                                fontWeight = FontWeight.SemiBold
                            )
                        }
                        if (trafficState.isLoading || trafficState.isSaving) {
                            CircularProgressIndicator(
                                modifier = Modifier.size(16.dp),
                                strokeWidth = 2.dp
                            )
                        } else {
                            Text(
                                text = if (trafficState.config.configured) {
                                    "TomTom Live • z$currentZoom"
                                } else {
                                    "Base Map • z$currentZoom"
                                },
                                style = MaterialTheme.typography.labelMedium,
                                color = MaterialTheme.colorScheme.onSurfaceVariant
                            )
                        }
                    }

                    Text(
                        text = "Controls the Button 4 Traffic & Alerts map zoom level centered on your Weather Location.",
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant
                    )

                    FlowRow(
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                        verticalArrangement = Arrangement.spacedBy(4.dp)
                    ) {
                        zoomOptions.forEach { (zoomLevel, label) ->
                            FilterChip(
                                selected = currentZoom == zoomLevel,
                                onClick = {
                                    if (!trafficState.isSaving && currentZoom != zoomLevel) {
                                        onSaveTrafficMapZoom(zoomLevel)
                                    }
                                },
                                enabled = !trafficState.isSaving,
                                label = { Text(label) }
                            )
                        }
                    }

                    AnimatedVisibility(visible = trafficState.errorMessage != null) {
                        Text(
                            text = trafficState.errorMessage.orEmpty(),
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.error
                        )
                    }
                }
            }
        }

        item {
            val workoutState = uiState.workoutControl
            val workoutConfig = workoutState.config
            val workoutConfigured = workoutConfig?.configured == true
            val workoutRefreshOptions = listOf(300, 600, 900, 1800, 3600)
            Card(
                shape = RoundedCornerShape(16.dp),
                colors = CardDefaults.cardColors(
                    containerColor = MaterialTheme.colorScheme.surfaceContainerLow
                )
            ) {
                Column(
                    modifier = Modifier.padding(16.dp),
                    verticalArrangement = Arrangement.spacedBy(10.dp)
                ) {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.SpaceBetween
                    ) {
                        Column(modifier = Modifier.weight(1f)) {
                            Text(
                                text = "Workout Plan (Google Sheets)",
                                style = MaterialTheme.typography.titleMedium,
                                fontWeight = FontWeight.SemiBold
                            )
                            Text(
                                text = "Button 3 toggle • Today's plan & next workout preview",
                                style = MaterialTheme.typography.bodySmall,
                                color = MaterialTheme.colorScheme.onSurfaceVariant
                            )
                        }
                        if (workoutConfigured) {
                            Row(verticalAlignment = Alignment.CenterVertically) {
                                IconButton(
                                    onClick = onRefreshWorkout,
                                    enabled = !workoutState.isRefreshing && !workoutState.isSaving
                                ) {
                                    if (workoutState.isRefreshing) {
                                        CircularProgressIndicator(
                                            modifier = Modifier.size(18.dp),
                                            strokeWidth = 2.dp
                                        )
                                    } else {
                                        Icon(
                                            imageVector = Icons.Outlined.Refresh,
                                            contentDescription = "Refresh workout sheet on Pi"
                                        )
                                    }
                                }
                                if (!workoutConfig.envManaged) {
                                    TextButton(
                                        onClick = onClearWorkoutConfig,
                                        enabled = !workoutState.isSaving && !workoutState.isRefreshing
                                    ) {
                                        Text("Clear")
                                    }
                                }
                            }
                        }
                    }

                    if (workoutConfigured) {
                        Surface(
                            shape = RoundedCornerShape(10.dp),
                            color = MaterialTheme.colorScheme.surfaceContainerHigh
                        ) {
                            Row(
                                modifier = Modifier
                                    .fillMaxWidth()
                                    .padding(horizontal = 12.dp, vertical = 10.dp),
                                verticalAlignment = Alignment.CenterVertically,
                                horizontalArrangement = Arrangement.spacedBy(10.dp)
                            ) {
                                Icon(
                                    imageVector = Icons.Outlined.FitnessCenter,
                                    contentDescription = null,
                                    tint = MaterialTheme.colorScheme.primary,
                                    modifier = Modifier.size(18.dp)
                                )
                                Column(
                                    modifier = Modifier.weight(1f),
                                    verticalArrangement = Arrangement.spacedBy(2.dp)
                                ) {
                                    Text(
                                        text = workoutConfig.sheetName.ifBlank { "Workout Plan" },
                                        style = MaterialTheme.typography.bodyMedium,
                                        fontWeight = FontWeight.SemiBold,
                                        maxLines = 1,
                                        overflow = TextOverflow.Ellipsis
                                    )
                                    val metaParts = buildList {
                                        if (workoutConfig.urlHost.isNotBlank()) add(workoutConfig.urlHost)
                                        add("Refreshes every ${workoutConfig.refreshSeconds / 60}m")
                                        val parsedDays = workoutState.preview?.totalParsedDays ?: 0
                                        if (parsedDays > 0) add("$parsedDays days")
                                    }
                                    Text(
                                        text = metaParts.joinToString(" • "),
                                        style = MaterialTheme.typography.bodySmall,
                                        color = MaterialTheme.colorScheme.onSurfaceVariant
                                    )
                                    val preview = workoutState.preview
                                    if (preview != null && preview.error == null) {
                                        val todaySummary = preview.today?.let { t ->
                                            if (t.hasWorkout) {
                                                val detail = if (t.liftCount > 0) {
                                                    "${t.completedLiftCount}/${t.liftCount} lifts"
                                                } else {
                                                    "Cardio"
                                                }
                                                "Today: ${t.focus.ifBlank { "Workout" }} ($detail)"
                                            } else {
                                                "Today: Rest Day"
                                            }
                                        }
                                        val nextSummary = preview.nextWorkout?.let { n ->
                                            val whenLbl = n.relativeLabel ?: n.weekdayShort
                                            "Next: ${n.weekdayShort} ($whenLbl)"
                                        }
                                        val summaryLine = listOfNotNull(todaySummary, nextSummary)
                                            .joinToString(" • ")
                                        if (summaryLine.isNotBlank()) {
                                            Text(
                                                text = summaryLine,
                                                style = MaterialTheme.typography.labelSmall,
                                                color = MaterialTheme.colorScheme.primary
                                            )
                                        }
                                    }
                                }
                            }
                        }
                    }

                    OutlinedTextField(
                        value = workoutSheetNameInput,
                        onValueChange = { workoutSheetNameInput = it },
                        label = { Text("Sheet title") },
                        placeholder = { Text("Compound Progression and Cardio") },
                        singleLine = true,
                        modifier = Modifier.fillMaxWidth()
                    )

                    OutlinedTextField(
                        value = workoutUrlInput,
                        onValueChange = { workoutUrlInput = it },
                        label = { Text("Google Sheets link or CSV URL") },
                        placeholder = { Text("https://docs.google.com/spreadsheets/d/…") },
                        singleLine = true,
                        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri),
                        modifier = Modifier.fillMaxWidth()
                    )

                    Text(
                        text = "Pi refresh interval",
                        style = MaterialTheme.typography.labelMedium,
                        color = MaterialTheme.colorScheme.onSurfaceVariant
                    )
                    FlowRow(
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                        verticalArrangement = Arrangement.spacedBy(4.dp)
                    ) {
                        workoutRefreshOptions.forEach { sec ->
                            val label = if (sec >= 3600) "${sec / 3600}h" else "${sec / 60}m"
                            FilterChip(
                                selected = workoutRefreshSeconds == sec,
                                onClick = { workoutRefreshSeconds = sec },
                                label = { Text(label) }
                            )
                        }
                    }

                    Button(
                        onClick = {
                            onSaveWorkoutConfig(
                                workoutUrlInput,
                                workoutSheetNameInput,
                                workoutRefreshSeconds
                            ) {
                                workoutUrlInput = ""
                            }
                        },
                        enabled = !workoutState.isSaving && workoutUrlInput.isNotBlank(),
                        modifier = Modifier.fillMaxWidth()
                    ) {
                        if (workoutState.isSaving) {
                            CircularProgressIndicator(
                                modifier = Modifier.size(16.dp),
                                strokeWidth = 2.dp,
                                color = MaterialTheme.colorScheme.onPrimary
                            )
                            Spacer(modifier = Modifier.width(8.dp))
                            Text("Saving & syncing sheet...")
                        } else {
                            Text(if (workoutConfigured) "Update & Sync Sheet" else "Save & Sync Sheet")
                        }
                    }

                    Text(
                        text = "Share as 'Anyone with the link can view' or File → Share → Publish to web → CSV.",
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant
                    )

                    AnimatedVisibility(visible = workoutState.errorMessage != null) {
                        Text(
                            text = workoutState.errorMessage.orEmpty(),
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.error
                        )
                    }
                }
            }
        }

        item {
            Card(
                shape = RoundedCornerShape(16.dp),
                colors = CardDefaults.cardColors(
                    containerColor = MaterialTheme.colorScheme.surfaceContainerLow
                )
            ) {
                Column(
                    modifier = Modifier.padding(16.dp),
                    verticalArrangement = Arrangement.spacedBy(10.dp)
                ) {
                    Text(
                        text = "Metrics to Sync",
                        style = MaterialTheme.typography.titleMedium,
                        fontWeight = FontWeight.SemiBold
                    )
                    MetricCategory.entries.forEachIndexed { index, category ->
                        if (index > 0) HorizontalDivider()
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.SpaceBetween
                        ) {
                            Column(modifier = Modifier.weight(1f).padding(end = 8.dp)) {
                                Text(
                                    text = category.label,
                                    style = MaterialTheme.typography.bodyMedium
                                )
                                Text(
                                    text = category.description,
                                    style = MaterialTheme.typography.bodySmall,
                                    color = MaterialTheme.colorScheme.onSurfaceVariant
                                )
                            }
                            Switch(
                                checked = category in uiState.settings.enabledMetrics,
                                onCheckedChange = { checked -> onToggleMetric(category, checked) }
                            )
                        }
                    }
                }
            }
        }

        item {
            Card(
                shape = RoundedCornerShape(16.dp),
                colors = CardDefaults.cardColors(
                    containerColor = MaterialTheme.colorScheme.surfaceContainerLow
                )
            ) {
                Column(
                    modifier = Modifier.padding(16.dp),
                    verticalArrangement = Arrangement.spacedBy(10.dp)
                ) {
                    Text(
                        text = "Health Connect Permissions",
                        style = MaterialTheme.typography.titleMedium,
                        fontWeight = FontWeight.SemiBold
                    )
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.spacedBy(10.dp)
                    ) {
                        Button(
                            onClick = onRequestHealthPermissions,
                            modifier = Modifier.weight(1f)
                        ) {
                            Text("Request")
                        }
                        OutlinedButton(
                            onClick = onOpenHealthConnectSettings,
                            modifier = Modifier.weight(1f)
                        ) {
                            Text("Manage")
                        }
                    }
                }
            }
        }

        item {
            val batteryLabel = if (uiState.ignoringBatteryOptimizations) {
                "Battery: Unrestricted"
            } else {
                "Battery: Optimized"
            }
            val alarmLabel = if (uiState.canScheduleExactAlarms) {
                "Exact Alarms: Allowed"
            } else {
                "Exact Alarms: Restricted"
            }
            Column(
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(vertical = 6.dp),
                horizontalAlignment = Alignment.CenterHorizontally,
                verticalArrangement = Arrangement.spacedBy(2.dp)
            ) {
                Text(
                    text = "HealthBridge Android v${BuildConfig.VERSION_NAME} (build ${BuildConfig.VERSION_CODE})",
                    style = MaterialTheme.typography.labelMedium,
                    color = MaterialTheme.colorScheme.onSurfaceVariant
                )
                Text(
                    text = "$batteryLabel • $alarmLabel",
                    style = MaterialTheme.typography.labelSmall,
                    color = if (uiState.ignoringBatteryOptimizations && uiState.canScheduleExactAlarms) {
                        StatusSuccess
                    } else {
                        StatusWarning
                    }
                )
            }
        }
    }
}

/** Calendars tab allowing the user to list, add, and remove Google / Outlook / iCal feeds on the Pi. */
@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun CalendarsContent(
    uiState: HealthBridgeUiState,
    contentPadding: PaddingValues,
    onRefreshCalendars: () -> Unit,
    onAddCalendar: (String, String, () -> Unit) -> Unit,
    onRemoveCalendar: (CalendarSource) -> Unit,
    onRequestLocalNetworkPermission: () -> Unit,
    onOpenSettings: () -> Unit
) {
    val state = uiState.calendarControl
    var labelInput by rememberSaveable { mutableStateOf("") }
    var urlInput by rememberSaveable { mutableStateOf("") }
    val presetLabels = remember { listOf("Personal", "Work", "Outlook", "Family") }

    LazyColumn(
        contentPadding = PaddingValues(
            start = 16.dp,
            end = 16.dp,
            top = contentPadding.calculateTopPadding() + 12.dp,
            bottom = contentPadding.calculateBottomPadding() + 24.dp
        ),
        verticalArrangement = Arrangement.spacedBy(14.dp),
        modifier = Modifier.fillMaxSize()
    ) {
        if (uiState.requiresLocalNetworkPermission && !uiState.localNetworkPermissionGranted) {
            item {
                ActionCard(
                    icon = Icons.Outlined.WifiFind,
                    title = "Local Network Access Needed",
                    description = "Grant Local Network access so the app can manage calendars on your Raspberry Pi.",
                    buttonLabel = "Allow Local Network",
                    containerColor = MaterialTheme.colorScheme.tertiaryContainer,
                    onClick = onRequestLocalNetworkPermission
                )
            }
        }

        item {
            Card(
                shape = RoundedCornerShape(16.dp),
                colors = CardDefaults.cardColors(
                    containerColor = MaterialTheme.colorScheme.surfaceContainerLow
                ),
                modifier = Modifier.fillMaxWidth()
            ) {
                Column(
                    modifier = Modifier.padding(16.dp),
                    verticalArrangement = Arrangement.spacedBy(10.dp)
                ) {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.SpaceBetween
                    ) {
                        Column(modifier = Modifier.weight(1f)) {
                            Text(
                                text = "Pi Calendar Feeds",
                                style = MaterialTheme.typography.titleMedium,
                                fontWeight = FontWeight.SemiBold
                            )
                            Text(
                                text = "Shown on Button 4 (Today + 7-Day Week)",
                                style = MaterialTheme.typography.bodySmall,
                                color = MaterialTheme.colorScheme.onSurfaceVariant
                            )
                        }
                        TextButton(
                            onClick = onRefreshCalendars,
                            enabled = !state.isLoading
                        ) {
                            if (state.isLoading) {
                                CircularProgressIndicator(
                                    modifier = Modifier.size(14.dp),
                                    strokeWidth = 2.dp
                                )
                                Spacer(modifier = Modifier.width(6.dp))
                            }
                            Text("Refresh")
                        }
                    }

                    AnimatedVisibility(visible = state.errorMessage != null) {
                        Surface(
                            shape = RoundedCornerShape(10.dp),
                            color = MaterialTheme.colorScheme.errorContainer
                        ) {
                            Row(
                                modifier = Modifier
                                    .fillMaxWidth()
                                    .padding(horizontal = 12.dp, vertical = 10.dp),
                                verticalAlignment = Alignment.CenterVertically,
                                horizontalArrangement = Arrangement.spacedBy(8.dp)
                            ) {
                                Icon(
                                    imageVector = Icons.Outlined.ErrorOutline,
                                    contentDescription = null,
                                    tint = MaterialTheme.colorScheme.onErrorContainer,
                                    modifier = Modifier.size(18.dp)
                                )
                                Text(
                                    text = state.errorMessage.orEmpty(),
                                    style = MaterialTheme.typography.bodySmall,
                                    color = MaterialTheme.colorScheme.onErrorContainer,
                                    modifier = Modifier.weight(1f)
                                )
                            }
                        }
                    }

                    if (state.isLoading && !state.hasLoaded) {
                        Row(
                            modifier = Modifier
                                .fillMaxWidth()
                                .padding(vertical = 12.dp),
                            horizontalArrangement = Arrangement.Center,
                            verticalAlignment = Alignment.CenterVertically
                        ) {
                            CircularProgressIndicator(
                                modifier = Modifier.size(20.dp),
                                strokeWidth = 2.dp
                            )
                            Spacer(modifier = Modifier.width(10.dp))
                            Text(
                                text = "Loading calendars from Raspberry Pi...",
                                style = MaterialTheme.typography.bodySmall,
                                color = MaterialTheme.colorScheme.onSurfaceVariant
                            )
                        }
                    } else if (state.calendars.isEmpty()) {
                        Surface(
                            shape = RoundedCornerShape(12.dp),
                            color = MaterialTheme.colorScheme.surfaceContainerHigh
                        ) {
                            Column(
                                modifier = Modifier
                                    .fillMaxWidth()
                                    .padding(14.dp),
                                verticalArrangement = Arrangement.spacedBy(4.dp)
                            ) {
                                Text(
                                    text = "No calendars added yet",
                                    style = MaterialTheme.typography.bodyMedium,
                                    fontWeight = FontWeight.Medium
                                )
                                Text(
                                    text = "Add a Google Calendar, Outlook / Microsoft 365, or iCloud iCal (.ics) link below.",
                                    style = MaterialTheme.typography.bodySmall,
                                    color = MaterialTheme.colorScheme.onSurfaceVariant
                                )
                            }
                        }
                    } else {
                        state.calendars.forEachIndexed { index, source ->
                            if (index > 0) HorizontalDivider()
                            Row(
                                modifier = Modifier
                                    .fillMaxWidth()
                                    .padding(vertical = 4.dp),
                                verticalAlignment = Alignment.CenterVertically,
                                horizontalArrangement = Arrangement.spacedBy(10.dp)
                            ) {
                                Icon(
                                    imageVector = Icons.Outlined.CalendarMonth,
                                    contentDescription = null,
                                    tint = MaterialTheme.colorScheme.primary
                                )
                                Column(modifier = Modifier.weight(1f)) {
                                    Text(
                                        text = source.label,
                                        style = MaterialTheme.typography.bodyMedium,
                                        fontWeight = FontWeight.SemiBold,
                                        maxLines = 1,
                                        overflow = TextOverflow.Ellipsis
                                    )
                                    Text(
                                        text = source.provider,
                                        style = MaterialTheme.typography.labelSmall,
                                        color = MaterialTheme.colorScheme.secondary
                                    )
                                    if (source.urlPreview.isNotBlank()) {
                                        Text(
                                            text = source.urlPreview,
                                            style = MaterialTheme.typography.bodySmall,
                                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                                            maxLines = 1,
                                            overflow = TextOverflow.Ellipsis
                                        )
                                    }
                                }
                                if (source.removable) {
                                    val isDeleting = state.deletingId == source.id
                                    IconButton(
                                        onClick = { onRemoveCalendar(source) },
                                        enabled = !isDeleting && !state.isSaving
                                    ) {
                                        if (isDeleting) {
                                            CircularProgressIndicator(
                                                modifier = Modifier.size(18.dp),
                                                strokeWidth = 2.dp
                                            )
                                        } else {
                                            Icon(
                                                imageVector = Icons.Outlined.DeleteOutline,
                                                contentDescription = "Remove ${source.label}",
                                                tint = MaterialTheme.colorScheme.error
                                            )
                                        }
                                    }
                                } else {
                                    Text(
                                        text = "Env",
                                        style = MaterialTheme.typography.labelSmall,
                                        color = MaterialTheme.colorScheme.onSurfaceVariant
                                    )
                                }
                            }
                        }
                    }

                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        Text(
                            text = uiState.settings.serverUrl,
                            style = MaterialTheme.typography.labelSmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis,
                            modifier = Modifier.weight(1f)
                        )
                        TextButton(onClick = onOpenSettings) {
                            Text("Server")
                        }
                    }
                }
            }
        }

        item {
            Card(
                shape = RoundedCornerShape(16.dp),
                colors = CardDefaults.cardColors(
                    containerColor = MaterialTheme.colorScheme.surfaceContainerLow
                ),
                modifier = Modifier.fillMaxWidth()
            ) {
                Column(
                    modifier = Modifier.padding(16.dp),
                    verticalArrangement = Arrangement.spacedBy(10.dp)
                ) {
                    Text(
                        text = "Add Calendar Feed",
                        style = MaterialTheme.typography.titleMedium,
                        fontWeight = FontWeight.SemiBold
                    )
                    Text(
                        text = "Works with Google Calendar, Outlook / Microsoft 365, and Apple iCloud .ics links.",
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant
                    )
                    FlowRow(
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                        verticalArrangement = Arrangement.spacedBy(4.dp)
                    ) {
                        presetLabels.forEach { preset ->
                            FilterChip(
                                selected = labelInput.equals(preset, ignoreCase = true),
                                onClick = { labelInput = preset },
                                label = { Text(preset) }
                            )
                        }
                    }
                    OutlinedTextField(
                        value = labelInput,
                        onValueChange = { labelInput = it },
                        label = { Text("Calendar Name (optional)") },
                        placeholder = { Text("e.g., Personal or Work Outlook") },
                        singleLine = true,
                        modifier = Modifier.fillMaxWidth()
                    )
                    OutlinedTextField(
                        value = urlInput,
                        onValueChange = { urlInput = it },
                        label = { Text("Secret iCal (.ics) URL") },
                        placeholder = { Text("https://... or webcal://...") },
                        singleLine = true,
                        modifier = Modifier.fillMaxWidth()
                    )
                    Button(
                        onClick = {
                            onAddCalendar(labelInput, urlInput) {
                                labelInput = ""
                                urlInput = ""
                            }
                        },
                        enabled = !state.isSaving && urlInput.isNotBlank(),
                        modifier = Modifier.fillMaxWidth()
                    ) {
                        if (state.isSaving) {
                            CircularProgressIndicator(
                                modifier = Modifier.size(18.dp),
                                strokeWidth = 2.dp,
                                color = MaterialTheme.colorScheme.onPrimary
                            )
                            Spacer(modifier = Modifier.width(8.dp))
                            Text("Saving to Pi...")
                        } else {
                            Icon(
                                imageVector = Icons.Outlined.Add,
                                contentDescription = null,
                                modifier = Modifier.size(18.dp)
                            )
                            Spacer(modifier = Modifier.width(6.dp))
                            Text("Add Calendar")
                        }
                    }
                }
            }
        }

        item {
            Card(
                shape = RoundedCornerShape(16.dp),
                colors = CardDefaults.cardColors(
                    containerColor = MaterialTheme.colorScheme.surfaceContainerLow
                ),
                modifier = Modifier.fillMaxWidth()
            ) {
                Column(
                    modifier = Modifier.padding(16.dp),
                    verticalArrangement = Arrangement.spacedBy(8.dp)
                ) {
                    Text(
                        text = "Where to Copy Your .ics Link",
                        style = MaterialTheme.typography.titleSmall,
                        fontWeight = FontWeight.SemiBold
                    )
                    Text(
                        text = "Google Calendar (web): Settings → Select calendar → Integrate calendar → copy \"Secret address in iCal format\".",
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant
                    )
                    Text(
                        text = "Outlook / Microsoft 365 (web): Settings → Calendar → Shared calendars → Publish a calendar → choose \"Can view all details\" → Publish → copy the ICS link.",
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant
                    )
                }
            }
        }
    }
}

/** Formats a yearly step goal preset into a compact chip label (e.g., `3_650_000` -> `"3.65M"`). */
private fun formatGoalChipLabel(goal: Long): String {
    val millions = goal / 1_000_000.0
    return if (goal % 1_000_000L == 0L) {
        "${goal / 1_000_000L}M"
    } else {
        String.format(Locale.US, "%.2f", millions).trimEnd('0').trimEnd('.') + "M"
    }
}

/** Formats an epoch millisecond timestamp into a short local date/time string (e.g., `"Dec 26, 12:05 PM"`). */
private fun formatTimestamp(epochMs: Long): String {
    val formatter = DateTimeFormatter.ofPattern("MMM d, h:mm a", Locale.getDefault())
    return Instant.ofEpochMilli(epochMs)
        .atZone(ZoneId.systemDefault())
        .format(formatter)
}

/** Design-time Compose Preview rendering the populated Bridge dashboard with sample data. */
@Preview(showBackground = true)
@Composable
private fun HealthBridgeDashboardPreview() {
    HealthBridgeTheme {
        HealthBridgeScreen(
            uiState = HealthBridgeUiState(
                settings = SyncSettings(
                    serverUrl = "http://raspberrypi.local:8000/api/health",
                    apiToken = "secret",
                    autoSyncEnabled = true,
                    syncIntervalMinutes = 60,
                    lastSync = SyncResultSnapshot(
                        timestampEpochMs = 1798138200000L,
                        success = true,
                        httpStatusCode = 200,
                        recordCount = 148,
                        message = "Uploaded 148 records (HTTP 200)",
                        trigger = "Background"
                    ),
                    syncHistory = listOf(
                        SyncResultSnapshot(
                            timestampEpochMs = 1798138200000L,
                            success = true,
                            httpStatusCode = 200,
                            recordCount = 148,
                            message = "Uploaded 148 records (HTTP 200)",
                            trigger = "Background"
                        ),
                        SyncResultSnapshot(
                            timestampEpochMs = 1798134600000L,
                            success = false,
                            message = "Connection failed: ConnectException",
                            trigger = "Background (retry 1)"
                        ),
                        SyncResultSnapshot(
                            timestampEpochMs = 1798131000000L,
                            success = true,
                            httpStatusCode = 200,
                            recordCount = 132,
                            message = "Uploaded 132 records (HTTP 200)",
                            trigger = "Manual"
                        )
                    )
                ),
                permissionStatus = PermissionStatus(
                    availability = HealthConnectAvailability.AVAILABLE,
                    grantedPermissions = setOf("granted"),
                    missingCategoryPermissions = emptySet(),
                    isBackgroundReadSupported = true,
                    isBackgroundReadGranted = true
                ),
                latestSummary = HealthSummary(
                    steps = 8420,
                    distanceMeters = 6350.0,
                    activeCaloriesKcal = 412.0,
                    totalCaloriesKcal = 2180.0,
                    latestHeartRateBpm = 68,
                    latestRestingHeartRateBpm = 58,
                    latestSpo2Percent = 98.0,
                    lastSleepMinutes = 452,
                    latestWeightKg = 76.4,
                    latestBodyFatPercent = 17.8,
                    workoutCount = 2
                )
            ),
            onSyncNow = {},
            onRefresh = {},
            onRequestHealthPermissions = {},
            onOpenHealthConnectSettings = {},
            onInstallOrUpdateHealthConnect = {},
            onRequestLocalNetworkPermission = {},
            onRequestIgnoreBatteryOptimizations = {},
            onRequestExactAlarmPermission = {},
            onSaveServerConfig = { _, _ -> },
            onTestConnection = { _, _ -> },
            onToggleAutoSync = {},
            onSelectInterval = {},
            onSelectLookback = {},
            onToggleUnmeteredWifi = {},
            onToggleMetric = { _, _ -> },
            onSaveYearlyStepGoal = {},
            onLoadCalendars = {},
            onAddCalendar = { _, _, _ -> },
            onRemoveCalendar = {},
            onLoadWeatherLocation = {},
            onSaveWeatherLocation = { _, _ -> },
            onClearWeatherLocation = {},
            onLoadTrafficMapConfig = {},
            onSaveTrafficMapZoom = {},
            onLoadWorkoutConfig = {},
            onSaveWorkoutConfig = { _, _, _, _ -> },
            onRefreshWorkout = {},
            onClearWorkoutConfig = {},
            onClearSyncLog = {},
            onDismissBanner = {}
        )
    }
}

/** Design-time Compose Preview rendering the Calendars tab with Google and Outlook feeds. */
@Preview(showBackground = true)
@Composable
private fun CalendarsTabPreview() {
    HealthBridgeTheme(darkTheme = true) {
        CalendarsContent(
            uiState = HealthBridgeUiState(
                settings = SyncSettings(serverUrl = "http://192.168.1.127:8000/api/health"),
                calendarControl = CalendarControlState(
                    hasLoaded = true,
                    calendars = listOf(
                        CalendarSource(
                            id = "112233445566",
                            label = "Personal",
                            provider = "Google Calendar",
                            urlPreview = "https://calendar.google.com/…/basic.ics",
                            removable = true
                        ),
                        CalendarSource(
                            id = "aabbccddeeff",
                            label = "Work Outlook",
                            provider = "Outlook / Microsoft 365",
                            urlPreview = "https://outlook.office365.com/…/calendar.ics",
                            removable = true
                        )
                    )
                )
            ),
            contentPadding = PaddingValues(0.dp),
            onRefreshCalendars = {},
            onAddCalendar = { _, _, _ -> },
            onRemoveCalendar = {},
            onRequestLocalNetworkPermission = {},
            onOpenSettings = {}
        )
    }
}
