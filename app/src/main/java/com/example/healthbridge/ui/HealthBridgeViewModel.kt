package com.example.healthbridge.ui

import androidx.lifecycle.ViewModel
import androidx.lifecycle.ViewModelProvider
import androidx.lifecycle.viewModelScope
import com.example.healthbridge.AppContainer
import com.example.healthbridge.data.health.HealthConnectAvailability
import com.example.healthbridge.data.health.PermissionStatus
import com.example.healthbridge.data.model.HealthSummary
import com.example.healthbridge.data.model.MetricCategory
import com.example.healthbridge.data.network.UploadResult
import com.example.healthbridge.data.preferences.SyncSettings
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

data class ConnectionTestState(
    val isTesting: Boolean = false,
    val success: Boolean? = null,
    val message: String? = null
)

data class HealthBridgeUiState(
    val settings: SyncSettings = SyncSettings(),
    val permissionStatus: PermissionStatus = PermissionStatus(
        availability = HealthConnectAvailability.UNAVAILABLE,
        grantedPermissions = emptySet(),
        missingCategoryPermissions = emptySet(),
        isBackgroundReadSupported = false,
        isBackgroundReadGranted = false
    ),
    val requiresLocalNetworkPermission: Boolean = false,
    val localNetworkPermissionGranted: Boolean = true,
    val latestSummary: HealthSummary? = null,
    val isLoadingPreview: Boolean = false,
    val isSyncing: Boolean = false,
    val connectionTest: ConnectionTestState = ConnectionTestState(),
    val statusBanner: String? = null
)

class HealthBridgeViewModel(
    private val container: AppContainer,
    private val requiresLocalNetworkPermission: Boolean,
    initialLocalNetworkGranted: Boolean
) : ViewModel() {

    private val _uiState = MutableStateFlow(
        HealthBridgeUiState(
            requiresLocalNetworkPermission = requiresLocalNetworkPermission,
            localNetworkPermissionGranted = initialLocalNetworkGranted
        )
    )
    val uiState: StateFlow<HealthBridgeUiState> = _uiState.asStateFlow()

    init {
        viewModelScope.launch {
            container.preferences.settings.collect { settings ->
                _uiState.update { it.copy(settings = settings) }
                refreshPermissionsAndPreview(settings)
            }
        }
    }

    fun onLocalNetworkPermissionState(granted: Boolean) {
        _uiState.update { it.copy(localNetworkPermissionGranted = granted) }
    }

    fun requestablePermissions(includeBackground: Boolean = true): Set<String> {
        return container.healthConnect.requestablePermissions(
            categories = _uiState.value.settings.enabledMetrics,
            includeBackground = includeBackground
        )
    }

    fun refreshState(localNetworkGranted: Boolean) {
        _uiState.update { it.copy(localNetworkPermissionGranted = localNetworkGranted) }
        viewModelScope.launch {
            refreshPermissionsAndPreview(_uiState.value.settings)
        }
    }

    private suspend fun refreshPermissionsAndPreview(settings: SyncSettings) {
        val permStatus = container.healthConnect.getPermissionStatus(settings.enabledMetrics)
        _uiState.update { it.copy(permissionStatus = permStatus) }

        if (permStatus.availability == HealthConnectAvailability.AVAILABLE &&
            permStatus.grantedPermissions.isNotEmpty()
        ) {
            _uiState.update { it.copy(isLoadingPreview = true) }
            val summary = runCatching {
                container.healthConnect.readPayload(
                    enabledMetrics = settings.enabledMetrics,
                    lookbackDays = settings.lookbackDays,
                    yearlyStepGoal = settings.yearlyStepGoal
                ).summary
            }.getOrNull()
            _uiState.update {
                it.copy(
                    latestSummary = summary ?: it.latestSummary,
                    isLoadingPreview = false
                )
            }
        } else {
            _uiState.update { it.copy(isLoadingPreview = false) }
        }
    }

    fun syncNow() {
        if (_uiState.value.isSyncing) return
        viewModelScope.launch {
            _uiState.update { it.copy(isSyncing = true, statusBanner = null) }
            val outcome = container.syncManager.syncOnce()
            _uiState.update { state ->
                state.copy(
                    isSyncing = false,
                    latestSummary = outcome.payload?.summary ?: state.latestSummary,
                    statusBanner = outcome.snapshot.message
                )
            }
        }
    }

    fun testConnection(serverUrl: String, apiToken: String) {
        viewModelScope.launch {
            _uiState.update {
                it.copy(connectionTest = ConnectionTestState(isTesting = true))
            }
            val result = container.piApiClient.testConnection(serverUrl, apiToken)
            val testState = when (result) {
                is UploadResult.Success -> ConnectionTestState(
                    isTesting = false,
                    success = true,
                    message = result.message
                )
                is UploadResult.Failure -> ConnectionTestState(
                    isTesting = false,
                    success = false,
                    message = result.message
                )
            }
            _uiState.update { it.copy(connectionTest = testState) }
        }
    }

    fun saveServerConfig(serverUrl: String, apiToken: String) {
        val error = container.piApiClient.validateServerUrl(serverUrl)
        if (error != null) {
            _uiState.update {
                it.copy(
                    connectionTest = ConnectionTestState(
                        isTesting = false,
                        success = false,
                        message = error
                    )
                )
            }
            return
        }
        viewModelScope.launch {
            container.preferences.saveServerConfig(serverUrl, apiToken)
            _uiState.update { it.copy(statusBanner = "Server settings saved.") }
        }
    }

    fun setAutoSyncEnabled(enabled: Boolean) {
        viewModelScope.launch {
            container.preferences.setAutoSyncEnabled(enabled)
            val updated = _uiState.value.settings.copy(autoSyncEnabled = enabled)
            container.syncManager.applySchedule(updated)
            _uiState.update {
                it.copy(
                    statusBanner = if (enabled) {
                        "Automatic sync scheduled every ${updated.syncIntervalMinutes} min."
                    } else {
                        "Automatic sync paused."
                    }
                )
            }
        }
    }

    fun setSyncIntervalMinutes(minutes: Int) {
        viewModelScope.launch {
            container.preferences.setSyncIntervalMinutes(minutes)
            val updated = _uiState.value.settings.copy(syncIntervalMinutes = minutes)
            if (updated.autoSyncEnabled) {
                container.syncManager.applySchedule(updated)
            }
        }
    }

    fun setLookbackDays(days: Int) {
        viewModelScope.launch {
            container.preferences.setLookbackDays(days)
        }
    }

    fun setRequireUnmeteredWifi(required: Boolean) {
        viewModelScope.launch {
            container.preferences.setRequireUnmeteredWifi(required)
            val updated = _uiState.value.settings.copy(requireUnmeteredWifi = required)
            if (updated.autoSyncEnabled) {
                container.syncManager.applySchedule(updated)
            }
        }
    }

    fun setMetricEnabled(category: MetricCategory, enabled: Boolean) {
        viewModelScope.launch {
            container.preferences.setMetricEnabled(category, enabled)
        }
    }

    fun setYearlyStepGoal(goal: Long) {
        val clamped = goal.coerceIn(
            SyncSettings.MIN_YEARLY_STEP_GOAL,
            SyncSettings.MAX_YEARLY_STEP_GOAL
        )
        viewModelScope.launch {
            container.preferences.setYearlyStepGoal(clamped)
            _uiState.update {
                it.copy(
                    statusBanner = "Yearly step goal saved (${String.format("%,d", clamped)} steps)."
                )
            }
        }
    }

    fun clearBanner() {
        _uiState.update { it.copy(statusBanner = null) }
    }

    class Factory(
        private val container: AppContainer,
        private val requiresLocalNetworkPermission: Boolean,
        private val initialLocalNetworkGranted: Boolean
    ) : ViewModelProvider.Factory {
        @Suppress("UNCHECKED_CAST")
        override fun <T : ViewModel> create(modelClass: Class<T>): T {
            return HealthBridgeViewModel(
                container = container,
                requiresLocalNetworkPermission = requiresLocalNetworkPermission,
                initialLocalNetworkGranted = initialLocalNetworkGranted
            ) as T
        }
    }
}
