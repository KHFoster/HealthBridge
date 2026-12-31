package com.example.healthbridge.data.sync

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.os.PowerManager
import com.example.healthbridge.HealthBridgeApp
import com.example.healthbridge.data.model.SyncResultSnapshot
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch
import kotlinx.coroutines.withTimeoutOrNull
import kotlin.time.Duration.Companion.milliseconds

/**
 * Doze-resilient [android.app.AlarmManager] watchdog and reboot/update schedule restorer.
 *
 * On Samsung One UI / Android 14+, `JobScheduler` / `WorkManager` periodic jobs can be frozen
 * for many hours overnight in Deep Doze. When `AlarmManager.setAndAllowWhileIdle()` wakes this
 * receiver, Android grants a brief CPU + network allowlist window (~10 seconds). Running
 * [SyncManager.syncOnce] directly inside `goAsync()` (guarded by a short partial WakeLock and
 * an 8.5-second ANR safety timeout) lets overnight LAN syncs succeed without waiting on
 * `JobScheduler`.
 */
class SyncAlarmReceiver : BroadcastReceiver() {

    override fun onReceive(context: Context, intent: Intent?) {
        val app = context.applicationContext as? HealthBridgeApp ?: return
        val action = intent?.action ?: return
        val pendingResult = goAsync()

        val pm = context.getSystemService(Context.POWER_SERVICE) as? PowerManager
        val wakeLock = runCatching {
            pm?.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, WAKE_LOCK_TAG)?.apply {
                setReferenceCounted(false)
                acquire(WAKE_LOCK_TIMEOUT_MS)
            }
        }.getOrNull()

        CoroutineScope(SupervisorJob() + Dispatchers.IO).launch {
            try {
                val settings = app.container.preferences.settings.first()
                val syncManager = app.container.syncManager

                if (!settings.autoSyncEnabled) {
                    syncManager.cancelAlarm()
                    return@launch
                }

                when (action) {
                    Intent.ACTION_BOOT_COMPLETED,
                    Intent.ACTION_MY_PACKAGE_REPLACED -> {
                        syncManager.ensureSchedule(settings)
                    }
                    ACTION_SYNC_ALARM -> {
                        // Always re-arm the next watchdog alarm first so errors can never break the chain.
                        syncManager.scheduleNextAlarm(settings)

                        if (!shouldRunAlarmCatchUp(settings, System.currentTimeMillis())) {
                            return@launch
                        }

                        if (settings.requireUnmeteredWifi && !syncManager.isWifiConnected()) {
                            syncManager.scheduleWifiReconnectSync(
                                initialDelaySeconds = 3L,
                                replaceExisting = true
                            )
                            return@launch
                        }

                        // Execute directly during the alarm's Doze allowlist window (8.5s cap prevents ANR).
                        val outcome = withTimeoutOrNull(ALARM_SYNC_TIMEOUT_MS.milliseconds) {
                            syncManager.syncOnce(trigger = "Alarm Watchdog")
                        }

                        if (outcome == null) {
                            runCatching {
                                app.container.preferences.recordSyncResult(
                                    SyncResultSnapshot(
                                        timestampEpochMs = System.currentTimeMillis(),
                                        success = false,
                                        message = "Alarm sync timed out after 8.5s; queued retry",
                                        trigger = "Alarm Watchdog"
                                    )
                                )
                            }
                            syncManager.enqueueExpeditedCatchUpSync(
                                trigger = "Scheduled",
                                replaceExisting = true
                            )
                        } else if (!outcome.snapshot.success && outcome.isRetryable) {
                            if (!syncManager.isWifiConnected()) {
                                syncManager.scheduleWifiReconnectSync(
                                    initialDelaySeconds = 3L,
                                    replaceExisting = true
                                )
                            } else {
                                syncManager.enqueueExpeditedCatchUpSync(
                                    trigger = "Scheduled",
                                    replaceExisting = true
                                )
                            }
                        }
                    }
                }
            } finally {
                runCatching {
                    if (wakeLock?.isHeld == true) {
                        wakeLock.release()
                    }
                }
                pendingResult.finish()
            }
        }
    }

    companion object {
        const val ACTION_SYNC_ALARM = "com.example.healthbridge.ACTION_SYNC_ALARM"
        private const val WAKE_LOCK_TAG = "HealthBridge:AlarmSync"
        private const val WAKE_LOCK_TIMEOUT_MS = 12_000L
        private const val ALARM_SYNC_TIMEOUT_MS = 8_500L
    }
}
