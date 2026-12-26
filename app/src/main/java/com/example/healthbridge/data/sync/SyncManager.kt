package com.example.healthbridge.data.sync

import android.content.Context
import androidx.work.BackoffPolicy
import androidx.work.Constraints
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.NetworkType
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import com.example.healthbridge.data.health.HealthConnectAvailability
import com.example.healthbridge.data.health.HealthConnectRepository
import com.example.healthbridge.data.model.HealthPayload
import com.example.healthbridge.data.model.SyncResultSnapshot
import com.example.healthbridge.data.network.PiApiClient
import com.example.healthbridge.data.network.UploadResult
import com.example.healthbridge.data.preferences.SyncPreferencesRepository
import com.example.healthbridge.data.preferences.SyncSettings
import kotlinx.coroutines.flow.first
import java.util.concurrent.TimeUnit

/**
 * Combined result returned by [SyncManager.syncOnce], carrying the persisted status snapshot,
 * the exported payload (for live UI preview), and whether a background worker should retry.
 */
data class SyncOutcome(
    val snapshot: SyncResultSnapshot,
    val payload: HealthPayload? = null,
    val isRetryable: Boolean = false
)

/**
 * Coordinates reading health data from Health Connect, uploading it to the Raspberry Pi,
 * persisting the outcome in DataStore, and managing periodic [WorkManager] schedules.
 */
class SyncManager(
    private val context: Context,
    private val preferences: SyncPreferencesRepository,
    private val healthConnect: HealthConnectRepository,
    private val apiClient: PiApiClient
) {

    /**
     * Executes a single end-to-end sync cycle:
     * 1. Reads current [SyncSettings] from DataStore.
     * 2. Verifies enabled metrics and Health Connect availability.
     * 3. Reads & aggregates Health Connect records into a [HealthPayload].
     * 4. Uploads the payload to the Raspberry Pi and records the [SyncResultSnapshot].
     */
    suspend fun syncOnce(): SyncOutcome {
        val settings = preferences.settings.first()
        val nowMs = System.currentTimeMillis()

        if (settings.enabledMetrics.isEmpty()) {
            val snapshot = SyncResultSnapshot(
                timestampEpochMs = nowMs,
                success = false,
                message = "Enable at least one metric category in Settings."
            )
            preferences.recordSyncResult(snapshot)
            return SyncOutcome(snapshot)
        }

        val availability = healthConnect.getAvailability()
        if (availability != HealthConnectAvailability.AVAILABLE) {
            val snapshot = SyncResultSnapshot(
                timestampEpochMs = nowMs,
                success = false,
                message = if (availability == HealthConnectAvailability.UPDATE_REQUIRED) {
                    "Health Connect needs an update before syncing."
                } else {
                    "Health Connect is unavailable on this device."
                }
            )
            preferences.recordSyncResult(snapshot)
            return SyncOutcome(snapshot)
        }

        val payload = try {
            healthConnect.readPayload(
                enabledMetrics = settings.enabledMetrics,
                lookbackDays = settings.lookbackDays,
                yearlyStepGoal = settings.yearlyStepGoal
            )
        } catch (e: SecurityException) {
            // Permission errors are not retryable until the user re-grants access.
            val snapshot = SyncResultSnapshot(
                timestampEpochMs = nowMs,
                success = false,
                message = "Missing Health Connect permission: ${e.message ?: "grant access in the app"}"
            )
            preferences.recordSyncResult(snapshot)
            return SyncOutcome(snapshot)
        } catch (e: Exception) {
            val snapshot = SyncResultSnapshot(
                timestampEpochMs = nowMs,
                success = false,
                message = "Failed to read Health Connect data: ${e.message ?: e.javaClass.simpleName}"
            )
            preferences.recordSyncResult(snapshot)
            return SyncOutcome(snapshot, isRetryable = true)
        }

        return when (val upload = apiClient.uploadHealthPayload(
            serverUrl = settings.serverUrl,
            apiToken = settings.apiToken,
            payload = payload
        )) {
            is UploadResult.Success -> {
                val snapshot = SyncResultSnapshot(
                    timestampEpochMs = System.currentTimeMillis(),
                    success = true,
                    httpStatusCode = upload.statusCode,
                    recordCount = payload.totalRecordCount,
                    message = upload.message
                )
                preferences.recordSyncResult(snapshot)
                SyncOutcome(snapshot = snapshot, payload = payload)
            }
            is UploadResult.Failure -> {
                val snapshot = SyncResultSnapshot(
                    timestampEpochMs = System.currentTimeMillis(),
                    success = false,
                    httpStatusCode = upload.statusCode,
                    recordCount = payload.totalRecordCount,
                    message = upload.message
                )
                preferences.recordSyncResult(snapshot)
                SyncOutcome(snapshot = snapshot, payload = payload, isRetryable = upload.isRetryable)
            }
        }
    }

    /**
     * Enqueues or cancels the unique periodic [HealthSyncWorker] job to match [settings].
     */
    fun applySchedule(settings: SyncSettings) {
        val workManager = WorkManager.getInstance(context)
        if (!settings.autoSyncEnabled) {
            workManager.cancelUniqueWork(PERIODIC_WORK_NAME)
            return
        }

        // Restrict to home Wi-Fi when requested so mobile data isn't spent trying to reach a LAN IP.
        val networkType = if (settings.requireUnmeteredWifi) {
            NetworkType.UNMETERED
        } else {
            NetworkType.CONNECTED
        }

        val constraints = Constraints.Builder()
            .setRequiredNetworkType(networkType)
            .build()

        // WorkManager enforces a 15-minute minimum interval for periodic requests.
        val intervalMinutes = settings.syncIntervalMinutes.toLong().coerceAtLeast(15L)
        val request = PeriodicWorkRequestBuilder<HealthSyncWorker>(
            intervalMinutes,
            TimeUnit.MINUTES
        )
            .setConstraints(constraints)
            .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 15, TimeUnit.MINUTES)
            .build()

        workManager.enqueueUniquePeriodicWork(
            PERIODIC_WORK_NAME,
            ExistingPeriodicWorkPolicy.UPDATE,
            request
        )
    }

    companion object {
        const val PERIODIC_WORK_NAME = "health_bridge_periodic_sync"
    }
}
