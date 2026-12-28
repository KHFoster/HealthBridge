package com.example.healthbridge.data.preferences

import android.content.Context
import androidx.datastore.core.DataStore
import androidx.datastore.preferences.core.Preferences
import androidx.datastore.preferences.core.booleanPreferencesKey
import androidx.datastore.preferences.core.edit
import androidx.datastore.preferences.core.intPreferencesKey
import androidx.datastore.preferences.core.longPreferencesKey
import androidx.datastore.preferences.core.stringPreferencesKey
import androidx.datastore.preferences.core.stringSetPreferencesKey
import androidx.datastore.preferences.preferencesDataStore
import com.example.healthbridge.data.model.MetricCategory
import com.example.healthbridge.data.model.SyncResultSnapshot
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.map
import kotlinx.serialization.builtins.ListSerializer
import kotlinx.serialization.json.Json

/** Process-wide Preferences DataStore backing HealthBridge configuration and last-sync state. */
private val Context.syncDataStore: DataStore<Preferences> by preferencesDataStore(
    name = "health_bridge_prefs"
)

/**
 * Immutable snapshot of all user-configurable bridge settings and the latest sync outcome.
 */
data class SyncSettings(
    /** Target Raspberry Pi ingestion endpoint (e.g., `http://192.168.1.127:8000/api/health`). */
    val serverUrl: String = DEFAULT_SERVER_URL,
    /** Optional Bearer token sent in the `Authorization` header when configured on the Pi. */
    val apiToken: String = "",
    /** Enables periodic background sync via WorkManager. */
    val autoSyncEnabled: Boolean = false,
    /** Periodic sync cadence in minutes (minimum 15 minutes enforced by Android WorkManager). */
    val syncIntervalMinutes: Int = 60,
    /** Number of days of raw time-series records included in each export payload. */
    val lookbackDays: Int = 1,
    /** When true, periodic background sync only runs on unmetered Wi-Fi connections. */
    val requireUnmeteredWifi: Boolean = true,
    /** Annual step target shown on the Raspberry Pi dashboard's Accumulated Steps progress bar. */
    val yearlyStepGoal: Long = DEFAULT_YEARLY_STEP_GOAL,
    /** Subset of Health Connect metric categories the user opted in to sync. */
    val enabledMetrics: Set<MetricCategory> = MetricCategory.entries.toSet(),
    /** Outcome of the most recent sync attempt, or `null` before the first sync. */
    val lastSync: SyncResultSnapshot? = null,
    /** Reverse-chronological log of recent manual and background sync attempts (newest first). */
    val syncHistory: List<SyncResultSnapshot> = emptyList()
) {
    companion object {
        const val DEFAULT_SERVER_URL = "http://raspberrypi.local:8000/api/health"
        const val DEFAULT_YEARLY_STEP_GOAL = 4_000_000L
        const val MIN_YEARLY_STEP_GOAL = 100_000L
        const val MAX_YEARLY_STEP_GOAL = 50_000_000L
        const val MAX_SYNC_HISTORY = 25
        val SUPPORTED_INTERVALS_MINUTES = listOf(15, 30, 60, 180, 360)
        val SUPPORTED_LOOKBACK_DAYS = listOf(1, 3, 7, 14)
        val SUPPORTED_YEARLY_STEP_GOALS = listOf(2_000_000L, 3_000_000L, 3_650_000L, 4_000_000L, 5_000_000L)
    }
}

/** Prepends [entry] to [existing] and trims the list to [maxEntries] newest records. */
internal fun appendSyncHistory(
    existing: List<SyncResultSnapshot>,
    entry: SyncResultSnapshot,
    maxEntries: Int = SyncSettings.MAX_SYNC_HISTORY
): List<SyncResultSnapshot> {
    if (maxEntries <= 0) return emptyList()
    return (listOf(entry) + existing).take(maxEntries)
}

/**
 * Repository wrapping Jetpack Preferences DataStore for reading and updating [SyncSettings].
 */
class SyncPreferencesRepository(private val context: Context) {

    /** Typed DataStore preference keys. */
    private object Keys {
        val SERVER_URL = stringPreferencesKey("server_url")
        val API_TOKEN = stringPreferencesKey("api_token")
        val AUTO_SYNC_ENABLED = booleanPreferencesKey("auto_sync_enabled")
        val SYNC_INTERVAL_MINUTES = intPreferencesKey("sync_interval_minutes")
        val LOOKBACK_DAYS = intPreferencesKey("lookback_days")
        val REQUIRE_UNMETERED = booleanPreferencesKey("require_unmetered_wifi")
        val YEARLY_STEP_GOAL = longPreferencesKey("yearly_step_goal")
        val ENABLED_METRICS = stringSetPreferencesKey("enabled_metrics")
        val LAST_SYNC_TIME = longPreferencesKey("last_sync_time")
        val LAST_SYNC_SUCCESS = booleanPreferencesKey("last_sync_success")
        val LAST_SYNC_HTTP_CODE = intPreferencesKey("last_sync_http_code")
        val LAST_SYNC_RECORDS = intPreferencesKey("last_sync_records")
        val LAST_SYNC_MESSAGE = stringPreferencesKey("last_sync_message")
        val LAST_SYNC_TRIGGER = stringPreferencesKey("last_sync_trigger")
        val SYNC_HISTORY_JSON = stringPreferencesKey("sync_history_json")
    }

    private val historyJson = Json {
        encodeDefaults = true
        ignoreUnknownKeys = true
    }

    private val historySerializer = ListSerializer(SyncResultSnapshot.serializer())

    /** Reactive stream emitting the latest [SyncSettings] whenever any preference changes. */
    val settings: Flow<SyncSettings> = context.syncDataStore.data.map { prefs ->
        // Default to all categories on first launch; ignore any unknown enum names from older builds.
        val rawMetrics = prefs[Keys.ENABLED_METRICS]
        val enabledMetrics = if (rawMetrics == null) {
            MetricCategory.entries.toSet()
        } else {
            rawMetrics.mapNotNull { name ->
                MetricCategory.entries.firstOrNull { it.name == name }
            }.toSet()
        }

        val lastSyncTime = prefs[Keys.LAST_SYNC_TIME]
        val lastSync = if (lastSyncTime != null) {
            SyncResultSnapshot(
                timestampEpochMs = lastSyncTime,
                success = prefs[Keys.LAST_SYNC_SUCCESS] ?: false,
                httpStatusCode = prefs[Keys.LAST_SYNC_HTTP_CODE],
                recordCount = prefs[Keys.LAST_SYNC_RECORDS] ?: 0,
                message = prefs[Keys.LAST_SYNC_MESSAGE].orEmpty(),
                trigger = prefs[Keys.LAST_SYNC_TRIGGER] ?: "Manual"
            )
        } else {
            null
        }

        val rawHistory = prefs[Keys.SYNC_HISTORY_JSON]
        val syncHistory = if (rawHistory != null) {
            runCatching { historyJson.decodeFromString(historySerializer, rawHistory) }
                .getOrDefault(emptyList())
        } else {
            // Seed history on first upgrade from an older app build that only stored lastSync.
            listOfNotNull(lastSync)
        }

        SyncSettings(
            serverUrl = prefs[Keys.SERVER_URL] ?: SyncSettings.DEFAULT_SERVER_URL,
            apiToken = prefs[Keys.API_TOKEN].orEmpty(),
            autoSyncEnabled = prefs[Keys.AUTO_SYNC_ENABLED] ?: false,
            syncIntervalMinutes = prefs[Keys.SYNC_INTERVAL_MINUTES] ?: 60,
            lookbackDays = prefs[Keys.LOOKBACK_DAYS] ?: 1,
            requireUnmeteredWifi = prefs[Keys.REQUIRE_UNMETERED] ?: true,
            yearlyStepGoal = prefs[Keys.YEARLY_STEP_GOAL] ?: SyncSettings.DEFAULT_YEARLY_STEP_GOAL,
            enabledMetrics = enabledMetrics,
            lastSync = lastSync,
            syncHistory = syncHistory
        )
    }

    /** Persists trimmed Raspberry Pi endpoint URL and optional Bearer token. */
    suspend fun saveServerConfig(serverUrl: String, apiToken: String) {
        context.syncDataStore.edit { prefs ->
            prefs[Keys.SERVER_URL] = serverUrl.trim()
            prefs[Keys.API_TOKEN] = apiToken.trim()
        }
    }

    /** Enables or disables periodic background syncing. */
    suspend fun setAutoSyncEnabled(enabled: Boolean) {
        context.syncDataStore.edit { prefs ->
            prefs[Keys.AUTO_SYNC_ENABLED] = enabled
        }
    }

    /** Stores the background sync interval, clamped to WorkManager's 15-minute floor. */
    suspend fun setSyncIntervalMinutes(minutes: Int) {
        context.syncDataStore.edit { prefs ->
            prefs[Keys.SYNC_INTERVAL_MINUTES] = minutes.coerceAtLeast(15)
        }
    }

    /** Stores the raw-record export lookback window, clamped between 1 and 30 days. */
    suspend fun setLookbackDays(days: Int) {
        context.syncDataStore.edit { prefs ->
            prefs[Keys.LOOKBACK_DAYS] = days.coerceIn(1, 30)
        }
    }

    /** Configures whether background sync requires an unmetered Wi-Fi connection. */
    suspend fun setRequireUnmeteredWifi(required: Boolean) {
        context.syncDataStore.edit { prefs ->
            prefs[Keys.REQUIRE_UNMETERED] = required
        }
    }

    /** Stores the yearly step goal, clamped to [SyncSettings.MIN_YEARLY_STEP_GOAL]..[SyncSettings.MAX_YEARLY_STEP_GOAL]. */
    suspend fun setYearlyStepGoal(goal: Long) {
        context.syncDataStore.edit { prefs ->
            prefs[Keys.YEARLY_STEP_GOAL] = goal.coerceIn(
                SyncSettings.MIN_YEARLY_STEP_GOAL,
                SyncSettings.MAX_YEARLY_STEP_GOAL
            )
        }
    }

    /** Toggles an individual [MetricCategory] on or off for future sync runs. */
    suspend fun setMetricEnabled(category: MetricCategory, enabled: Boolean) {
        context.syncDataStore.edit { prefs ->
            val current = prefs[Keys.ENABLED_METRICS]
                ?.toMutableSet()
                ?: MetricCategory.entries.mapTo(mutableSetOf()) { it.name }
            if (enabled) {
                current.add(category.name)
            } else {
                current.remove(category.name)
            }
            prefs[Keys.ENABLED_METRICS] = current
        }
    }

    /** Saves the outcome of the latest manual or background sync attempt and appends it to the log. */
    suspend fun recordSyncResult(result: SyncResultSnapshot) {
        context.syncDataStore.edit { prefs ->
            prefs[Keys.LAST_SYNC_TIME] = result.timestampEpochMs
            prefs[Keys.LAST_SYNC_SUCCESS] = result.success
            if (result.httpStatusCode != null) {
                prefs[Keys.LAST_SYNC_HTTP_CODE] = result.httpStatusCode
            } else {
                prefs.remove(Keys.LAST_SYNC_HTTP_CODE)
            }
            prefs[Keys.LAST_SYNC_RECORDS] = result.recordCount
            prefs[Keys.LAST_SYNC_MESSAGE] = result.message
            prefs[Keys.LAST_SYNC_TRIGGER] = result.trigger

            val existing = prefs[Keys.SYNC_HISTORY_JSON]?.let { raw ->
                runCatching { historyJson.decodeFromString(historySerializer, raw) }.getOrNull()
            }.orEmpty()
            val updated = appendSyncHistory(existing, result, SyncSettings.MAX_SYNC_HISTORY)
            prefs[Keys.SYNC_HISTORY_JSON] = historyJson.encodeToString(historySerializer, updated)
        }
    }

    /** Clears all entries from the persisted sync history log. */
    suspend fun clearSyncHistory() {
        context.syncDataStore.edit { prefs ->
            prefs[Keys.SYNC_HISTORY_JSON] = "[]"
        }
    }
}
