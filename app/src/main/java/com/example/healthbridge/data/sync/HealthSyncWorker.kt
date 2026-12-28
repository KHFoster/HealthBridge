package com.example.healthbridge.data.sync

import android.content.Context
import androidx.work.CoroutineWorker
import androidx.work.WorkerParameters
import com.example.healthbridge.HealthBridgeApp
import kotlinx.coroutines.flow.first

/**
 * Periodic and Wi-Fi-reconnect WorkManager worker that syncs Health Connect data to the
 * Raspberry Pi in the background.
 *
 * Scheduled and updated by [SyncManager.applySchedule] and [SyncManager.scheduleWifiReconnectSync].
 * Requires `READ_HEALTH_DATA_IN_BACKGROUND` to read records while the app is closed.
 */
class HealthSyncWorker(
    appContext: Context,
    params: WorkerParameters
) : CoroutineWorker(appContext, params) {

    /**
     * Runs one sync attempt. If a network error occurs while off Wi-Fi (e.g., away from home),
     * arms a Wi-Fi-constrained catch-up job so sync retries automatically upon reconnecting to Wi-Fi.
     */
    override suspend fun doWork(): Result {
        val app = applicationContext as? HealthBridgeApp ?: return Result.failure()
        val syncManager = app.container.syncManager
        val baseTrigger = inputData.getString(KEY_TRIGGER) ?: "Background"
        val trigger = if (runAttemptCount > 0) "$baseTrigger (retry $runAttemptCount)" else baseTrigger
        val outcome = syncManager.syncOnce(trigger = trigger)

        if (outcome.snapshot.success) {
            return Result.success()
        }

        if (outcome.isRetryable) {
            val autoSyncEnabled = runCatching {
                app.container.preferences.settings.first().autoSyncEnabled
            }.getOrDefault(false)

            if (autoSyncEnabled && !syncManager.isWifiConnected()) {
                // Away from Wi-Fi: arm a Wi-Fi-constrained catch-up worker instead of burning
                // backoff retries on cellular while the Raspberry Pi LAN IP is unreachable.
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
