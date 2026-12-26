package com.example.healthbridge.data.sync

import android.content.Context
import androidx.work.CoroutineWorker
import androidx.work.WorkerParameters
import com.example.healthbridge.HealthBridgeApp

/**
 * Periodic WorkManager worker that syncs Health Connect data to the Raspberry Pi in the background.
 *
 * Scheduled and updated by [SyncManager.applySchedule]. Requires the Health Connect background
 * read permission (`READ_HEALTH_DATA_IN_BACKGROUND`) to read records while the app is closed.
 */
class HealthSyncWorker(
    appContext: Context,
    params: WorkerParameters
) : CoroutineWorker(appContext, params) {

    /** Runs one sync attempt and maps transient failures to WorkManager exponential backoff retries. */
    override suspend fun doWork(): Result {
        val app = applicationContext as? HealthBridgeApp ?: return Result.failure()
        val outcome = app.container.syncManager.syncOnce()
        return when {
            outcome.snapshot.success -> Result.success()
            outcome.isRetryable && runAttemptCount < MAX_RETRY_ATTEMPTS -> Result.retry()
            else -> Result.failure()
        }
    }

    companion object {
        private const val MAX_RETRY_ATTEMPTS = 3
    }
}
