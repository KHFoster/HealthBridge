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

data class SyncOutcome(
    val snapshot: SyncResultSnapshot,
    val payload: HealthPayload? = null,
    val isRetryable: Boolean = false
)

class SyncManager(
    private val context: Context,
    private val preferences: SyncPreferencesRepository,
    private val healthConnect: HealthConnectRepository,
    private val apiClient: PiApiClient
) {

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

    fun applySchedule(settings: SyncSettings) {
        val workManager = WorkManager.getInstance(context)
        if (!settings.autoSyncEnabled) {
            workManager.cancelUniqueWork(PERIODIC_WORK_NAME)
            return
        }

        val networkType = if (settings.requireUnmeteredWifi) {
            NetworkType.UNMETERED
        } else {
            NetworkType.CONNECTED
        }

        val constraints = Constraints.Builder()
            .setRequiredNetworkType(networkType)
            .build()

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
