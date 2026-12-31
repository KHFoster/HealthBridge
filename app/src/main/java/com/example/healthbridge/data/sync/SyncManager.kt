package com.example.healthbridge.data.sync

import android.app.AlarmManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import android.net.NetworkRequest
import android.os.Build
import android.os.SystemClock
import androidx.work.BackoffPolicy
import androidx.work.Constraints
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.OutOfQuotaPolicy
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
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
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
 * persisting the outcome in DataStore, and managing periodic [WorkManager] + Doze-resilient
 * [AlarmManager] schedules.
 */
class SyncManager(
    private val context: Context,
    private val preferences: SyncPreferencesRepository,
    private val healthConnect: HealthConnectRepository,
    private val apiClient: PiApiClient
) {
    /** Tracks the last Wi-Fi reconnect trigger timestamp to debounce rapid Wi-Fi handoffs. */
    private val lastReconnectEnqueueMs = AtomicLong(0L)

    /** Serializes concurrent sync triggers (Manual, Background, Alarm, Wi-Fi Reconnect). */
    private val syncMutex = Mutex()

    /**
     * Executes a single end-to-end sync cycle:
     * 1. Reads current [SyncSettings] from DataStore.
     * 2. Verifies enabled metrics and Health Connect availability.
     * 3. Reads & aggregates Health Connect records into a [HealthPayload].
     * 4. Uploads the payload to the Raspberry Pi and records the [SyncResultSnapshot].
     */
    suspend fun syncOnce(trigger: String = "Manual"): SyncOutcome = syncMutex.withLock {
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
            return@withLock SyncOutcome(snapshot)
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
            return@withLock SyncOutcome(snapshot)
        }

        val payload = try {
            healthConnect.readPayload(
                enabledMetrics = settings.enabledMetrics,
                lookbackDays = settings.lookbackDays,
                yearlyStepGoal = settings.yearlyStepGoal
            )
        } catch (ce: CancellationException) {
            // Propagate coroutine cancellation so HealthSyncWorker can log the OS stopReason.
            throw ce
        } catch (e: SecurityException) {
            // Permission errors are not retryable until the user re-grants access.
            val snapshot = SyncResultSnapshot(
                timestampEpochMs = nowMs,
                success = false,
                message = "Missing Health Connect permission: ${e.message ?: "grant access in the app"}",
                trigger = trigger
            )
            preferences.recordSyncResult(snapshot)
            return@withLock SyncOutcome(snapshot)
        } catch (e: Exception) {
            val snapshot = SyncResultSnapshot(
                timestampEpochMs = nowMs,
                success = false,
                message = "Failed to read Health Connect data: ${e.message ?: e.javaClass.simpleName}",
                trigger = trigger
            )
            preferences.recordSyncResult(snapshot)
            return@withLock SyncOutcome(snapshot, isRetryable = true)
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
     * Ensures background sync work and the Doze watchdog alarm are scheduled on process startup
     * using [ExistingPeriodicWorkPolicy.KEEP], so cold background wakes never interrupt an
     * already-running [HealthSyncWorker].
     */
    fun ensureSchedule(settings: SyncSettings) {
        enqueuePeriodicAndAlarm(settings, policy = ExistingPeriodicWorkPolicy.KEEP)
    }

    /**
     * Updates or cancels the periodic [HealthSyncWorker] job and Doze watchdog alarm when the
     * user changes sync settings.
     */
    fun applySchedule(settings: SyncSettings) {
        enqueuePeriodicAndAlarm(settings, policy = ExistingPeriodicWorkPolicy.UPDATE)
    }

    /**
     * Registers or cancels both the periodic [WorkManager] request and the [AlarmManager]
     * Doze watchdog using the requested [ExistingPeriodicWorkPolicy].
     */
    private fun enqueuePeriodicAndAlarm(
        settings: SyncSettings,
        policy: ExistingPeriodicWorkPolicy
    ) {
        val workManager = WorkManager.getInstance(context)
        if (!settings.autoSyncEnabled) {
            workManager.cancelUniqueWork(PERIODIC_WORK_NAME)
            workManager.cancelUniqueWork(RECONNECT_WORK_NAME)
            workManager.cancelUniqueWork(CATCHUP_WORK_NAME)
            cancelAlarm()
            return
        }

        // Use NetworkType.CONNECTED at the JobScheduler layer so VPN tunnels never stall jobs;
        // HealthSyncWorker enforces the "Wi-Fi only" toggle directly via isWifiConnected().
        val constraints = Constraints.Builder()
            .setRequiredNetworkType(NetworkType.CONNECTED)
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

        workManager.enqueueUniquePeriodicWork(PERIODIC_WORK_NAME, policy, request)
        scheduleNextAlarm(settings)
    }

    /**
     * Arms a Doze-resilient [AlarmManager] watchdog matching [SyncSettings.syncIntervalMinutes].
     *
     * Prefers [AlarmManager.setExactAndAllowWhileIdle] when exact alarms are permitted (either via
     * `SCHEDULE_EXACT_ALARM` or Unrestricted battery) so Samsung One UI App Standby cannot batch
     * or defer alarms for hours; falls back cleanly to inexact `setAndAllowWhileIdle` otherwise.
     */
    fun scheduleNextAlarm(settings: SyncSettings) {
        val alarmManager = context.getSystemService(Context.ALARM_SERVICE) as? AlarmManager ?: return
        if (!settings.autoSyncEnabled) {
            cancelAlarm()
            return
        }
        val intervalMs = settings.syncIntervalMinutes.coerceAtLeast(15) * 60_000L
        val triggerAt = SystemClock.elapsedRealtime() + intervalMs
        val pi = alarmPendingIntent()
        runCatching {
            if (canScheduleExactAlarms(alarmManager)) {
                alarmManager.setExactAndAllowWhileIdle(
                    AlarmManager.ELAPSED_REALTIME_WAKEUP,
                    triggerAt,
                    pi
                )
            } else {
                alarmManager.setAndAllowWhileIdle(
                    AlarmManager.ELAPSED_REALTIME_WAKEUP,
                    triggerAt,
                    pi
                )
            }
        }
    }

    /** Returns true when the OS allows HealthBridge to schedule exact Doze watchdog alarms. */
    private fun canScheduleExactAlarms(alarmManager: AlarmManager): Boolean {
        return Build.VERSION.SDK_INT < Build.VERSION_CODES.S ||
            alarmManager.canScheduleExactAlarms()
    }

    /** Cancels the Doze watchdog alarm when auto-sync is disabled. */
    fun cancelAlarm() {
        val alarmManager = context.getSystemService(Context.ALARM_SERVICE) as? AlarmManager ?: return
        runCatching { alarmManager.cancel(alarmPendingIntent()) }
    }

    /** Builds the immutable broadcast [PendingIntent] targeting [SyncAlarmReceiver]. */
    private fun alarmPendingIntent(): PendingIntent {
        val intent = Intent(context, SyncAlarmReceiver::class.java).apply {
            action = SyncAlarmReceiver.ACTION_SYNC_ALARM
        }
        return PendingIntent.getBroadcast(
            context,
            ALARM_REQUEST_CODE,
            intent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )
    }

    /**
     * Enqueues an immediate expedited one-time [HealthSyncWorker] (used by [SyncAlarmReceiver]
     * when waking during Doze and detecting that the periodic job has been deferred).
     */
    fun enqueueExpeditedCatchUpSync(
        trigger: String = "Scheduled",
        replaceExisting: Boolean = true
    ) {
        val constraints = Constraints.Builder()
            .setRequiredNetworkType(NetworkType.CONNECTED)
            .build()

        val builder = OneTimeWorkRequestBuilder<HealthSyncWorker>()
            .setConstraints(constraints)
            .setInputData(workDataOf(HealthSyncWorker.KEY_TRIGGER to trigger))
            .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 15, TimeUnit.MINUTES)

        // Expedited work runs without foreground service overhead on Android 12+ (API 31+).
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            builder.setExpedited(OutOfQuotaPolicy.RUN_AS_NON_EXPEDITED_WORK_REQUEST)
        }

        WorkManager.getInstance(context).enqueueUniqueWork(
            CATCHUP_WORK_NAME,
            if (replaceExisting) ExistingWorkPolicy.REPLACE else ExistingWorkPolicy.KEEP,
            builder.build()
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
        const val CATCHUP_WORK_NAME = "health_bridge_alarm_catchup_sync"
        const val RECONNECT_COOLDOWN_MS = 60_000L
        private const val ALARM_REQUEST_CODE = 4201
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

/**
 * Pure decision helper for [SyncAlarmReceiver]: returns true when auto-sync is enabled and the
 * last sync either failed or is older than 80% of the configured interval (avoiding duplicate
 * work if WorkManager's periodic job already succeeded on time).
 */
internal fun shouldRunAlarmCatchUp(
    settings: SyncSettings,
    nowMs: Long
): Boolean {
    if (!settings.autoSyncEnabled) return false
    val lastSync = settings.lastSync ?: return true
    if (!lastSync.success) return true
    val thresholdMs = (settings.syncIntervalMinutes.coerceAtLeast(15) * 60_000L * 4L) / 5L
    return (nowMs - lastSync.timestampEpochMs) >= thresholdMs
}
