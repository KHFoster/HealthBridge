package com.example.healthbridge.data.sync

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import com.example.healthbridge.HealthBridgeApp
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch

/**
 * Doze-resilient [android.app.AlarmManager] watchdog and reboot/update schedule restorer.
 *
 * On Samsung One UI / Android 14+, standard `JobScheduler` periodic work can be deferred for
 * many hours overnight in Deep Doze. An inexact `setAndAllowWhileIdle` alarm fires cleanly during
 * Doze maintenance windows without requiring special exact-alarm permissions, and triggers an
 * expedited [HealthSyncWorker] whenever the last successful sync is overdue.
 */
class SyncAlarmReceiver : BroadcastReceiver() {

    override fun onReceive(context: Context, intent: Intent?) {
        val app = context.applicationContext as? HealthBridgeApp ?: return
        val action = intent?.action ?: return
        val pendingResult = goAsync()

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
                        syncManager.scheduleNextAlarm(settings)
                        if (shouldRunAlarmCatchUp(settings, System.currentTimeMillis())) {
                            syncManager.enqueueExpeditedCatchUpSync(trigger = "Scheduled")
                        }
                    }
                }
            } finally {
                pendingResult.finish()
            }
        }
    }

    companion object {
        const val ACTION_SYNC_ALARM = "com.example.healthbridge.ACTION_SYNC_ALARM"
    }
}
