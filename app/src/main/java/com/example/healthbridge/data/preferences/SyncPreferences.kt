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

private val Context.syncDataStore: DataStore<Preferences> by preferencesDataStore(
    name = "health_bridge_prefs"
)

data class SyncSettings(
    val serverUrl: String = DEFAULT_SERVER_URL,
    val apiToken: String = "",
    val autoSyncEnabled: Boolean = false,
    val syncIntervalMinutes: Int = 60,
    val lookbackDays: Int = 1,
    val requireUnmeteredWifi: Boolean = true,
    val yearlyStepGoal: Long = DEFAULT_YEARLY_STEP_GOAL,
    val enabledMetrics: Set<MetricCategory> = MetricCategory.entries.toSet(),
    val lastSync: SyncResultSnapshot? = null
) {
    companion object {
        const val DEFAULT_SERVER_URL = "http://raspberrypi.local:8000/api/health"
        const val DEFAULT_YEARLY_STEP_GOAL = 4_000_000L
        const val MIN_YEARLY_STEP_GOAL = 100_000L
        const val MAX_YEARLY_STEP_GOAL = 50_000_000L
        val SUPPORTED_INTERVALS_MINUTES = listOf(15, 30, 60, 180, 360)
        val SUPPORTED_LOOKBACK_DAYS = listOf(1, 3, 7, 14)
        val SUPPORTED_YEARLY_STEP_GOALS = listOf(2_000_000L, 3_000_000L, 3_650_000L, 4_000_000L, 5_000_000L)
    }
}

class SyncPreferencesRepository(private val context: Context) {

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
    }

    val settings: Flow<SyncSettings> = context.syncDataStore.data.map { prefs ->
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
                message = prefs[Keys.LAST_SYNC_MESSAGE].orEmpty()
            )
        } else {
            null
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
            lastSync = lastSync
        )
    }

    suspend fun saveServerConfig(serverUrl: String, apiToken: String) {
        context.syncDataStore.edit { prefs ->
            prefs[Keys.SERVER_URL] = serverUrl.trim()
            prefs[Keys.API_TOKEN] = apiToken.trim()
        }
    }

    suspend fun setAutoSyncEnabled(enabled: Boolean) {
        context.syncDataStore.edit { prefs ->
            prefs[Keys.AUTO_SYNC_ENABLED] = enabled
        }
    }

    suspend fun setSyncIntervalMinutes(minutes: Int) {
        context.syncDataStore.edit { prefs ->
            prefs[Keys.SYNC_INTERVAL_MINUTES] = minutes.coerceAtLeast(15)
        }
    }

    suspend fun setLookbackDays(days: Int) {
        context.syncDataStore.edit { prefs ->
            prefs[Keys.LOOKBACK_DAYS] = days.coerceIn(1, 30)
        }
    }

    suspend fun setRequireUnmeteredWifi(required: Boolean) {
        context.syncDataStore.edit { prefs ->
            prefs[Keys.REQUIRE_UNMETERED] = required
        }
    }

    suspend fun setYearlyStepGoal(goal: Long) {
        context.syncDataStore.edit { prefs ->
            prefs[Keys.YEARLY_STEP_GOAL] = goal.coerceIn(
                SyncSettings.MIN_YEARLY_STEP_GOAL,
                SyncSettings.MAX_YEARLY_STEP_GOAL
            )
        }
    }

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
        }
    }
}
