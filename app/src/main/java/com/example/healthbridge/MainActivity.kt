package com.example.healthbridge

import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.activity.viewModels
import androidx.compose.runtime.getValue
import androidx.core.content.ContextCompat
import androidx.core.net.toUri
import androidx.health.connect.client.HealthConnectClient
import androidx.health.connect.client.PermissionController
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.example.healthbridge.data.health.HealthConnectRepository
import com.example.healthbridge.ui.HealthBridgeScreen
import com.example.healthbridge.ui.HealthBridgeViewModel
import com.example.healthbridge.ui.theme.HealthBridgeTheme

/**
 * Single-activity host for the HealthBridge Jetpack Compose UI.
 *
 * Bridges platform Activity Result launchers (Health Connect permissions and Android 17+
 * Local Network Access) with [HealthBridgeViewModel].
 */
class MainActivity : ComponentActivity() {

    /** Android 17 (API 37)+ enforces runtime Local Network Protection before LAN HTTP calls succeed. */
    private val requiresLocalNetworkPermission: Boolean
        get() = Build.VERSION.SDK_INT >= 37

    private val viewModel: HealthBridgeViewModel by viewModels {
        val app = application as HealthBridgeApp
        HealthBridgeViewModel.Factory(
            container = app.container,
            requiresLocalNetworkPermission = requiresLocalNetworkPermission,
            initialLocalNetworkGranted = isLocalNetworkPermissionGranted()
        )
    }

    /** Launches the system Health Connect permission sheet and refreshes UI state afterward. */
    private val requestHealthPermissionsLauncher = registerForActivityResult(
        PermissionController.createRequestPermissionResultContract()
    ) {
        viewModel.refreshState(isLocalNetworkPermissionGranted())
    }

    /** Requests Android 17's `ACCESS_LOCAL_NETWORK` permission so LAN calls to the Pi are allowed. */
    private val requestLocalNetworkLauncher = registerForActivityResult(
        ActivityResultContracts.RequestPermission()
    ) { granted ->
        viewModel.onLocalNetworkPermissionState(granted)
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()

        setContent {
            HealthBridgeTheme {
                val uiState by viewModel.uiState.collectAsStateWithLifecycle()
                HealthBridgeScreen(
                    uiState = uiState,
                    onSyncNow = viewModel::syncNow,
                    onRefresh = { viewModel.refreshState(isLocalNetworkPermissionGranted()) },
                    onRequestHealthPermissions = ::launchHealthPermissions,
                    onOpenHealthConnectSettings = ::openHealthConnectSettings,
                    onInstallOrUpdateHealthConnect = ::openHealthConnectPlayStore,
                    onRequestLocalNetworkPermission = ::requestLocalNetworkAccess,
                    onSaveServerConfig = viewModel::saveServerConfig,
                    onTestConnection = viewModel::testConnection,
                    onToggleAutoSync = viewModel::setAutoSyncEnabled,
                    onSelectInterval = viewModel::setSyncIntervalMinutes,
                    onSelectLookback = viewModel::setLookbackDays,
                    onToggleUnmeteredWifi = viewModel::setRequireUnmeteredWifi,
                    onToggleMetric = viewModel::setMetricEnabled,
                    onSaveYearlyStepGoal = viewModel::setYearlyStepGoal,
                    onLoadCalendars = viewModel::loadCalendars,
                    onAddCalendar = viewModel::addCalendar,
                    onRemoveCalendar = viewModel::removeCalendar,
                    onLoadWeatherLocation = viewModel::loadWeatherLocation,
                    onSaveWeatherLocation = viewModel::saveWeatherLocation,
                    onClearWeatherLocation = viewModel::clearWeatherLocation,
                    onLoadTrafficMapConfig = viewModel::loadTrafficMapConfig,
                    onSaveTrafficMapZoom = viewModel::saveTrafficMapZoom,
                    onLoadWorkoutConfig = viewModel::loadWorkoutConfig,
                    onSaveWorkoutConfig = viewModel::saveWorkoutConfig,
                    onRefreshWorkout = viewModel::refreshWorkoutOnPi,
                    onClearWorkoutConfig = viewModel::clearWorkoutConfig,
                    onClearSyncLog = viewModel::clearSyncLog,
                    onDismissBanner = viewModel::clearBanner
                )
            }
        }
    }

    /** Re-checks Health Connect and LAN permissions whenever the user returns from system settings. */
    override fun onResume() {
        super.onResume()
        viewModel.refreshState(isLocalNetworkPermissionGranted())
    }

    /** Requests all enabled Health Connect category, background, and history read permissions. */
    private fun launchHealthPermissions() {
        val permissions = viewModel.requestablePermissions(includeBackground = true)
        if (permissions.isNotEmpty()) {
            requestHealthPermissionsLauncher.launch(permissions)
        }
    }

    /** Opens Android's built-in Health Connect settings screen so the user can manage sources. */
    private fun openHealthConnectSettings() {
        val intent = Intent(HealthConnectClient.ACTION_HEALTH_CONNECT_SETTINGS)
        runCatching { startActivity(intent) }
    }

    /** Deep-links to the Health Connect listing in Google Play (with web browser fallback). */
    private fun openHealthConnectPlayStore() {
        val pkg = HealthConnectRepository.PROVIDER_PACKAGE_NAME
        val marketIntent = Intent(Intent.ACTION_VIEW).apply {
            data = "market://details?id=$pkg&url=healthconnect%3A%2F%2Fonboarding".toUri()
            setPackage("com.android.vending")
        }
        val fallbackIntent = Intent(
            Intent.ACTION_VIEW,
            "https://play.google.com/store/apps/details?id=$pkg".toUri()
        )
        runCatching { startActivity(marketIntent) }
            .onFailure { runCatching { startActivity(fallbackIntent) } }
    }

    /** Returns true on Android <= 16 or when `ACCESS_LOCAL_NETWORK` has been granted on Android 17+. */
    private fun isLocalNetworkPermissionGranted(): Boolean {
        if (!requiresLocalNetworkPermission) return true
        return ContextCompat.checkSelfPermission(
            this,
            ACCESS_LOCAL_NETWORK_PERMISSION
        ) == PackageManager.PERMISSION_GRANTED
    }

    /** Prompts the user for `ACCESS_LOCAL_NETWORK` when running on Android 17+. */
    private fun requestLocalNetworkAccess() {
        if (requiresLocalNetworkPermission) {
            requestLocalNetworkLauncher.launch(ACCESS_LOCAL_NETWORK_PERMISSION)
        }
    }

    companion object {
        private const val ACCESS_LOCAL_NETWORK_PERMISSION =
            "android.permission.ACCESS_LOCAL_NETWORK"
    }
}
