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

class MainActivity : ComponentActivity() {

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

    private val requestHealthPermissionsLauncher = registerForActivityResult(
        PermissionController.createRequestPermissionResultContract()
    ) {
        viewModel.refreshState(isLocalNetworkPermissionGranted())
    }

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
                    onDismissBanner = viewModel::clearBanner
                )
            }
        }
    }

    override fun onResume() {
        super.onResume()
        viewModel.refreshState(isLocalNetworkPermissionGranted())
    }

    private fun launchHealthPermissions() {
        val permissions = viewModel.requestablePermissions(includeBackground = true)
        if (permissions.isNotEmpty()) {
            requestHealthPermissionsLauncher.launch(permissions)
        }
    }

    private fun openHealthConnectSettings() {
        val intent = Intent(HealthConnectClient.ACTION_HEALTH_CONNECT_SETTINGS)
        runCatching { startActivity(intent) }
    }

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

    private fun isLocalNetworkPermissionGranted(): Boolean {
        if (!requiresLocalNetworkPermission) return true
        return ContextCompat.checkSelfPermission(
            this,
            ACCESS_LOCAL_NETWORK_PERMISSION
        ) == PackageManager.PERMISSION_GRANTED
    }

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
