package com.example.healthbridge.data.sync

import android.content.Context
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import android.net.NetworkRequest
import androidx.work.BackoffPolicy
import androidx.work.Constraints
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.workDataOf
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
import java.util.concurrent.atomic.AtomicLong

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
    /** Tracks the last Wi-Fi reconnect trigger timestamp to debounce rapid Wi-Fi handoffs. */
    private val lastReconnectEnqueueMs = AtomicLong(0L)

    /**
     * Executes a single end-to-end sync cycle:
     * 1. Reads current [SyncSettings] from DataStore.
     * 2. Verifies enabled metrics and Health Connect availability.
     * 3. Reads & aggregates Health Connect records into a [HealthPayload].
     * 4. Uploads the payload to the Raspberry Pi and records the [SyncResultSnapshot].
     */
    suspend fun syncOnce(trigger: String = "Manual"): SyncOutcome {
        val settings = preferences.settings.first()
        val nowMs = System.currentTimeMillis()

        if (settings.enabledMetrics.isEmpty()) {
            val snapshot = SyncResultSnapshot(
                timestampEpochMs = nowMs,
                success = false,
                message = "Enable at least one metric category in Settings.",
                trigger = trigger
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
                },
                trigger = trigger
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
                message = "Missing Health Connect permission: ${e.message ?: "grant access in the app"}",
                trigger = trigger
            )
            preferences.recordSyncResult(snapshot)
            return SyncOutcome(snapshot)
        } catch (e: Exception) {
            val snapshot = SyncResultSnapshot(
                timestampEpochMs = nowMs,
                success = false,
                message = "Failed to read Health Connect data: ${e.message ?: e.javaClass.simpleName}",
                trigger = trigger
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
                    message = upload.message,
                    trigger = trigger
                )
                preferences.recordSyncResult(snapshot)
                cancelWifiReconnectSync()
                SyncOutcome(snapshot = snapshot, payload = payload)
            }
            is UploadResult.Failure -> {
                val snapshot = SyncResultSnapshot(
                    timestampEpochMs = System.currentTimeMillis(),
                    success = false,
                    httpStatusCode = upload.statusCode,
                    recordCount = payload.totalRecordCount,
                    message = upload.message,
                    trigger = trigger
                )
                preferences.recordSyncResult(snapshot)
                SyncOutcome(snapshot = snapshot, payload = payload, isRetryable = upload.isRetryable)
            }
        }
    }

    /**
     * Enqueues or cancels the unique periodic [HealthSyncWorker] job to match [settings].
     *
     * When `requireUnmeteredWifi` is enabled, targets `TRANSPORT_WIFI` directly via
     * `setRequiredNetworkRequest` so VPN tunnels flagged as metered don't block Wi-Fi syncs.
     */
    fun applySchedule(settings: SyncSettings) {
        val workManager = WorkManager.getInstance(context)
        if (!settings.autoSyncEnabled) {
            workManager.cancelUniqueWork(PERIODIC_WORK_NAME)
            workManager.cancelUniqueWork(RECONNECT_WORK_NAME)
            return
        }

        val constraints = if (settings.requireUnmeteredWifi) {
            buildWifiConstraints()
        } else {
            Constraints.Builder()
                .setRequiredNetworkType(NetworkType.CONNECTED)
                .build()
        }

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

    /**
     * Arms an OS-persisted one-time [HealthSyncWorker] constrained to `TRANSPORT_WIFI` so any
     * sync that failed while away from home automatically runs as soon as Wi-Fi reconnects.
     */
    fun scheduleWifiReconnectSync(
        initialDelaySeconds: Long = 3L,
        replaceExisting: Boolean = false
    ) {
        val request = OneTimeWorkRequestBuilder<HealthSyncWorker>()
            .setConstraints(buildWifiConstraints())
            .setInitialDelay(initialDelaySeconds.coerceAtLeast(0L), TimeUnit.SECONDS)
            .setInputData(workDataOf(HealthSyncWorker.KEY_TRIGGER to "Wi-Fi Reconnect"))
            .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 15, TimeUnit.MINUTES)
            .build()

        WorkManager.getInstance(context).enqueueUniqueWork(
            RECONNECT_WORK_NAME,
            if (replaceExisting) ExistingWorkPolicy.REPLACE else ExistingWorkPolicy.KEEP,
            request
        )
    }

    /** Cancels any pending Wi-Fi reconnect catch-up job after a sync succeeds. */
    fun cancelWifiReconnectSync() {
        WorkManager.getInstance(context).cancelUniqueWork(RECONNECT_WORK_NAME)
    }

    /**
     * Called when Android reports a Wi-Fi network becoming available. Triggers a debounced
     * catch-up sync if auto-sync is enabled and the last sync failed or is overdue.
     */
    suspend fun onWifiAvailable() {
        val settings = preferences.settings.first()
        val nowMs = System.currentTimeMillis()
        if (!shouldTriggerWifiReconnectSync(settings, nowMs, lastReconnectEnqueueMs.get())) {
            return
        }
        lastReconnectEnqueueMs.set(nowMs)
        scheduleWifiReconnectSync(initialDelaySeconds = 3L, replaceExisting = false)
    }

    /** Returns true when the active network currently includes a Wi-Fi transport. */
    fun isWifiConnected(): Boolean {
        val cm = context.getSystemService(Context.CONNECTIVITY_SERVICE) as? ConnectivityManager
            ?: return false
        val active = cm.activeNetwork ?: return false
        val caps = cm.getNetworkCapabilities(active) ?: return false
        return caps.hasTransport(NetworkCapabilities.TRANSPORT_WIFI)
    }

    /**
     * Builds WorkManager constraints matching any Wi-Fi network with internet capability
     * (without requiring `NOT_METERED`, so VPNs don't accidentally suppress home Wi-Fi syncs).
     */
    private fun buildWifiConstraints(): Constraints {
        val wifiRequest = NetworkRequest.Builder()
            .addTransportType(NetworkCapabilities.TRANSPORT_WIFI)
            .addCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET)
            .build()
        return Constraints.Builder()
            .setRequiredNetworkRequest(wifiRequest, NetworkType.UNMETERED)
            .build()
    }

    companion object {
        const val PERIODIC_WORK_NAME = "health_bridge_periodic_sync"
        const val RECONNECT_WORK_NAME = "health_bridge_wifi_reconnect_sync"
        const val RECONNECT_COOLDOWN_MS = 60_000L
    }
}

/**
 * Pure decision helper determining whether a Wi-Fi reconnect event should enqueue an immediate
 * catch-up sync (true when auto-sync is enabled, outside the 60s debounce window, and the
 * previous sync failed or is overdue by at least the configured interval).
 */
internal fun shouldTriggerWifiReconnectSync(
    settings: SyncSettings,
    nowMs: Long,
    lastReconnectEnqueueMs: Long
): Boolean {
    if (!settings.autoSyncEnabled) return false
    if (lastReconnectEnqueueMs > 0L && (nowMs - lastReconnectEnqueueMs) < SyncManager.RECONNECT_COOLDOWN_MS) {
        return false
    }
    val lastSync = settings.lastSync ?: return true
    if (!lastSync.success) return true
    val intervalMs = settings.syncIntervalMinutes.coerceAtLeast(15) * 60_000L
    return (nowMs - lastSync.timestampEpochMs) >= intervalMs
}
