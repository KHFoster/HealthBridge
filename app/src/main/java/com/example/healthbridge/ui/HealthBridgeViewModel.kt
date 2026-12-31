package com.example.healthbridge.ui

import androidx.lifecycle.ViewModel
import androidx.lifecycle.ViewModelProvider
import androidx.lifecycle.viewModelScope
import com.example.healthbridge.AppContainer
import com.example.healthbridge.data.health.HealthConnectAvailability
import com.example.healthbridge.data.health.PermissionStatus
import com.example.healthbridge.data.model.CalendarSource
import com.example.healthbridge.data.model.HealthSummary
import com.example.healthbridge.data.model.MetricCategory
import com.example.healthbridge.data.model.TrafficMapConfig
import com.example.healthbridge.data.model.WeatherLocation
import com.example.healthbridge.data.model.WorkoutConfig
import com.example.healthbridge.data.model.WorkoutPreviewResponse
import com.example.healthbridge.data.network.CalendarSourcesResult
import com.example.healthbridge.data.network.TrafficMapConfigResult
import com.example.healthbridge.data.network.UploadResult
import com.example.healthbridge.data.network.WeatherLocationResult
import com.example.healthbridge.data.network.WorkoutConfigResult
import com.example.healthbridge.data.network.WorkoutPreviewResult
import com.example.healthbridge.data.preferences.SyncSettings
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

/** Transient state for the "Test Connection" button in the Bridge and Settings screens. */
data class ConnectionTestState(
    val isTesting: Boolean = false,
    val success: Boolean? = null,
    val message: String? = null
)

/** State for the Calendars tab managing Google / Outlook / iCal feeds on the Raspberry Pi. */
data class CalendarControlState(
    val calendars: List<CalendarSource> = emptyList(),
    val isLoading: Boolean = false,
    val isSaving: Boolean = false,
    val deletingId: String? = null,
    val errorMessage: String? = null,
    val hasLoaded: Boolean = false
)

/** State for the Weather Location card in Settings controlling the Pi Clock & Calendar forecast. */
data class WeatherLocationState(
    val location: WeatherLocation? = null,
    val isLoading: Boolean = false,
    val isSaving: Boolean = false,
    val errorMessage: String? = null,
    val hasLoaded: Boolean = false
)

/** State for the Workout Plan card in Settings controlling the Pi Button 3 Google Sheet view. */
data class WorkoutControlState(
    val config: WorkoutConfig? = null,
    val preview: WorkoutPreviewResponse? = null,
    val isLoading: Boolean = false,
    val isSaving: Boolean = false,
    val isRefreshing: Boolean = false,
    val errorMessage: String? = null,
    val hasLoaded: Boolean = false
)

/** State for the Traffic & Alerts Map card in Settings controlling Pi Button 4 map zoom. */
data class TrafficMapControlState(
    val config: TrafficMapConfig = TrafficMapConfig(),
    val isLoading: Boolean = false,
    val isSaving: Boolean = false,
    val errorMessage: String? = null,
    val hasLoaded: Boolean = false
)

/**
 * Single immutable UI state rendered by [HealthBridgeScreen].
 */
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
    val ignoringBatteryOptimizations: Boolean = true,
    val canScheduleExactAlarms: Boolean = true,
    val latestSummary: HealthSummary? = null,
    val isLoadingPreview: Boolean = false,
    val isSyncing: Boolean = false,
    val connectionTest: ConnectionTestState = ConnectionTestState(),
    val calendarControl: CalendarControlState = CalendarControlState(),
    val weatherControl: WeatherLocationState = WeatherLocationState(),
    val trafficMapControl: TrafficMapControlState = TrafficMapControlState(),
    val workoutControl: WorkoutControlState = WorkoutControlState(),
    val statusBanner: String? = null
)

/**
 * Coordinates UI actions, DataStore settings collection, live Health Connect preview refreshes,
 * manual sync execution, and Raspberry Pi connection tests.
 */
class HealthBridgeViewModel(
    private val container: AppContainer,
    private val requiresLocalNetworkPermission: Boolean,
    initialLocalNetworkGranted: Boolean,
    initialIgnoringBatteryOptimizations: Boolean,
    initialCanScheduleExactAlarms: Boolean
) : ViewModel() {

    private val _uiState = MutableStateFlow(
        HealthBridgeUiState(
            requiresLocalNetworkPermission = requiresLocalNetworkPermission,
            localNetworkPermissionGranted = initialLocalNetworkGranted,
            ignoringBatteryOptimizations = initialIgnoringBatteryOptimizations,
            canScheduleExactAlarms = initialCanScheduleExactAlarms
        )
    )
    val uiState: StateFlow<HealthBridgeUiState> = _uiState.asStateFlow()

    init {
        // Reactively observe DataStore settings and refresh Health Connect preview whenever they change.
        viewModelScope.launch {
            container.preferences.settings.collect { settings ->
                _uiState.update { it.copy(settings = settings) }
                refreshPermissionsAndPreview(settings)
            }
        }
    }

    /** Updates state after the Android 17 Local Network permission dialog resolves. */
    fun onLocalNetworkPermissionState(granted: Boolean) {
        _uiState.update { it.copy(localNetworkPermissionGranted = granted) }
    }

    /** Returns the Health Connect permission set needed for the currently enabled metric categories. */
    fun requestablePermissions(includeBackground: Boolean = true): Set<String> {
        return container.healthConnect.requestablePermissions(
            categories = _uiState.value.settings.enabledMetrics,
            includeBackground = includeBackground
        )
    }

    /** Re-queries Health Connect permissions, battery/alarm state, and the metric summary preview. */
    fun refreshState(
        localNetworkGranted: Boolean,
        ignoringBatteryOptimizations: Boolean = _uiState.value.ignoringBatteryOptimizations,
        canScheduleExactAlarms: Boolean = _uiState.value.canScheduleExactAlarms
    ) {
        val wasExact = _uiState.value.canScheduleExactAlarms
        val wasUnrestricted = _uiState.value.ignoringBatteryOptimizations
        _uiState.update {
            it.copy(
                localNetworkPermissionGranted = localNetworkGranted,
                ignoringBatteryOptimizations = ignoringBatteryOptimizations,
                canScheduleExactAlarms = canScheduleExactAlarms
            )
        }
        // Re-arm the watchdog alarm immediately if the user just granted Unrestricted or Exact Alarms.
        val settings = _uiState.value.settings
        if (settings.autoSyncEnabled &&
            ((!wasExact && canScheduleExactAlarms) || (!wasUnrestricted && ignoringBatteryOptimizations))
        ) {
            container.syncManager.scheduleNextAlarm(settings)
        }
        viewModelScope.launch {
            refreshPermissionsAndPreview(settings)
        }
    }

    /** Queries granted Health Connect permissions and fetches a fresh local [HealthSummary] preview. */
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

    /** Triggers an immediate manual sync to the Raspberry Pi, ignoring duplicate taps while in flight. */
    fun syncNow() {
        if (_uiState.value.isSyncing) return
        viewModelScope.launch {
            _uiState.update { it.copy(isSyncing = true, statusBanner = null) }
            val outcome = container.syncManager.syncOnce(trigger = "Manual")
            _uiState.update { state ->
                state.copy(
                    isSyncing = false,
                    latestSummary = outcome.payload?.summary ?: state.latestSummary,
                    statusBanner = outcome.snapshot.message
                )
            }
        }
    }

    /** Clears all entries from the persisted sync attempt log. */
    fun clearSyncLog() {
        viewModelScope.launch {
            container.preferences.clearSyncHistory()
            _uiState.update { it.copy(statusBanner = "Sync log cleared.") }
        }
    }

    /** Runs a live HTTP reachability probe against [serverUrl] with optional [apiToken]. */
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

    /** Validates and persists the Raspberry Pi server URL and Bearer token in DataStore. */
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

    /** Toggles periodic background syncing and updates the WorkManager schedule accordingly. */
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

    /** Updates the periodic sync cadence and reschedules WorkManager when auto-sync is active. */
    fun setSyncIntervalMinutes(minutes: Int) {
        viewModelScope.launch {
            container.preferences.setSyncIntervalMinutes(minutes)
            val updated = _uiState.value.settings.copy(syncIntervalMinutes = minutes)
            if (updated.autoSyncEnabled) {
                container.syncManager.applySchedule(updated)
            }
        }
    }

    /** Updates how many days of raw Health Connect history are uploaded on each sync. */
    fun setLookbackDays(days: Int) {
        viewModelScope.launch {
            container.preferences.setLookbackDays(days)
        }
    }

    /** Updates the Wi-Fi-only WorkManager constraint and reapplies the schedule if active. */
    fun setRequireUnmeteredWifi(required: Boolean) {
        viewModelScope.launch {
            container.preferences.setRequireUnmeteredWifi(required)
            val updated = _uiState.value.settings.copy(requireUnmeteredWifi = required)
            if (updated.autoSyncEnabled) {
                container.syncManager.applySchedule(updated)
            }
        }
    }

    /** Enables or disables syncing for a specific [MetricCategory]. */
    fun setMetricEnabled(category: MetricCategory, enabled: Boolean) {
        viewModelScope.launch {
            container.preferences.setMetricEnabled(category, enabled)
        }
    }

    /** Clamps and saves the annual step goal synced to the Raspberry Pi dashboard. */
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

    /** Loads the configured calendar feeds from the Raspberry Pi and optionally refreshes its `.ics` cache. */
    fun loadCalendars(forcePiRefresh: Boolean = false) {
        val currentSettings = _uiState.value.settings
        viewModelScope.launch {
            _uiState.update {
                it.copy(
                    calendarControl = it.calendarControl.copy(
                        isLoading = true,
                        errorMessage = null
                    )
                )
            }
            if (forcePiRefresh) {
                container.piApiClient.refreshPiCalendar(
                    serverUrl = currentSettings.serverUrl,
                    apiToken = currentSettings.apiToken
                )
            }
            when (
                val result = container.piApiClient.fetchCalendarSources(
                    serverUrl = currentSettings.serverUrl,
                    apiToken = currentSettings.apiToken
                )
            ) {
                is CalendarSourcesResult.Success -> {
                    _uiState.update {
                        it.copy(
                            calendarControl = it.calendarControl.copy(
                                calendars = result.calendars,
                                isLoading = false,
                                errorMessage = null,
                                hasLoaded = true
                            ),
                            statusBanner = if (forcePiRefresh) "Calendars refreshed on Pi." else it.statusBanner
                        )
                    }
                }
                is CalendarSourcesResult.Failure -> {
                    _uiState.update {
                        it.copy(
                            calendarControl = it.calendarControl.copy(
                                isLoading = false,
                                errorMessage = result.message,
                                hasLoaded = true
                            )
                        )
                    }
                }
            }
        }
    }

    /** Validates and registers a new Google / Outlook / iCal feed on the Raspberry Pi. */
    fun addCalendar(label: String, url: String, onSuccess: () -> Unit = {}) {
        val validationError = container.piApiClient.validateCalendarUrl(url)
        if (validationError != null) {
            _uiState.update {
                it.copy(
                    calendarControl = it.calendarControl.copy(errorMessage = validationError)
                )
            }
            return
        }
        val currentSettings = _uiState.value.settings
        viewModelScope.launch {
            _uiState.update {
                it.copy(
                    calendarControl = it.calendarControl.copy(
                        isSaving = true,
                        errorMessage = null
                    )
                )
            }
            when (
                val result = container.piApiClient.addCalendarSource(
                    serverUrl = currentSettings.serverUrl,
                    apiToken = currentSettings.apiToken,
                    label = label,
                    calendarUrl = url
                )
            ) {
                is CalendarSourcesResult.Success -> {
                    // Warm the Pi's calendar cache in the background so Button 4 shows events right away.
                    container.piApiClient.refreshPiCalendar(
                        serverUrl = currentSettings.serverUrl,
                        apiToken = currentSettings.apiToken
                    )
                    _uiState.update {
                        it.copy(
                            calendarControl = it.calendarControl.copy(
                                calendars = result.calendars,
                                isSaving = false,
                                errorMessage = null,
                                hasLoaded = true
                            ),
                            statusBanner = "Calendar added to Raspberry Pi."
                        )
                    }
                    onSuccess()
                }
                is CalendarSourcesResult.Failure -> {
                    _uiState.update {
                        it.copy(
                            calendarControl = it.calendarControl.copy(
                                isSaving = false,
                                errorMessage = result.message
                            )
                        )
                    }
                }
            }
        }
    }

    /** Removes a saved calendar feed from the Raspberry Pi by its short ID. */
    fun removeCalendar(source: CalendarSource) {
        val currentSettings = _uiState.value.settings
        viewModelScope.launch {
            _uiState.update {
                it.copy(
                    calendarControl = it.calendarControl.copy(
                        deletingId = source.id,
                        errorMessage = null
                    )
                )
            }
            when (
                val result = container.piApiClient.deleteCalendarSource(
                    serverUrl = currentSettings.serverUrl,
                    apiToken = currentSettings.apiToken,
                    sourceId = source.id
                )
            ) {
                is CalendarSourcesResult.Success -> {
                    container.piApiClient.refreshPiCalendar(
                        serverUrl = currentSettings.serverUrl,
                        apiToken = currentSettings.apiToken
                    )
                    _uiState.update {
                        it.copy(
                            calendarControl = it.calendarControl.copy(
                                calendars = result.calendars,
                                deletingId = null,
                                errorMessage = null
                            ),
                            statusBanner = "Removed \"${source.label}\"."
                        )
                    }
                }
                is CalendarSourcesResult.Failure -> {
                    _uiState.update {
                        it.copy(
                            calendarControl = it.calendarControl.copy(
                                deletingId = null,
                                errorMessage = result.message
                            )
                        )
                    }
                }
            }
        }
    }

    /** Fetches the saved weather forecast location from the Raspberry Pi. */
    fun loadWeatherLocation() {
        val currentSettings = _uiState.value.settings
        viewModelScope.launch {
            _uiState.update {
                it.copy(
                    weatherControl = it.weatherControl.copy(
                        isLoading = true,
                        errorMessage = null
                    )
                )
            }
            when (
                val result = container.piApiClient.fetchWeatherLocation(
                    serverUrl = currentSettings.serverUrl,
                    apiToken = currentSettings.apiToken
                )
            ) {
                is WeatherLocationResult.Success -> {
                    _uiState.update {
                        it.copy(
                            weatherControl = it.weatherControl.copy(
                                location = result.location,
                                isLoading = false,
                                errorMessage = null,
                                hasLoaded = true
                            )
                        )
                    }
                }
                is WeatherLocationResult.Failure -> {
                    _uiState.update {
                        it.copy(
                            weatherControl = it.weatherControl.copy(
                                isLoading = false,
                                errorMessage = result.message,
                                hasLoaded = true
                            )
                        )
                    }
                }
            }
        }
    }

    /** Geocodes and saves a weather forecast location on the Raspberry Pi. */
    fun saveWeatherLocation(query: String, onSuccess: () -> Unit = {}) {
        val cleaned = query.trim()
        if (cleaned.isEmpty()) {
            _uiState.update {
                it.copy(
                    weatherControl = it.weatherControl.copy(
                        errorMessage = "Enter a city, state, or ZIP code."
                    )
                )
            }
            return
        }
        val currentSettings = _uiState.value.settings
        viewModelScope.launch {
            _uiState.update {
                it.copy(
                    weatherControl = it.weatherControl.copy(
                        isSaving = true,
                        errorMessage = null
                    )
                )
            }
            when (
                val result = container.piApiClient.saveWeatherLocation(
                    serverUrl = currentSettings.serverUrl,
                    apiToken = currentSettings.apiToken,
                    query = cleaned
                )
            ) {
                is WeatherLocationResult.Success -> {
                    container.piApiClient.refreshPiWeather(
                        serverUrl = currentSettings.serverUrl,
                        apiToken = currentSettings.apiToken
                    )
                    val label = result.location?.name ?: cleaned
                    _uiState.update {
                        it.copy(
                            weatherControl = it.weatherControl.copy(
                                location = result.location,
                                isSaving = false,
                                errorMessage = null,
                                hasLoaded = true
                            ),
                            statusBanner = "Weather location set to $label."
                        )
                    }
                    onSuccess()
                }
                is WeatherLocationResult.Failure -> {
                    _uiState.update {
                        it.copy(
                            weatherControl = it.weatherControl.copy(
                                isSaving = false,
                                errorMessage = result.message
                            )
                        )
                    }
                }
            }
        }
    }

    /** Clears the saved weather forecast location on the Raspberry Pi. */
    fun clearWeatherLocation() {
        val currentSettings = _uiState.value.settings
        viewModelScope.launch {
            _uiState.update {
                it.copy(
                    weatherControl = it.weatherControl.copy(
                        isSaving = true,
                        errorMessage = null
                    )
                )
            }
            when (
                val result = container.piApiClient.clearWeatherLocation(
                    serverUrl = currentSettings.serverUrl,
                    apiToken = currentSettings.apiToken
                )
            ) {
                is WeatherLocationResult.Success -> {
                    _uiState.update {
                        it.copy(
                            weatherControl = it.weatherControl.copy(
                                location = null,
                                isSaving = false,
                                errorMessage = null
                            ),
                            statusBanner = "Weather location cleared."
                        )
                    }
                }
                is WeatherLocationResult.Failure -> {
                    _uiState.update {
                        it.copy(
                            weatherControl = it.weatherControl.copy(
                                isSaving = false,
                                errorMessage = result.message
                            )
                        )
                    }
                }
            }
        }
    }

    /** Fetches the saved workout spreadsheet configuration (and cached preview) from the Pi. */
    fun loadWorkoutConfig() {
        val currentSettings = _uiState.value.settings
        viewModelScope.launch {
            _uiState.update {
                it.copy(
                    workoutControl = it.workoutControl.copy(
                        isLoading = true,
                        errorMessage = null
                    )
                )
            }
            when (
                val result = container.piApiClient.fetchWorkoutConfig(
                    serverUrl = currentSettings.serverUrl,
                    apiToken = currentSettings.apiToken
                )
            ) {
                is WorkoutConfigResult.Success -> {
                    val preview = if (result.config.configured) {
                        when (
                            val prev = container.piApiClient.fetchWorkoutPreview(
                                serverUrl = currentSettings.serverUrl,
                                apiToken = currentSettings.apiToken,
                                forceRefresh = false
                            )
                        ) {
                            is WorkoutPreviewResult.Success -> prev.preview
                            is WorkoutPreviewResult.Failure -> null
                        }
                    } else {
                        null
                    }
                    _uiState.update {
                        it.copy(
                            workoutControl = it.workoutControl.copy(
                                config = result.config,
                                preview = preview,
                                isLoading = false,
                                errorMessage = preview?.error,
                                hasLoaded = true
                            )
                        )
                    }
                }
                is WorkoutConfigResult.Failure -> {
                    _uiState.update {
                        it.copy(
                            workoutControl = it.workoutControl.copy(
                                isLoading = false,
                                errorMessage = result.message,
                                hasLoaded = true
                            )
                        )
                    }
                }
            }
        }
    }

    /** Saves a Google Sheets URL, title, and refresh interval on the Pi and pulls fresh data. */
    fun saveWorkoutConfig(
        sheetUrl: String,
        sheetName: String,
        refreshSeconds: Int,
        onSuccess: () -> Unit = {}
    ) {
        val validationError = container.piApiClient.validateWorkoutSheetUrl(sheetUrl)
        if (validationError != null) {
            _uiState.update {
                it.copy(
                    workoutControl = it.workoutControl.copy(errorMessage = validationError)
                )
            }
            return
        }
        val currentSettings = _uiState.value.settings
        viewModelScope.launch {
            _uiState.update {
                it.copy(
                    workoutControl = it.workoutControl.copy(
                        isSaving = true,
                        errorMessage = null
                    )
                )
            }
            when (
                val result = container.piApiClient.saveWorkoutConfig(
                    serverUrl = currentSettings.serverUrl,
                    apiToken = currentSettings.apiToken,
                    sheetUrl = sheetUrl,
                    sheetName = sheetName,
                    refreshSeconds = refreshSeconds
                )
            ) {
                is WorkoutConfigResult.Success -> {
                    val previewResult = container.piApiClient.fetchWorkoutPreview(
                        serverUrl = currentSettings.serverUrl,
                        apiToken = currentSettings.apiToken,
                        forceRefresh = true
                    )
                    val preview = (previewResult as? WorkoutPreviewResult.Success)?.preview
                    val sheetError = preview?.error ?: (previewResult as? WorkoutPreviewResult.Failure)?.message
                    val banner = if (sheetError == null) {
                        val days = preview?.totalParsedDays ?: 0
                        if (days > 0) {
                            "Workout sheet connected ($days days parsed)."
                        } else {
                            "Workout sheet saved on Raspberry Pi."
                        }
                    } else {
                        "Saved URL, but Pi could not parse the sheet yet."
                    }
                    _uiState.update {
                        it.copy(
                            workoutControl = it.workoutControl.copy(
                                config = result.config,
                                preview = preview,
                                isSaving = false,
                                errorMessage = sheetError,
                                hasLoaded = true
                            ),
                            statusBanner = banner
                        )
                    }
                    onSuccess()
                }
                is WorkoutConfigResult.Failure -> {
                    _uiState.update {
                        it.copy(
                            workoutControl = it.workoutControl.copy(
                                isSaving = false,
                                errorMessage = result.message
                            )
                        )
                    }
                }
            }
        }
    }

    /** Forces the Raspberry Pi to immediately re-download and re-parse the Google Sheet. */
    fun refreshWorkoutOnPi() {
        val currentSettings = _uiState.value.settings
        viewModelScope.launch {
            _uiState.update {
                it.copy(
                    workoutControl = it.workoutControl.copy(
                        isRefreshing = true,
                        errorMessage = null
                    )
                )
            }
            when (
                val result = container.piApiClient.fetchWorkoutPreview(
                    serverUrl = currentSettings.serverUrl,
                    apiToken = currentSettings.apiToken,
                    forceRefresh = true
                )
            ) {
                is WorkoutPreviewResult.Success -> {
                    val err = result.preview.error
                    _uiState.update {
                        it.copy(
                            workoutControl = it.workoutControl.copy(
                                preview = result.preview,
                                isRefreshing = false,
                                errorMessage = err
                            ),
                            statusBanner = if (err == null) {
                                "Workout plan refreshed on Raspberry Pi."
                            } else {
                                null
                            }
                        )
                    }
                }
                is WorkoutPreviewResult.Failure -> {
                    _uiState.update {
                        it.copy(
                            workoutControl = it.workoutControl.copy(
                                isRefreshing = false,
                                errorMessage = result.message
                            )
                        )
                    }
                }
            }
        }
    }

    /** Clears the saved workout spreadsheet configuration on the Raspberry Pi. */
    fun clearWorkoutConfig() {
        val currentSettings = _uiState.value.settings
        viewModelScope.launch {
            _uiState.update {
                it.copy(
                    workoutControl = it.workoutControl.copy(
                        isSaving = true,
                        errorMessage = null
                    )
                )
            }
            when (
                val result = container.piApiClient.clearWorkoutConfig(
                    serverUrl = currentSettings.serverUrl,
                    apiToken = currentSettings.apiToken
                )
            ) {
                is WorkoutConfigResult.Success -> {
                    _uiState.update {
                        it.copy(
                            workoutControl = it.workoutControl.copy(
                                config = result.config,
                                preview = null,
                                isSaving = false,
                                errorMessage = null
                            ),
                            statusBanner = "Workout spreadsheet disconnected."
                        )
                    }
                }
                is WorkoutConfigResult.Failure -> {
                    _uiState.update {
                        it.copy(
                            workoutControl = it.workoutControl.copy(
                                isSaving = false,
                                errorMessage = result.message
                            )
                        )
                    }
                }
            }
        }
    }

    /** Loads the current Traffic & Alerts map zoom and provider status from the Raspberry Pi. */
    fun loadTrafficMapConfig() {
        val currentSettings = _uiState.value.settings
        viewModelScope.launch {
            _uiState.update {
                it.copy(
                    trafficMapControl = it.trafficMapControl.copy(
                        isLoading = true,
                        errorMessage = null
                    )
                )
            }
            when (
                val result = container.piApiClient.fetchTrafficMapConfig(
                    serverUrl = currentSettings.serverUrl,
                    apiToken = currentSettings.apiToken
                )
            ) {
                is TrafficMapConfigResult.Success -> {
                    _uiState.update {
                        it.copy(
                            trafficMapControl = it.trafficMapControl.copy(
                                config = result.config,
                                isLoading = false,
                                hasLoaded = true,
                                errorMessage = null
                            )
                        )
                    }
                }
                is TrafficMapConfigResult.Failure -> {
                    _uiState.update {
                        it.copy(
                            trafficMapControl = it.trafficMapControl.copy(
                                isLoading = false,
                                hasLoaded = true,
                                errorMessage = result.message
                            )
                        )
                    }
                }
            }
        }
    }

    /** Saves a new Traffic & Alerts map zoom level (`9..14`) to the Raspberry Pi. */
    fun saveTrafficMapZoom(zoom: Int) {
        val clamped = zoom.coerceIn(9, 14)
        val currentSettings = _uiState.value.settings
        viewModelScope.launch {
            _uiState.update {
                it.copy(
                    trafficMapControl = it.trafficMapControl.copy(
                        isSaving = true,
                        errorMessage = null
                    )
                )
            }
            when (
                val result = container.piApiClient.saveTrafficMapZoom(
                    serverUrl = currentSettings.serverUrl,
                    apiToken = currentSettings.apiToken,
                    zoom = clamped
                )
            ) {
                is TrafficMapConfigResult.Success -> {
                    _uiState.update {
                        it.copy(
                            trafficMapControl = it.trafficMapControl.copy(
                                config = result.config,
                                isSaving = false,
                                hasLoaded = true,
                                errorMessage = null
                            ),
                            statusBanner = "Traffic map zoom set to z${result.config.zoom}."
                        )
                    }
                }
                is TrafficMapConfigResult.Failure -> {
                    _uiState.update {
                        it.copy(
                            trafficMapControl = it.trafficMapControl.copy(
                                isSaving = false,
                                errorMessage = result.message
                            )
                        )
                    }
                }
            }
        }
    }

    /** Clears the transient snackbar message after it has been displayed. */
    fun clearBanner() {
        _uiState.update { it.copy(statusBanner = null) }
    }

    /** Manual [ViewModelProvider.Factory] injecting [AppContainer] and runtime platform state. */
    class Factory(
        private val container: AppContainer,
        private val requiresLocalNetworkPermission: Boolean,
        private val initialLocalNetworkGranted: Boolean,
        private val initialIgnoringBatteryOptimizations: Boolean,
        private val initialCanScheduleExactAlarms: Boolean
    ) : ViewModelProvider.Factory {
        @Suppress("UNCHECKED_CAST")
        override fun <T : ViewModel> create(modelClass: Class<T>): T {
            return HealthBridgeViewModel(
                container = container,
                requiresLocalNetworkPermission = requiresLocalNetworkPermission,
                initialLocalNetworkGranted = initialLocalNetworkGranted,
                initialIgnoringBatteryOptimizations = initialIgnoringBatteryOptimizations,
                initialCanScheduleExactAlarms = initialCanScheduleExactAlarms
            ) as T
        }
    }
}
