package com.example.healthbridge.data.sync

import android.content.Context
import androidx.work.CoroutineWorker
import androidx.work.WorkerParameters
import com.example.healthbridge.HealthBridgeApp

class HealthSyncWorker(
    appContext: Context,
    params: WorkerParameters
) : CoroutineWorker(appContext, params) {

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
