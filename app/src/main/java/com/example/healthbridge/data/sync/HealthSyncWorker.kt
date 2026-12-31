package com.example.healthbridge.data.sync

import android.content.Context
import android.os.Build
import androidx.work.CoroutineWorker
import androidx.work.WorkInfo
import androidx.work.WorkerParameters
import com.example.healthbridge.HealthBridgeApp
import com.example.healthbridge.data.model.SyncResultSnapshot
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.withContext

/**
 * Background WorkManager worker (triggered periodically, by the Doze-resilient alarm watchdog,
 * or on Wi-Fi reconnect) that syncs Health Connect data to the Raspberry Pi.
 *
 * Logs OS stop reasons whenever Android interrupts execution mid-run so background failures
 * are always visible in the Sync Log rather than silently incrementing `runAttemptCount`.
 */
class HealthSyncWorker(
    appContext: Context,
    params: WorkerParameters
) : CoroutineWorker(appContext, params) {

    override suspend fun doWork(): Result {
        val app = applicationContext as? HealthBridgeApp ?: return Result.failure()
        val syncManager = app.container.syncManager
        val baseTrigger = inputData.getString(KEY_TRIGGER) ?: "Background"
        val trigger = if (runAttemptCount > 0) "$baseTrigger (retry $runAttemptCount)" else baseTrigger

        val settings = runCatching { app.container.preferences.settings.first() }.getOrNull()
        if (settings != null && !settings.autoSyncEnabled) {
            return Result.success()
        }

        // Enforce "Wi-Fi only" in-worker rather than relying solely on JobScheduler's NetworkRequest
        // constraint (which can stall under VPN tunnels or Samsung Doze). If we're off Wi-Fi,
        // arm the Wi-Fi reconnect catch-up job cleanly without burning cellular retries.
        if (settings != null && settings.requireUnmeteredWifi && !syncManager.isWifiConnected()) {
            syncManager.scheduleWifiReconnectSync(initialDelaySeconds = 3L, replaceExisting = true)
            return Result.success()
        }

        val outcome = try {
            syncManager.syncOnce(trigger = trigger)
        } catch (ce: CancellationException) {
            // Log OS-initiated stop reasons (Doze, quota, timeout, preemption), but skip
            // intentional app self-cancellations (e.g., cancelling Wi-Fi Reconnect after another
            // sync just succeeded) so they never overwrite a green sync with a false failure.
            val code = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                stopReason
            } else {
                WorkInfo.STOP_REASON_UNKNOWN
            }
            if (shouldRecordWorkStopReason(code)) {
                val reason = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                    describeWorkStopReason(code)
                } else {
                    "Cancelled by system"
                }
                withContext(NonCancellable) {
                    runCatching {
                        app.container.preferences.recordSyncResult(
                            SyncResultSnapshot(
                                timestampEpochMs = System.currentTimeMillis(),
                                success = false,
                                message = "Interrupted by Android ($reason)",
                                trigger = trigger
                            )
                        )
                    }
                }
            }
            throw ce
        }

        if (outcome.snapshot.success) {
            if (settings != null) {
                syncManager.scheduleNextAlarm(settings)
            }
            return Result.success()
        }

        if (outcome.isRetryable) {
            val autoSyncEnabled = settings?.autoSyncEnabled ?: false

            if (autoSyncEnabled && !syncManager.isWifiConnected()) {
                syncManager.scheduleWifiReconnectSync(initialDelaySeconds = 3L, replaceExisting = true)
                return Result.success()
            }

            if (runAttemptCount < MAX_RETRY_ATTEMPTS) {
                return Result.retry()
            }
        }
        return Result.failure()
    }

    companion object {
        const val KEY_TRIGGER = "sync_trigger"
        private const val MAX_RETRY_ATTEMPTS = 3
    }
}

/**
 * Returns false for intentional app self-cancellations (e.g. `cancelWifiReconnectSync()` after a
 * concurrent sync succeeds) so they do not overwrite a successful sync with a false error.
 */
internal fun shouldRecordWorkStopReason(reason: Int): Boolean =
    reason != WorkInfo.STOP_REASON_CANCELLED_BY_APP &&
        reason != WorkInfo.STOP_REASON_NOT_STOPPED

/** Converts Android `WorkInfo.STOP_REASON_*` codes into concise, human-readable Sync Log labels. */
internal fun describeWorkStopReason(reason: Int): String = when (reason) {
    WorkInfo.STOP_REASON_NOT_STOPPED -> "Not stopped"
    WorkInfo.STOP_REASON_CANCELLED_BY_APP -> "Rescheduled by app"
    WorkInfo.STOP_REASON_PREEMPT -> "Preempted by OS"
    WorkInfo.STOP_REASON_TIMEOUT -> "Execution timeout"
    WorkInfo.STOP_REASON_DEVICE_STATE -> "Doze / device idle"
    WorkInfo.STOP_REASON_CONSTRAINT_BATTERY_NOT_LOW -> "Battery low constraint"
    WorkInfo.STOP_REASON_CONSTRAINT_CHARGING -> "Charging constraint"
    WorkInfo.STOP_REASON_CONSTRAINT_CONNECTIVITY -> "Network constraint dropped"
    WorkInfo.STOP_REASON_CONSTRAINT_DEVICE_IDLE -> "Device idle constraint"
    WorkInfo.STOP_REASON_CONSTRAINT_STORAGE_NOT_LOW -> "Storage low constraint"
    WorkInfo.STOP_REASON_QUOTA -> "Background quota limit"
    WorkInfo.STOP_REASON_BACKGROUND_RESTRICTION -> "Background restricted"
    WorkInfo.STOP_REASON_APP_STANDBY -> "App standby bucket"
    WorkInfo.STOP_REASON_USER -> "Stopped by user"
    WorkInfo.STOP_REASON_SYSTEM_PROCESSING -> "System maintenance"
    WorkInfo.STOP_REASON_ESTIMATED_APP_LAUNCH_TIME_CHANGED -> "Schedule adjusted"
    else -> "Stop code $reason"
}
